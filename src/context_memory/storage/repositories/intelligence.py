"""Repository for symbols, dependency graph, change events, timeline, and consistency warnings."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class IntelligenceRepository:
    """Persists and queries dependency graph, change events, timeline, and consistency warnings."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_file_symbols(self, file_id: str) -> list[dict[str, str]]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT symbol_name, symbol_kind FROM file_symbols WHERE file_id = ? ORDER BY symbol_name",
                (file_id,),
            ).fetchall()
            return [{"symbol_name": r["symbol_name"], "symbol_kind": r["symbol_kind"]} for r in rows]

    def replace_file_symbols_and_deps(
        self,
        project_id: str,
        file_id: str,
        symbols: list[dict[str, str]],
        deps: list[dict[str, Any]],
        is_new: bool = False,
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if not is_new:
                conn.execute("DELETE FROM file_symbols WHERE file_id = ?", (file_id,))
                conn.execute("DELETE FROM dependencies WHERE source_file_id = ?", (file_id,))
            if symbols:
                conn.executemany(
                    """
                    INSERT INTO file_symbols (id, project_id, file_id, symbol_name, symbol_kind, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (str(uuid.uuid4()), project_id, file_id, sym["symbol_name"], sym["symbol_kind"], now)
                        for sym in symbols
                    ],
                )
            if deps:
                conn.executemany(
                    """
                    INSERT INTO dependencies (
                        id, project_id, source_file_id, target_path, target_file_id,
                        relation_type, symbol_name, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(uuid.uuid4()),
                            project_id,
                            file_id,
                            dep["target_path"],
                            dep.get("target_file_id"),
                            dep["relation_type"],
                            dep.get("symbol_name", ""),
                            now,
                        )
                        for dep in deps
                    ],
                )

    def link_incoming_dependencies(
        self,
        project_id: str,
        target_file_id: str,
        target_rel_path: str,
        resolver_fn: Any | None = None,
    ) -> None:
        """Resolve any existing unresolved relative dependencies pointing to target_rel_path."""
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE dependencies
                SET target_file_id = ?
                WHERE project_id = ? AND target_file_id IS NULL AND target_path = ?
                """,
                (target_file_id, project_id, target_rel_path),
            )
            if resolver_fn is not None:
                rows = conn.execute(
                    """
                    SELECT d.id, f.relative_path AS source_rel, d.target_path
                    FROM dependencies d
                    JOIN files f ON f.id = d.source_file_id
                    WHERE d.project_id = ? AND d.target_file_id IS NULL AND d.relation_type = 'imports'
                    """,
                    (project_id,),
                ).fetchall()
                known = {target_rel_path}
                for r in rows:
                    if resolver_fn(r["source_rel"], r["target_path"], known) == target_rel_path:
                        conn.execute(
                            "UPDATE dependencies SET target_file_id = ?, target_path = ? WHERE id = ?",
                            (target_file_id, target_rel_path, r["id"]),
                        )

    def get_dependents(self, file_id: str) -> list[dict[str, Any]]:
        """Return files that depend on file_id."""
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT d.*, f.relative_path AS source_relative_path
                FROM dependencies d
                JOIN files f ON f.id = d.source_file_id
                WHERE d.target_file_id = ? AND f.status = 'indexed'
                """,
                (file_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_dependency_graph(self, project_id: str, relative_path: str | None = None) -> dict[str, Any]:
        with self.db.read_only() as conn:
            if relative_path:
                rows = conn.execute(
                    """
                    SELECT sf.relative_path AS source_path, d.target_path, tf.relative_path AS resolved_target_path,
                           d.relation_type, d.symbol_name
                    FROM dependencies d
                    JOIN files sf ON sf.id = d.source_file_id
                    LEFT JOIN files tf ON tf.id = d.target_file_id AND tf.status = 'indexed'
                    WHERE d.project_id = ? AND (sf.relative_path = ? OR tf.relative_path = ?)
                    ORDER BY sf.relative_path, d.target_path
                    """,
                    (project_id, relative_path, relative_path),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT sf.relative_path AS source_path, d.target_path, tf.relative_path AS resolved_target_path,
                           d.relation_type, d.symbol_name
                    FROM dependencies d
                    JOIN files sf ON sf.id = d.source_file_id
                    LEFT JOIN files tf ON tf.id = d.target_file_id AND tf.status = 'indexed'
                    WHERE d.project_id = ? AND sf.status = 'indexed'
                    ORDER BY sf.relative_path, d.target_path
                    """,
                    (project_id,),
                ).fetchall()
            edges = [dict(r) for r in rows]
            return {"project_id": project_id, "edge_count": len(edges), "edges": edges}

    def record_change_event(
        self,
        project_id: str,
        file_id: str | None,
        relative_path: str,
        change_type: str,
        old_hash: str,
        new_hash: str,
        added_symbols: list[str],
        removed_symbols: list[str],
        affected_dependents: list[str],
        affected_memories: list[str],
        affected_tasks: list[str],
        affected_checkpoints: list[str],
    ) -> dict[str, Any]:
        now = utc_now_iso()
        cid = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO change_events (
                    id, project_id, file_id, relative_path, change_type, old_hash, new_hash,
                    added_symbols, removed_symbols, affected_dependents,
                    affected_memories, affected_tasks, affected_checkpoints, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    project_id,
                    file_id,
                    relative_path,
                    change_type,
                    old_hash,
                    new_hash,
                    json.dumps(added_symbols),
                    json.dumps(removed_symbols),
                    json.dumps(affected_dependents),
                    json.dumps(affected_memories),
                    json.dumps(affected_tasks),
                    json.dumps(affected_checkpoints),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM change_events WHERE id = ?", (cid,)).fetchone()
            assert row is not None
            return self._change_to_dict(row)

    def list_change_events(self, project_id: str, relative_path: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if relative_path:
                rows = conn.execute(
                    "SELECT * FROM change_events WHERE project_id = ? AND relative_path = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, relative_path, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM change_events WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            return [self._change_to_dict(r) for r in rows]

    def record_timeline_event(
        self,
        project_id: str,
        event_type: str,
        title: str,
        entity_id: str = "",
        relative_path: str = "",
        agent_id: str | None = None,
        details: dict[str, Any] | None = None,
        git_commit: str = "",
    ) -> str:
        tid = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO timeline_events (
                    id, project_id, event_type, entity_id, relative_path, agent_id, title, details, git_commit, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, project_id, event_type, entity_id, relative_path, agent_id, title, json.dumps(details or {}), git_commit, now),
            )
        return tid

    def list_timeline_paginated(
        self,
        project_id: str,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return bounded timeline events and whether more items exist."""
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT * FROM timeline_events WHERE project_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (project_id, limit + 1, offset),
            ).fetchall()
            has_more = len(rows) > limit
            out = []
            for r in rows[:limit]:
                d = dict(r)
                d["details"] = json.loads(d["details"]) if d.get("details") else {}
                out.append(d)
            return out, has_more

    def list_timeline(
        self,
        project_id: str,
        event_type: str | None = None,
        relative_path: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            clauses = ["project_id = ?"]
            params: list[Any] = [project_id]
            if event_type:
                clauses.append("event_type = ?")
                params.append(event_type)
            if relative_path:
                clauses.append("relative_path = ?")
                params.append(relative_path)
            params.append(limit)
            rows = conn.execute(
                f"SELECT * FROM timeline_events WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d["details"]) if d.get("details") else {}
                out.append(d)
            return out

    def replace_consistency_warnings(self, project_id: str, warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Sync detected consistency warnings while preserving lifecycle history and preventing duplicates."""
        import hashlib

        now = utc_now_iso()
        seen_keys: set[str] = set()
        with self.db.transaction() as conn:
            existing_rows = conn.execute(
                "SELECT * FROM consistency_warnings WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            by_key: dict[str, dict[str, Any]] = {}
            for r in existing_rows:
                d = dict(r)
                k = d.get("warning_key") or ""
                if k:
                    by_key[k] = d

            for w in warnings:
                sources = sorted(str(s) for s in w.get("affected_sources", []))
                raw_key = f"{project_id}|{w['warning_type']}|{'|'.join(sources)}|{w['description'].strip().lower()}"
                wkey = w.get("warning_key") or hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]
                seen_keys.add(wkey)
                ex = by_key.get(wkey)
                if ex:
                    hist = json.loads(ex.get("status_history") or "[]")
                    cur_status = ex.get("status", "open")
                    if cur_status == "dismissed":
                        # Never auto-reopen or overwrite dismissed warnings
                        conn.execute(
                            "UPDATE consistency_warnings SET last_seen_at = ?, updated_at = ? WHERE id = ?",
                            (now, now, ex["id"]),
                        )
                        continue
                    if cur_status == "resolved":
                        cur_status = "reopened"
                        hist.append({"from": "resolved", "to": "reopened", "at": now, "reason": "Condition reappeared"})
                        conn.execute(
                            """
                            UPDATE consistency_warnings
                            SET status = 'reopened', reopened_at = ?, last_seen_at = ?, updated_at = ?,
                                severity = ?, description = ?, affected_sources = ?, evidence = ?,
                                confidence = ?, suggested_investigation = ?, status_history = ?
                            WHERE id = ?
                            """,
                            (
                                now,
                                now,
                                now,
                                w["severity"],
                                w["description"],
                                json.dumps(w.get("affected_sources", [])),
                                w.get("evidence", ""),
                                float(w.get("confidence", 0.8)),
                                w.get("suggested_investigation", ""),
                                json.dumps(hist),
                                ex["id"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE consistency_warnings
                            SET last_seen_at = ?, updated_at = ?, severity = ?, description = ?,
                                affected_sources = ?, evidence = ?, confidence = ?, suggested_investigation = ?
                            WHERE id = ?
                            """,
                            (
                                now,
                                now,
                                w["severity"],
                                w["description"],
                                json.dumps(w.get("affected_sources", [])),
                                w.get("evidence", ""),
                                float(w.get("confidence", 0.8)),
                                w.get("suggested_investigation", ""),
                                ex["id"],
                            ),
                        )
                else:
                    hist = [{"from": None, "to": "open", "at": now, "reason": "Detected by consistency check"}]
                    conn.execute(
                        """
                        INSERT INTO consistency_warnings (
                            id, project_id, warning_key, warning_type, severity, description,
                            affected_sources, evidence, confidence, suggested_investigation,
                            status, created_at, updated_at, last_seen_at, status_history
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            project_id,
                            wkey,
                            w["warning_type"],
                            w["severity"],
                            w["description"],
                            json.dumps(w.get("affected_sources", [])),
                            w.get("evidence", ""),
                            float(w.get("confidence", 0.8)),
                            w.get("suggested_investigation", ""),
                            now,
                            now,
                            now,
                            json.dumps(hist),
                        ),
                    )

            # Auto-resolve previously open/reopened warnings no longer detected without deleting history
            for ex in existing_rows:
                k = ex["warning_key"] or ""
                if k and k not in seen_keys and ex["status"] in {"open", "reopened"}:
                    hist = json.loads(ex["status_history"] or "[]")
                    hist.append({"from": ex["status"], "to": "resolved", "at": now, "reason": "Condition no longer detected"})
                    conn.execute(
                        """
                        UPDATE consistency_warnings
                        SET status = 'resolved', resolved_at = ?, updated_at = ?,
                            resolution_note = 'Condition no longer detected during assessment',
                            status_history = ?
                        WHERE id = ?
                        """,
                        (now, now, json.dumps(hist), ex["id"]),
                    )
        return self.list_consistency_warnings(project_id)

    def list_consistency_warnings(self, project_id: str, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if active_only:
                rows = conn.execute(
                    "SELECT * FROM consistency_warnings WHERE project_id = ? AND status IN ('open', 'acknowledged', 'reopened') ORDER BY severity ASC, created_at DESC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM consistency_warnings WHERE project_id = ? ORDER BY created_at DESC",
                    (project_id,),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["affected_sources"] = json.loads(d["affected_sources"]) if d.get("affected_sources") else []
                d["status_history"] = json.loads(d["status_history"]) if d.get("status_history") else []
                out.append(d)
            return out

    def invalidate_context_packages_for_file(self, project_id: str, relative_path: str) -> int:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT id, dependency_hashes FROM context_packages WHERE project_id = ? AND invalidated = 0",
                (project_id,),
            ).fetchall()
            to_invalidate = []
            for r in rows:
                dep_hashes = json.loads(r["dependency_hashes"]) if r["dependency_hashes"] else {}
                if relative_path in dep_hashes:
                    to_invalidate.append(r["id"])
            if not to_invalidate:
                return 0
            placeholders = ",".join("?" for _ in to_invalidate)
            cur = conn.execute(
                f"UPDATE context_packages SET invalidated = 1 WHERE id IN ({placeholders})",
                to_invalidate,
            )
            return cur.rowcount

    def store_prepared_package(
        self,
        project_id: str,
        fingerprint: str,
        task_description: str,
        dependency_hashes: dict[str, str],
        payload: dict[str, Any],
        estimated_tokens: int,
        session_id: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        pkg_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO context_packages (
                    id, project_id, session_id, agent_id, fingerprint, task_description,
                    status, estimated_tokens, dependency_hashes, invalidated, package_payload, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'prepared', ?, ?, 0, ?, ?)
                """,
                (
                    pkg_id,
                    project_id,
                    session_id,
                    agent_id,
                    fingerprint,
                    task_description,
                    estimated_tokens,
                    json.dumps(dependency_hashes),
                    json.dumps(payload),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM context_packages WHERE id = ?", (pkg_id,)).fetchone()
            assert row is not None
            return dict(row)

    def get_valid_cached_package(self, project_id: str, fingerprint: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT * FROM context_packages
                WHERE project_id = ? AND fingerprint = ? AND invalidated = 0 AND package_payload != '{}'
                ORDER BY created_at DESC LIMIT 1
                """,
                (project_id, fingerprint),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["dependency_hashes"] = json.loads(d["dependency_hashes"]) if d.get("dependency_hashes") else {}
            d["package_payload"] = json.loads(d["package_payload"]) if d.get("package_payload") else {}
            return d

    def get_cache_status(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            total = conn.execute(
                "SELECT COUNT(*) AS cnt FROM context_packages WHERE project_id = ?", (project_id,)
            ).fetchone()["cnt"]
            valid = conn.execute(
                "SELECT COUNT(*) AS cnt FROM context_packages WHERE project_id = ? AND invalidated = 0",
                (project_id,),
            ).fetchone()["cnt"]
            invalidated = conn.execute(
                "SELECT COUNT(*) AS cnt FROM context_packages WHERE project_id = ? AND invalidated = 1",
                (project_id,),
            ).fetchone()["cnt"]
            return {
                "project_id": project_id,
                "total_cached_packages": int(total),
                "valid_packages": int(valid),
                "invalidated_packages": int(invalidated),
            }

    def get_architecture_statistics(self, project_id: str) -> dict[str, Any]:
        """Compute graph statistics, eligible module coverage, and circular dependency groups."""
        with self.db.read_only() as conn:
            total_files = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM files WHERE project_id = ? AND status = 'indexed'",
                    (project_id,),
                ).fetchone()["cnt"]
            )
            eligible_modules = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM files
                    WHERE project_id = ? AND status = 'indexed'
                      AND language IN ('python', 'typescript', 'javascript')
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )
            analyzed_modules = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM files f
                    WHERE f.project_id = ? AND f.status = 'indexed'
                      AND f.language IN ('python', 'typescript', 'javascript')
                      AND (
                        EXISTS (SELECT 1 FROM file_symbols fs WHERE fs.file_id = f.id)
                        OR EXISTS (SELECT 1 FROM dependencies d WHERE d.source_file_id = f.id OR d.target_file_id = f.id)
                      )
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )
            modules_with_dependencies = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM files f
                    WHERE f.project_id = ? AND f.status = 'indexed'
                      AND f.language IN ('python', 'typescript', 'javascript')
                      AND EXISTS (SELECT 1 FROM dependencies d WHERE d.source_file_id = f.id OR d.target_file_id = f.id)
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )
            resolved_rows = conn.execute(
                """
                SELECT d.source_file_id, d.target_file_id
                FROM dependencies d
                JOIN files sf ON sf.id = d.source_file_id
                JOIN files tf ON tf.id = d.target_file_id
                WHERE d.project_id = ? AND sf.status = 'indexed' AND tf.status = 'indexed'
                  AND d.target_file_id IS NOT NULL
                """,
                (project_id,),
            ).fetchall()
            resolved_edges = len(resolved_rows)
            unresolved_edges = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM dependencies d
                    JOIN files sf ON sf.id = d.source_file_id
                    WHERE d.project_id = ? AND sf.status = 'indexed'
                      AND d.relation_type = 'imports' AND d.target_file_id IS NULL
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )

        circular_groups = self._count_circular_sccs(
            [(r["source_file_id"], r["target_file_id"]) for r in resolved_rows]
        )
        total_edges = resolved_edges + unresolved_edges
        unsupported_files = max(0, total_files - eligible_modules)
        coverage_pct = round((analyzed_modules / eligible_modules) * 100.0, 1) if eligible_modules > 0 else 0.0
        return {
            "total_files": total_files,
            "eligible_modules": eligible_modules,
            "analyzed_modules": analyzed_modules,
            "analyzed_files": analyzed_modules,
            "modules_with_dependencies": modules_with_dependencies,
            "resolved_edges": resolved_edges,
            "unresolved_edges": unresolved_edges,
            "total_edges": total_edges,
            "unsupported_files": unsupported_files,
            "circular_groups": circular_groups,
            "coverage_percentage": coverage_pct,
        }

    def get_architecture_subgraph(
        self,
        project_id: str,
        language: str | None = None,
        search: str | None = None,
        include_unresolved: bool = True,
        focus_file_id: str | None = None,
        limit: int = 120,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a bounded subgraph of nodes and edges for interactive exploration."""
        with self.db.read_only() as conn:
            if focus_file_id:
                neighbor_rows = conn.execute(
                    """
                    SELECT DISTINCT target_file_id AS fid FROM dependencies
                    WHERE project_id = ? AND source_file_id = ? AND target_file_id IS NOT NULL
                    UNION
                    SELECT DISTINCT source_file_id AS fid FROM dependencies
                    WHERE project_id = ? AND target_file_id = ?
                    """,
                    (project_id, focus_file_id, project_id, focus_file_id),
                ).fetchall()
                focus_ids = [focus_file_id, *[r["fid"] for r in neighbor_rows]]
                placeholders = ",".join("?" for _ in focus_ids)
                file_rows = conn.execute(
                    f"""
                    SELECT f.id, f.relative_path, f.language, f.file_size, f.indexed_at,
                           COALESCE(file_summaries_fts.summary, '') AS summary
                    FROM files f
                    LEFT JOIN file_summaries_fts ON file_summaries_fts.file_id = f.id
                    WHERE f.project_id = ? AND f.status = 'indexed' AND f.id IN ({placeholders})
                    ORDER BY f.relative_path
                    LIMIT ?
                    """,
                    [project_id, *focus_ids, limit],
                ).fetchall()
                total_matching_nodes = len(focus_ids)
            else:
                clauses = ["f.project_id = ?", "f.status = 'indexed'"]
                params: list[Any] = [project_id]
                if language:
                    clauses.append("f.language = ?")
                    params.append(language.lower())
                elif not (search and search.strip()):
                    clauses.append("f.language IN ('python', 'typescript', 'javascript')")
                if search and search.strip():
                    term = f"%{search.strip()}%"
                    clauses.append(
                        "(f.relative_path LIKE ? OR EXISTS (SELECT 1 FROM file_symbols fs WHERE fs.file_id = f.id AND fs.symbol_name LIKE ?))"
                    )
                    params.extend([term, term])

                where_sql = " AND ".join(clauses)
                total_matching_nodes = int(
                    conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM files f WHERE {where_sql}",
                        params,
                    ).fetchone()["cnt"]
                )

                # Prioritize code files and files participating in dependencies
                sql = f"""
                    SELECT f.id, f.relative_path, f.language, f.file_size, f.indexed_at,
                           COALESCE(file_summaries_fts.summary, '') AS summary,
                           (SELECT COUNT(*) FROM dependencies d WHERE d.source_file_id = f.id OR d.target_file_id = f.id) AS deg
                    FROM files f
                    LEFT JOIN file_summaries_fts ON file_summaries_fts.file_id = f.id
                    WHERE {where_sql}
                    ORDER BY deg DESC, f.relative_path ASC
                    LIMIT ? OFFSET ?
                """
                params.extend([limit, offset])
                file_rows = conn.execute(sql, params).fetchall()

            node_ids = [r["id"] for r in file_rows]
            if not node_ids:
                return {"nodes": [], "edges": [], "is_partial": False, "total_matching_nodes": 0}

            ph = ",".join("?" for _ in node_ids)
            sym_counts = {
                r["file_id"]: int(r["cnt"])
                for r in conn.execute(
                    f"SELECT file_id, COUNT(*) AS cnt FROM file_symbols WHERE file_id IN ({ph}) GROUP BY file_id",
                    node_ids,
                ).fetchall()
            }
            out_counts = {
                r["source_file_id"]: int(r["cnt"])
                for r in conn.execute(
                    f"SELECT source_file_id, COUNT(*) AS cnt FROM dependencies WHERE source_file_id IN ({ph}) GROUP BY source_file_id",
                    node_ids,
                ).fetchall()
            }
            in_counts = {
                r["target_file_id"]: int(r["cnt"])
                for r in conn.execute(
                    f"SELECT target_file_id, COUNT(*) AS cnt FROM dependencies WHERE target_file_id IN ({ph}) GROUP BY target_file_id",
                    node_ids,
                ).fetchall()
            }

            if include_unresolved:
                edge_rows = conn.execute(
                    f"""
                    SELECT d.id, d.source_file_id, d.target_file_id, d.target_path, d.relation_type, d.symbol_name
                    FROM dependencies d
                    WHERE d.project_id = ? AND d.source_file_id IN ({ph})
                      AND (d.target_file_id IN ({ph}) OR (d.relation_type = 'imports' AND d.target_file_id IS NULL))
                    """,
                    [project_id, *node_ids, *node_ids],
                ).fetchall()
            else:
                edge_rows = conn.execute(
                    f"""
                    SELECT d.id, d.source_file_id, d.target_file_id, d.target_path, d.relation_type, d.symbol_name
                    FROM dependencies d
                    WHERE d.project_id = ? AND d.source_file_id IN ({ph}) AND d.target_file_id IN ({ph})
                    """,
                    [project_id, *node_ids, *node_ids],
                ).fetchall()

        nodes = []
        for r in file_rows:
            fid = r["id"]
            rel = r["relative_path"]
            nodes.append(
                {
                    "id": fid,
                    "file_path": rel,
                    "label": rel.rsplit("/", 1)[-1],
                    "language": r["language"],
                    "file_type": self._classify_file_type(rel, r["language"]),
                    "symbol_count": sym_counts.get(fid, 0),
                    "dependency_count": out_counts.get(fid, 0) + in_counts.get(fid, 0),
                    "summary": r["summary"],
                    "is_unresolved": False,
                }
            )

        edges = []
        seen_virtual_unresolved: dict[str, str] = {}
        for er in edge_rows:
            target_id = er["target_file_id"]
            is_resolved = target_id is not None
            if not is_resolved:
                tpath = er["target_path"]
                if tpath not in seen_virtual_unresolved:
                    vid = f"unresolved:{tpath}"
                    seen_virtual_unresolved[tpath] = vid
                    nodes.append(
                        {
                            "id": vid,
                            "file_path": tpath,
                            "label": tpath.rsplit("/", 1)[-1],
                            "language": "unresolved",
                            "file_type": "unresolved",
                            "symbol_count": 0,
                            "dependency_count": 1,
                            "summary": f"Unresolved import target: {tpath}",
                            "is_unresolved": True,
                        }
                    )
                target_id = seen_virtual_unresolved[tpath]

            edges.append(
                {
                    "id": er["id"],
                    "source": er["source_file_id"],
                    "target": target_id,
                    "target_path": er["target_path"],
                    "dependency_type": er["symbol_name"] or er["relation_type"],
                    "relation_type": er["relation_type"],
                    "is_resolved": is_resolved,
                }
            )

        return {
            "nodes": nodes,
            "edges": edges,
            "is_partial": total_matching_nodes > len(file_rows),
            "total_matching_nodes": total_matching_nodes,
        }

    def get_file_architecture_detail(self, project_id: str, file_id: str) -> dict[str, Any] | None:
        """Fetch full detail for a single file node without loading the rest of the graph."""
        with self.db.read_only() as conn:
            frow = conn.execute(
                """
                SELECT f.*, COALESCE(file_summaries_fts.summary, '') AS summary
                FROM files f
                LEFT JOIN file_summaries_fts ON file_summaries_fts.file_id = f.id
                WHERE f.project_id = ? AND f.id = ? AND f.status = 'indexed'
                """,
                (project_id, file_id),
            ).fetchone()
            if not frow:
                return None

            symbols = conn.execute(
                "SELECT symbol_name, symbol_kind FROM file_symbols WHERE file_id = ? ORDER BY symbol_name",
                (file_id,),
            ).fetchall()

            outgoing = conn.execute(
                """
                SELECT d.id, d.target_file_id, d.target_path, d.relation_type, d.symbol_name,
                       tf.relative_path AS resolved_path, tf.language AS target_language
                FROM dependencies d
                LEFT JOIN files tf ON tf.id = d.target_file_id AND tf.status = 'indexed'
                WHERE d.project_id = ? AND d.source_file_id = ?
                ORDER BY d.relation_type, d.target_path
                """,
                (project_id, file_id),
            ).fetchall()

            incoming = conn.execute(
                """
                SELECT d.id, d.source_file_id, sf.relative_path AS source_path, sf.language AS source_language,
                       d.relation_type, d.symbol_name
                FROM dependencies d
                JOIN files sf ON sf.id = d.source_file_id AND sf.status = 'indexed'
                WHERE d.project_id = ? AND d.target_file_id = ?
                ORDER BY sf.relative_path
                """,
                (project_id, file_id),
            ).fetchall()

            stale_count = int(
                conn.execute(
                    """
                    SELECT COUNT(DISTINCT m.id) AS cnt
                    FROM memories m
                    JOIN memory_sources ms ON ms.memory_id = m.id
                    WHERE ms.file_id = ? AND m.freshness != 'current'
                    """,
                    (file_id,),
                ).fetchone()["cnt"]
            )

        return {
            "id": frow["id"],
            "relative_path": frow["relative_path"],
            "label": frow["relative_path"].rsplit("/", 1)[-1],
            "language": frow["language"],
            "file_type": self._classify_file_type(frow["relative_path"], frow["language"]),
            "file_size": int(frow["file_size"]),
            "indexed_at": frow["indexed_at"],
            "summary": frow["summary"],
            "stale_memories_count": stale_count,
            "symbols": [{"symbol_name": s["symbol_name"], "symbol_kind": s["symbol_kind"]} for s in symbols],
            "outgoing": [
                {
                    "edge_id": o["id"],
                    "file_id": o["target_file_id"],
                    "path": o["resolved_path"] or o["target_path"],
                    "relation_type": o["relation_type"],
                    "dependency_type": o["symbol_name"] or o["relation_type"],
                    "is_resolved": o["resolved_path"] is not None,
                }
                for o in outgoing
            ],
            "incoming": [
                {
                    "edge_id": inc["id"],
                    "file_id": inc["source_file_id"],
                    "path": inc["source_path"],
                    "relation_type": inc["relation_type"],
                    "dependency_type": inc["symbol_name"] or inc["relation_type"],
                    "is_resolved": True,
                }
                for inc in incoming
            ],
        }

    def search_architecture_nodes(
        self,
        project_id: str,
        query: str,
        language: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Search files by relative path or exported symbol name."""
        term = f"%{query.strip()}%"
        with self.db.read_only() as conn:
            clauses = [
                "f.project_id = ?",
                "f.status = 'indexed'",
                "(f.relative_path LIKE ? OR EXISTS (SELECT 1 FROM file_symbols fs WHERE fs.file_id = f.id AND fs.symbol_name LIKE ?))",
            ]
            params: list[Any] = [project_id, term, term]
            if language:
                clauses.append("f.language = ?")
                params.append(language.lower())
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT f.id, f.relative_path, f.language
                FROM files f
                WHERE {' AND '.join(clauses)}
                ORDER BY f.relative_path
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "file_path": r["relative_path"],
                    "label": r["relative_path"].rsplit("/", 1)[-1],
                    "language": r["language"],
                    "file_type": self._classify_file_type(r["relative_path"], r["language"]),
                }
                for r in rows
            ]

    @staticmethod
    def _classify_file_type(rel_path: str, language: str) -> str:
        if language in {"python", "typescript", "javascript"}:
            return "source"
        if language in {"markdown", "rst"}:
            return "documentation"
        if language in {"json", "toml", "yaml"}:
            return "configuration"
        return "other"

    @staticmethod
    def _count_circular_sccs(edges: list[tuple[str, str]]) -> int:
        """Count strongly connected components with >= 2 nodes (circular dependency groups)."""
        adj: dict[str, list[str]] = {}
        nodes: set[str] = set()
        for u, v in edges:
            adj.setdefault(u, []).append(v)
            nodes.add(u)
            nodes.add(v)

        index_counter = 0
        indices: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        circular_count = 0

        for start in nodes:
            if start in indices:
                continue
            call_stack: list[tuple[str, int]] = [(start, 0)]
            indices[start] = lowlink[start] = index_counter
            index_counter += 1
            stack.append(start)
            on_stack.add(start)

            while call_stack:
                v, idx = call_stack[-1]
                neighbors = adj.get(v, [])
                if idx < len(neighbors):
                    call_stack[-1] = (v, idx + 1)
                    w = neighbors[idx]
                    if w not in indices:
                        indices[w] = lowlink[w] = index_counter
                        index_counter += 1
                        stack.append(w)
                        on_stack.add(w)
                        call_stack.append((w, 0))
                    elif w in on_stack:
                        lowlink[v] = min(lowlink[v], indices[w])
                else:
                    call_stack.pop()
                    if call_stack:
                        parent = call_stack[-1][0]
                        lowlink[parent] = min(lowlink[parent], lowlink[v])
                    if lowlink[v] == indices[v]:
                        scc: list[str] = []
                        while True:
                            w = stack.pop()
                            on_stack.remove(w)
                            scc.append(w)
                            if w == v:
                                break
                        if len(scc) >= 2:
                            circular_count += 1
        return circular_count

    @staticmethod
    def _change_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        for k in (
            "added_symbols",
            "removed_symbols",
            "affected_dependents",
            "affected_memories",
            "affected_tasks",
            "affected_checkpoints",
        ):
            d[k] = json.loads(d[k]) if d.get(k) else []
        return d

    def replace_project_technologies(self, project_id: str, techs: list[dict[str, Any]]) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM project_technologies WHERE project_id = ?", (project_id,))
            if techs:
                conn.executemany(
                    """
                    INSERT INTO project_technologies (id, project_id, name, category, confidence, evidence_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(uuid.uuid4()),
                            project_id,
                            t["name"],
                            t["category"],
                            float(t.get("confidence", 0.8)),
                            json.dumps(t.get("evidence", [])),
                            now,
                        )
                        for t in techs
                    ],
                )

    def get_project_technologies(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT name, category, confidence, evidence_json, updated_at FROM project_technologies WHERE project_id = ? ORDER BY confidence DESC, category, name",
                (project_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            out.append(d)
        return out

    def replace_file_arch_graph(
        self,
        project_id: str,
        file_id: str,
        symbols: list[dict[str, Any]],
        relationships: list[dict[str, Any]],
        parser_version: str = "1.0.0",
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM arch_relationships WHERE file_id = ?", (file_id,))
            conn.execute("DELETE FROM arch_symbols WHERE file_id = ?", (file_id,))
            if symbols:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO arch_symbols (
                        id, project_id, file_id, parent_id, file_path, symbol_name, symbol_type,
                        language, framework, line_start, line_end, col_start, col_end,
                        signature, visibility, documentation, extraction_status, source_hash, parser_version, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            s["id"],
                            project_id,
                            file_id,
                            s.get("parent_id", ""),
                            s["file_path"],
                            s["symbol_name"],
                            s["symbol_type"],
                            s["language"],
                            s.get("framework", ""),
                            s.get("line_start"),
                            s.get("line_end"),
                            s.get("col_start"),
                            s.get("col_end"),
                            s.get("signature", ""),
                            s.get("visibility", "public"),
                            s.get("documentation", ""),
                            s.get("extraction_status", "ok"),
                            s.get("source_hash", ""),
                            parser_version,
                            now,
                        )
                        for s in symbols
                    ],
                )
            if relationships:
                conn.executemany(
                    """
                    INSERT INTO arch_relationships (
                        id, project_id, file_id, source_id, target_id, relationship_type, confidence_kind, evidence, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(uuid.uuid4()),
                            project_id,
                            file_id,
                            r["source_id"],
                            r["target_id"],
                            r["relationship_type"],
                            r.get("confidence_kind", "verified"),
                            r.get("evidence", ""),
                            now,
                        )
                        for r in relationships
                    ],
                )

    def delete_file_arch_graph(self, file_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM arch_relationships WHERE file_id = ?", (file_id,))
            conn.execute("DELETE FROM arch_symbols WHERE file_id = ?", (file_id,))

    def get_normalized_arch_graph(
        self,
        project_id: str,
        *,
        language: str | None = None,
        framework: str | None = None,
        symbol_type: str | None = None,
        search: str | None = None,
        focus_file_id: str | None = None,
        limit: int = 400,
    ) -> dict[str, Any]:
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if language:
            where.append("LOWER(language) = LOWER(?)")
            params.append(language)
        if framework:
            where.append("LOWER(framework) = LOWER(?)")
            params.append(framework)
        if symbol_type:
            where.append("LOWER(symbol_type) = LOWER(?)")
            params.append(symbol_type)
        if focus_file_id:
            where.append("file_id = ?")
            params.append(focus_file_id)
        if search:
            like = f"%{search.strip().lower()}%"
            where.append("(LOWER(symbol_name) LIKE ? OR LOWER(file_path) LIKE ? OR LOWER(signature) LIKE ?)")
            params.extend([like, like, like])

        with self.db.read_only() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM arch_symbols WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
            total_matching = int(total_row["cnt"]) if total_row else 0
            sym_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT * FROM arch_symbols
                    WHERE {' AND '.join(where)}
                    ORDER BY file_path, COALESCE(line_start, 0), symbol_name
                    LIMIT ?
                    """,
                    [*params, max(1, min(800, limit))],
                ).fetchall()
            ]
            lang_rows = conn.execute(
                "SELECT DISTINCT language FROM arch_symbols WHERE project_id = ? ORDER BY language",
                (project_id,),
            ).fetchall()
            fw_rows = conn.execute(
                "SELECT DISTINCT framework FROM arch_symbols WHERE project_id = ? AND framework != '' ORDER BY framework",
                (project_id,),
            ).fetchall()
            type_rows = conn.execute(
                "SELECT DISTINCT symbol_type FROM arch_symbols WHERE project_id = ? ORDER BY symbol_type",
                (project_id,),
            ).fetchall()
            sym_ids = {r["id"] for r in sym_rows}
            rel_rows: list[dict[str, Any]] = []
            if sym_ids:
                ph = ",".join("?" for _ in sym_ids)
                rel_rows = [
                    dict(r)
                    for r in conn.execute(
                        f"""
                        SELECT source_id, target_id, relationship_type, confidence_kind, evidence
                        FROM arch_relationships
                        WHERE project_id = ? AND source_id IN ({ph}) AND target_id IN ({ph})
                        """,
                        [project_id, *sym_ids, *sym_ids],
                    ).fetchall()
                ]

        return {
            "symbols": sym_rows,
            "relationships": rel_rows,
            "total_matching": total_matching,
            "is_partial": total_matching > len(sym_rows),
            "available_languages": [r["language"] for r in lang_rows],
            "available_frameworks": [r["framework"] for r in fw_rows],
            "available_symbol_types": [r["symbol_type"] for r in type_rows],
        }
