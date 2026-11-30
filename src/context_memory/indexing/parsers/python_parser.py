"""Python AST-based normalized symbol and relationship parser."""

from __future__ import annotations

import ast
import posixpath

from context_memory.indexing.parsers.base import (
    LanguageParser,
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    ParserCapabilities,
    stable_symbol_id,
)


class PythonAstParser(LanguageParser):
    """Full AST parser for Python modules, classes, methods, functions, constants, inheritance, and calls."""

    parser_name = "python_ast"
    parser_version = "1.0.0"
    languages = ("python",)
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        scope_hierarchy=True,
        import_export=True,
        function_method=True,
        call_extraction=True,
        type_inheritance=True,
        source_locations=True,
        framework_extraction=False,
    )

    def parse(
        self,
        *,
        project_id: str,
        file_id: str,
        rel_path: str,
        language: str,
        text: str,
        file_hash: str,
    ) -> ParseResult:
        file_sym_id = f"file:{file_id}"
        file_sym = NormalizedSymbol(
            id=file_sym_id,
            project_id=project_id,
            parent_id=f"dir:{posixpath.dirname(rel_path) or '.'}",
            file_path=rel_path,
            symbol_name=posixpath.basename(rel_path),
            symbol_type="File",
            language="python",
            line_start=1,
            line_end=text.count("\n") + 1,
            signature=rel_path,
            source_hash=file_hash,
        )
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            file_sym.extraction_status = "parse_error"
            return ParseResult(
                symbols=[file_sym],
                extraction_status="parse_error",
                limitations=[f"Python SyntaxError at line {exc.lineno}: {exc.msg}"],
            )

        symbols: list[NormalizedSymbol] = [file_sym]
        rels: list[NormalizedRelationship] = []
        imports: list[dict[str, str]] = []
        top_defs: dict[str, str] = {}
        class_methods: dict[str, dict[str, str]] = {}

        def _vis(name: str) -> str:
            return "private" if name.startswith("_") and not name.startswith("__") else "public"

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                cid = stable_symbol_id(project_id, rel_path, "Class", file_sym_id, node.name, node.lineno)
                bases = [ast.unparse(b) for b in node.bases] if hasattr(ast, "unparse") else []
                sig = f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}"
                symbols.append(
                    NormalizedSymbol(
                        id=cid,
                        project_id=project_id,
                        parent_id=file_sym_id,
                        file_path=rel_path,
                        symbol_name=node.name,
                        symbol_type="Class",
                        language="python",
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        col_start=node.col_offset,
                        col_end=getattr(node, "end_col_offset", None),
                        signature=sig[:160],
                        visibility=_vis(node.name),
                        documentation=(ast.get_docstring(node) or "")[:240],
                        source_hash=file_hash,
                    )
                )
                rels.append(NormalizedRelationship(file_sym_id, cid, "CONTAINS", "verified", "ast.ClassDef"))
                top_defs[node.name] = cid
                for b in bases:
                    rels.append(NormalizedRelationship(cid, f"unresolved:{b}", "EXTENDS", "inferred", f"base:{b}"))
                m_map: dict[str, str] = {}
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        stype = "Constructor" if child.name == "__init__" else "Method"
                        mid = stable_symbol_id(project_id, rel_path, stype, cid, child.name, child.lineno)
                        args = [a.arg for a in child.args.args[:6]]
                        prefix = "async def" if isinstance(child, ast.AsyncFunctionDef) else "def"
                        symbols.append(
                            NormalizedSymbol(
                                id=mid,
                                project_id=project_id,
                                parent_id=cid,
                                file_path=rel_path,
                                symbol_name=child.name,
                                symbol_type=stype,
                                language="python",
                                line_start=child.lineno,
                                line_end=getattr(child, "end_lineno", child.lineno),
                                col_start=child.col_offset,
                                col_end=getattr(child, "end_col_offset", None),
                                signature=f"{prefix} {child.name}({', '.join(args)})",
                                visibility=_vis(child.name),
                                documentation=(ast.get_docstring(child) or "")[:240],
                                source_hash=file_hash,
                            )
                        )
                        rels.append(NormalizedRelationship(cid, mid, "CONTAINS", "verified", "class_body"))
                        m_map[child.name] = mid
                class_methods[node.name] = m_map

            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fid = stable_symbol_id(project_id, rel_path, "Function", file_sym_id, node.name, node.lineno)
                args = [a.arg for a in node.args.args[:6]]
                prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                symbols.append(
                    NormalizedSymbol(
                        id=fid,
                        project_id=project_id,
                        parent_id=file_sym_id,
                        file_path=rel_path,
                        symbol_name=node.name,
                        symbol_type="Function",
                        language="python",
                        line_start=node.lineno,
                        line_end=getattr(node, "end_lineno", node.lineno),
                        col_start=node.col_offset,
                        col_end=getattr(node, "end_col_offset", None),
                        signature=f"{prefix} {node.name}({', '.join(args)})",
                        visibility=_vis(node.name),
                        documentation=(ast.get_docstring(node) or "")[:240],
                        source_hash=file_hash,
                    )
                )
                rels.append(NormalizedRelationship(file_sym_id, fid, "CONTAINS", "verified", "ast.FunctionDef"))
                top_defs[node.name] = fid

            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id.isupper():
                        vid = stable_symbol_id(project_id, rel_path, "Constant", file_sym_id, tgt.id, node.lineno)
                        symbols.append(
                            NormalizedSymbol(
                                id=vid,
                                project_id=project_id,
                                parent_id=file_sym_id,
                                file_path=rel_path,
                                symbol_name=tgt.id,
                                symbol_type="Constant",
                                language="python",
                                line_start=node.lineno,
                                line_end=getattr(node, "end_lineno", node.lineno),
                                signature=tgt.id,
                                source_hash=file_hash,
                            )
                        )
                        rels.append(NormalizedRelationship(file_sym_id, vid, "DECLARES", "verified", "module_const"))

            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append({"target": alias.name, "symbol": alias.name})
            elif isinstance(node, ast.ImportFrom) and node.module:
                mod = ("." * node.level) + node.module if node.level else node.module
                for alias in node.names:
                    imports.append({"target": mod, "symbol": alias.name})

        # Verified intra-file & self.method() calls
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                m_map = class_methods.get(node.name, {})
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        caller_id = m_map.get(child.name)
                        if not caller_id:
                            continue
                        for sub in ast.walk(child):
                            if isinstance(sub, ast.Call):
                                if isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name):
                                    if sub.func.value.id == "self" and sub.func.attr in m_map and sub.func.attr != child.name:
                                        rels.append(NormalizedRelationship(caller_id, m_map[sub.func.attr], "CALLS", "verified", "self_call"))
                                elif isinstance(sub.func, ast.Name) and sub.func.id in top_defs:
                                    rels.append(NormalizedRelationship(caller_id, top_defs[sub.func.id], "CALLS", "verified", "ast.Call"))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                caller_id = top_defs.get(node.name)
                if not caller_id:
                    continue
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
                        if sub.func.id in top_defs and sub.func.id != node.name:
                            rels.append(NormalizedRelationship(caller_id, top_defs[sub.func.id], "CALLS", "verified", "ast.Call"))

        return ParseResult(symbols=symbols, relationships=rels, imports=imports, extraction_status="ok")
