"""Architecture & Dependency Explorer service consuming IntelligenceRepository."""

from __future__ import annotations

import posixpath
from pathlib import Path
from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.indexing.dependency_analyzer import extract_detailed_symbols_and_calls
from context_memory.indexing.web_analyzer import analyze_html_document, parse_css_symbols
from context_memory.dashboard.schemas.architecture import (
    ArchitectureCoverage,
    ArchitectureGraphResponse,
    ArchitectureSearchItem,
    ArchitectureSearchResponse,
    ArchitectureStatistics,
    FileArchitectureDetailResponse,
    GraphEdge,
    GraphNode,
    NodeDependenciesResponse,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


class NodeNotFoundError(LookupError):
    """Raised when a requested file_id does not exist in the project."""


class ArchitectureDashboardService:
    """Provides bounded, project-scoped dependency graphs and node details."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app

    def _require_project(self, project_id: str) -> dict:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def get_statistics(self, project_id: str) -> dict:
        self._require_project(project_id)
        raw = self.cm.intel_repo.get_architecture_statistics(project_id)
        return {
            "project_id": project_id,
            "statistics": ArchitectureStatistics(
                total_files=raw["total_files"],
                eligible_modules=raw["eligible_modules"],
                analyzed_modules=raw["analyzed_modules"],
                modules_with_dependencies=raw["modules_with_dependencies"],
                resolved_edges=raw["resolved_edges"],
                unresolved_edges=raw["unresolved_edges"],
                total_edges=raw["total_edges"],
                unsupported_files=raw["unsupported_files"],
                circular_groups=raw["circular_groups"],
            ).model_dump(),
            "coverage": ArchitectureCoverage(
                analyzed_files=raw["analyzed_files"],
                eligible_modules=raw["eligible_modules"],
                unsupported_files=raw["unsupported_files"],
                coverage_percentage=raw["coverage_percentage"],
            ).model_dump(),
        }

    def get_graph(
        self,
        project_id: str,
        language: str | None = None,
        search: str | None = None,
        include_unresolved: bool = True,
        focus_file_id: str | None = None,
        limit: int = 120,
        offset: int = 0,
    ) -> ArchitectureGraphResponse:
        self._require_project(project_id)
        bounded_limit = max(1, min(300, limit))
        bounded_offset = max(0, offset)

        stat_raw = self.cm.intel_repo.get_architecture_statistics(project_id)
        sub = self.cm.intel_repo.get_architecture_subgraph(
            project_id=project_id,
            language=language,
            search=search,
            include_unresolved=include_unresolved,
            focus_file_id=focus_file_id,
            limit=bounded_limit,
            offset=bounded_offset,
        )

        return ArchitectureGraphResponse(
            project_id=project_id,
            nodes=[GraphNode(**n) for n in sub["nodes"]],
            edges=[GraphEdge(**e) for e in sub["edges"]],
            statistics=ArchitectureStatistics(
                total_files=stat_raw["total_files"],
                eligible_modules=stat_raw["eligible_modules"],
                analyzed_modules=stat_raw["analyzed_modules"],
                modules_with_dependencies=stat_raw["modules_with_dependencies"],
                resolved_edges=stat_raw["resolved_edges"],
                unresolved_edges=stat_raw["unresolved_edges"],
                total_edges=stat_raw["total_edges"],
                unsupported_files=stat_raw["unsupported_files"],
                circular_groups=stat_raw["circular_groups"],
            ),
            coverage=ArchitectureCoverage(
                analyzed_files=stat_raw["analyzed_files"],
                eligible_modules=stat_raw["eligible_modules"],
                unsupported_files=stat_raw["unsupported_files"],
                coverage_percentage=stat_raw["coverage_percentage"],
            ),
            is_partial=sub["is_partial"],
            total_matching_nodes=sub["total_matching_nodes"],
        )

    def get_node_detail(self, project_id: str, file_id: str) -> FileArchitectureDetailResponse:
        self._require_project(project_id)
        detail = self.cm.intel_repo.get_file_architecture_detail(project_id, file_id)
        if not detail:
            raise NodeNotFoundError(f"File {file_id} not found in project {project_id}")
        return FileArchitectureDetailResponse(**detail)

    def get_node_dependencies(self, project_id: str, file_id: str) -> NodeDependenciesResponse:
        detail = self.get_node_detail(project_id, file_id)
        return NodeDependenciesResponse(
            project_id=project_id,
            file_id=file_id,
            outgoing=detail.outgoing,
            incoming=detail.incoming,
        )

    def get_detailed_graph(
        self,
        project_id: str,
        *,
        language: str | None = None,
        framework: str | None = None,
        search: str | None = None,
        symbol_kind: str | None = None,
        focus_file_id: str | None = None,
        limit: int = 45,
        max_symbols: int = 500,
    ) -> dict[str, Any]:
        """Return hierarchical Package -> File -> Class -> Method/Function graph with verified edges."""
        project = self._require_project(project_id)
        techs = self.cm.intel_repo.get_project_technologies(project_id)
        norm_data = self.cm.intel_repo.get_normalized_arch_graph(
            project_id,
            language=language,
            framework=framework,
            symbol_type=symbol_kind,
            search=search,
            focus_file_id=focus_file_id,
            limit=max_symbols,
        )

        universal_langs = {
            "c", "cpp", "java", "kotlin", "csharp", "go", "rust", "php",
            "dart", "swift", "ruby", "bash", "zsh", "sql", "yaml", "toml",
            "xml", "json", "markdown", "cmake", "make", "vue", "svelte",
        }
        if framework or (language and language.lower() in universal_langs):
            nodes = []
            for s in norm_data["symbols"]:
                nodes.append(
                    {
                        "id": s["id"],
                        "node_kind": s["symbol_type"],
                        "label": s["symbol_name"],
                        "symbol_name": s["symbol_name"],
                        "symbol_kind": s["symbol_type"],
                        "parent_symbol": s.get("parent_id", ""),
                        "file_id": s["file_id"],
                        "file_path": s["file_path"],
                        "language": s["language"],
                        "framework": s.get("framework", ""),
                        "line_start": s.get("line_start"),
                        "line_end": s.get("line_end"),
                        "signature": s.get("signature") or s["symbol_name"],
                        "degree": 0,
                    }
                )
            edges = [
                {
                    "source": r["source_id"],
                    "target": r["target_id"],
                    "relation_type": r["relationship_type"],
                    "confidence_kind": r.get("confidence_kind", "verified"),
                }
                for r in norm_data["relationships"]
            ]
            deg_map: dict[str, int] = {}
            for e in edges:
                deg_map[e["source"]] = deg_map.get(e["source"], 0) + 1
                deg_map[e["target"]] = deg_map.get(e["target"], 0) + 1
            for n in nodes:
                n["degree"] = deg_map.get(n["id"], 0)
            return {
                "project_id": project_id,
                "mode": "detailed",
                "nodes": nodes,
                "edges": edges,
                "is_partial": norm_data["is_partial"],
                "files_included": len({n["file_id"] for n in nodes if n.get("file_id")}),
                "total_files_matched": len({n["file_id"] for n in nodes if n.get("file_id")}),
                "symbol_count": len(nodes),
                "technologies": techs,
                "available_languages": norm_data["available_languages"],
                "available_frameworks": norm_data["available_frameworks"],
                "available_symbol_types": norm_data["available_symbol_types"],
            }

        root_path = Path(project["root_path"])
        bounded_limit = max(1, min(120, limit))

        with self.cm.db.read_only() as conn:
            params: list[Any] = [project_id]
            where = ["project_id = ?", "language IN ('python', 'typescript', 'javascript', 'html', 'css')"]
            if language:
                where.append("language = ?")
                params.append(language)
            if focus_file_id:
                where.append("id = ?")
                params.append(focus_file_id)
            file_rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT id, relative_path, language, file_size FROM files WHERE {' AND '.join(where)} ORDER BY relative_path",
                    params,
                ).fetchall()
            ]
            dep_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT source_file_id, target_file_id, target_path, relation_type
                    FROM dependencies
                    WHERE project_id = ? AND target_file_id IS NOT NULL
                    """,
                    (project_id,),
                ).fetchall()
            ]

        term = (search or "").strip().lower()
        kind_filter = (symbol_kind or "").strip().lower()

        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        node_ids: set[str] = set()
        seen_edges: set[tuple[str, str, str]] = set()
        sym_lookup: dict[tuple[str, str, str], str] = {}
        file_sym_by_name: dict[tuple[str, str], str] = {}
        total_symbols_extracted = 0
        files_included = 0
        is_partial = False

        def _add_node(n: dict[str, Any]) -> None:
            if n["id"] not in node_ids:
                node_ids.add(n["id"])
                nodes.append(n)

        def _add_edge(src: str, tgt: str, rtype: str) -> None:
            if src == tgt:
                return
            key = (src, tgt, rtype)
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append({"source": src, "target": tgt, "relation_type": rtype})

        file_imports_queue: list[tuple[str, str, str]] = []
        resolved_dep_map: dict[str, set[str]] = {}
        for d in dep_rows:
            resolved_dep_map.setdefault(str(d["source_file_id"]), set()).add(str(d["target_file_id"]))

        for f in file_rows:
            if files_included >= bounded_limit or total_symbols_extracted >= max_symbols:
                is_partial = True
                break
            fid = str(f["id"])
            rel_path = f["relative_path"]
            lang = f["language"]
            full_path = root_path / rel_path

            extracted_syms: list[dict[str, Any]] = []
            extracted_calls: list[dict[str, Any]] = []
            extracted_imp_syms: list[dict[str, str]] = []
            html_res: dict[str, Any] | None = None
            if full_path.is_file():
                try:
                    text = full_path.read_text(encoding="utf-8", errors="replace")
                    if lang == "html":
                        html_res = analyze_html_document(rel_path, text)
                        extracted_syms = html_res["symbols"]
                    elif lang == "css":
                        extracted_syms = parse_css_symbols(text)
                    else:
                        extracted_syms, extracted_calls, extracted_imp_syms = extract_detailed_symbols_and_calls(
                            rel_path, lang, text
                        )
                except OSError:
                    pass

            if not extracted_syms:
                for s in self.cm.intel_repo.get_file_symbols(fid):
                    extracted_syms.append(
                        {
                            "symbol_name": s["symbol_name"],
                            "symbol_kind": s["symbol_kind"],
                            "parent_symbol": "",
                            "line_start": None,
                            "line_end": None,
                            "signature": s["symbol_name"],
                        }
                    )

            if term:
                file_hit = term in rel_path.lower()
                matching_syms = [
                    s for s in extracted_syms
                    if term in s["symbol_name"].lower() or term in (s.get("parent_symbol") or "").lower()
                ]
                if not file_hit and not matching_syms:
                    continue
                if not file_hit and matching_syms:
                    needed_parents = {s["parent_symbol"] for s in matching_syms if s.get("parent_symbol")}
                    extracted_syms = [
                        s for s in extracted_syms
                        if s in matching_syms or (s["symbol_kind"] == "class" and s["symbol_name"] in needed_parents)
                    ]

            if kind_filter and kind_filter not in {"file", "module"}:
                matching_syms = [s for s in extracted_syms if s["symbol_kind"].lower() == kind_filter]
                if not matching_syms:
                    continue
                needed_parents = {s["parent_symbol"] for s in matching_syms if s.get("parent_symbol")}
                extracted_syms = [
                    s for s in extracted_syms
                    if s in matching_syms or (s["symbol_kind"] == "class" and s["symbol_name"] in needed_parents)
                ]

            files_included += 1
            dir_path = posixpath.dirname(rel_path) or "."
            mod_nid = f"mod:{dir_path}"
            _add_node(
                {
                    "id": mod_nid,
                    "node_kind": "module",
                    "label": dir_path,
                    "file_path": dir_path,
                    "language": lang,
                    "symbol_kind": "module",
                    "line_start": None,
                    "line_end": None,
                    "parent_symbol": "",
                    "file_id": None,
                    "degree": 0,
                }
            )

            file_nid = f"file:{fid}"
            _add_node(
                {
                    "id": file_nid,
                    "node_kind": "file",
                    "label": posixpath.basename(rel_path),
                    "file_path": rel_path,
                    "language": lang,
                    "symbol_kind": "file",
                    "line_start": 1,
                    "line_end": None,
                    "parent_symbol": dir_path,
                    "file_id": fid,
                    "degree": 0,
                }
            )
            _add_edge(mod_nid, file_nid, "contains_file")

            class_nodes: dict[str, str] = {}
            html_key_to_nid: dict[str, str] = {}
            for s in extracted_syms:
                if total_symbols_extracted >= max_symbols:
                    is_partial = True
                    break
                total_symbols_extracted += 1
                skind = s["symbol_kind"]
                sname = s["symbol_name"]
                sparent = s.get("parent_symbol") or ""
                ln = s.get("line_start")
                sym_nid = f"sym:{fid}:{skind}:{sparent}:{sname}:{ln or 0}"
                _add_node(
                    {
                        "id": sym_nid,
                        "node_kind": skind,
                        "label": f"{sname}()" if skind in {"function", "method", "js_function", "js_method"} else sname,
                        "symbol_name": sname,
                        "symbol_kind": skind,
                        "parent_symbol": sparent,
                        "file_id": fid,
                        "file_path": rel_path,
                        "language": lang,
                        "line_start": ln,
                        "line_end": s.get("line_end"),
                        "signature": s.get("signature") or sname,
                        "degree": 0,
                    }
                )
                if s.get("_key"):
                    html_key_to_nid[s["_key"]] = sym_nid
                sym_lookup[(fid, sparent, sname)] = sym_nid
                if not sparent:
                    file_sym_by_name[(fid, sname)] = sym_nid
                if skind in {"class", "js_class"}:
                    class_nodes[sname] = sym_nid
                    _add_edge(file_nid, sym_nid, "contains_class")
                elif skind in {"method", "js_method"} and sparent in class_nodes:
                    _add_edge(class_nodes[sparent], sym_nid, "contains_method")
                elif skind == "html_document":
                    _add_edge(file_nid, sym_nid, "contains_document")
                elif lang == "html":
                    # Edges for HTML document symbols are wired below from html_res["edges"]
                    pass
                elif lang == "css":
                    _add_edge(file_nid, sym_nid, "contains_style")
                else:
                    _add_edge(file_nid, sym_nid, "contains_function")

            if html_res:
                for he in html_res.get("edges", []):
                    src_nid = html_key_to_nid.get(he["source"])
                    tgt_nid = html_key_to_nid.get(he["target"])
                    if src_nid and tgt_nid:
                        _add_edge(src_nid, tgt_nid, he["relation_type"])
                # External stylesheet/script references
                base_dir = posixpath.dirname(rel_path)
                known_by_rel = {fr["relative_path"]: str(fr["id"]) for fr in file_rows}
                for ext in html_res.get("external_refs", []):
                    raw_ref = ext["path"]
                    norm_ref = posixpath.normpath(posixpath.join(base_dir, raw_ref.lstrip("/"))) if not raw_ref.startswith(("http://", "https://", "//")) else raw_ref
                    cand_id = known_by_rel.get(norm_ref) or known_by_rel.get(raw_ref.lstrip("./"))
                    rtype = "references_stylesheet" if ext["kind"] == "stylesheet" else "references_script"
                    if cand_id:
                        _add_edge(file_nid, f"file:{cand_id}", rtype)
                    else:
                        unres_nid = f"unresolved:{raw_ref}"
                        _add_node(
                            {
                                "id": unres_nid,
                                "node_kind": "unresolved",
                                "label": raw_ref,
                                "file_path": raw_ref,
                                "language": ext["kind"],
                                "symbol_kind": "unresolved",
                                "is_unresolved": True,
                                "line_start": int(ext["line"]),
                                "line_end": None,
                                "parent_symbol": "",
                                "file_id": None,
                                "degree": 0,
                            }
                        )
                        _add_edge(file_nid, unres_nid, rtype)

            for c in extracted_calls:
                src_nid = sym_lookup.get((fid, c["caller_parent"], c["caller_name"]))
                tgt_nid = sym_lookup.get((fid, c["callee_parent"], c["callee_name"]))
                if src_nid and tgt_nid:
                    _add_edge(src_nid, tgt_nid, "calls")

            for imp in extracted_imp_syms:
                file_imports_queue.append((fid, imp["module_spec"], imp["symbol_name"]))

        included_file_ids = {n["file_id"] for n in nodes if n.get("file_id")}
        for d in dep_rows:
            sfid = str(d["source_file_id"])
            tfid = str(d["target_file_id"])
            if sfid in included_file_ids and tfid in included_file_ids:
                _add_edge(f"file:{sfid}", f"file:{tfid}", "imports")

        for sfid, mod_spec, sym_name in file_imports_queue:
            for tfid in resolved_dep_map.get(sfid, set()):
                if tfid in included_file_ids:
                    tgt_sym = file_sym_by_name.get((tfid, sym_name))
                    if tgt_sym:
                        _add_edge(f"file:{sfid}", tgt_sym, "imports_symbol")

        deg: dict[str, int] = {}
        for e in edges:
            deg[e["source"]] = deg.get(e["source"], 0) + 1
            deg[e["target"]] = deg.get(e["target"], 0) + 1
        for n in nodes:
            n["degree"] = deg.get(n["id"], 0)

        return {
            "project_id": project_id,
            "mode": "detailed",
            "nodes": nodes,
            "edges": edges,
            "is_partial": is_partial,
            "files_included": files_included,
            "total_files_matched": len(file_rows),
            "symbol_count": total_symbols_extracted,
            "supported_relationships": [
                "contains_file",
                "contains_class",
                "contains_function",
                "contains_method",
                "imports",
                "imports_symbol",
                "calls",
            ],
            "unsupported_relationships": [
                "cross_file_dynamic_calls (only intra-file/self AST calls and explicit import-symbol references are extracted)"
            ],
            "technologies": techs,
            "available_languages": sorted({t["name"] for t in techs if t["category"] in {"language", "markup", "styling", "database"}} | {n["language"] for n in nodes if n.get("language")}),
            "available_frameworks": sorted({t["name"] for t in techs if t["category"] == "framework"} | set(norm_data["available_frameworks"])),
            "available_symbol_types": sorted({n["node_kind"] for n in nodes if n.get("node_kind")}),
        }

    def get_symbol_source_context(
        self, project_id: str, file_id: str, line_start: int | None = None, line_end: int | None = None
    ) -> dict[str, Any]:
        """Return bounded source code lines around a symbol for contextual inspection."""
        project = self._require_project(project_id)
        detail = self.cm.intel_repo.get_file_architecture_detail(project_id, file_id)
        if not detail:
            raise NodeNotFoundError(f"File {file_id} not found in project {project_id}")
        rel_path = detail["relative_path"]
        full_path = Path(project["root_path"]) / rel_path
        if not full_path.is_file():
            return {"file_path": rel_path, "line_start": line_start, "line_end": line_end, "snippet": ""}
        lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, (line_start or 1) - 1)
        end = min(len(lines), max(start + 15, (line_end or start + 20)))
        end = min(end, start + 40)
        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
        return {
            "file_path": rel_path,
            "line_start": start,
            "line_end": end,
            "snippet": "\n".join(numbered),
        }

    def search_nodes(
        self,
        project_id: str,
        query: str,
        language: str | None = None,
        limit: int = 30,
    ) -> ArchitectureSearchResponse:
        self._require_project(project_id)
        rows = self.cm.intel_repo.search_architecture_nodes(
            project_id=project_id,
            query=query,
            language=language,
            limit=max(1, min(100, limit)),
        )
        return ArchitectureSearchResponse(
            project_id=project_id,
            query=query,
            results=[ArchitectureSearchItem(**r) for r in rows],
        )
