"""Deterministic dependency and symbol analyzer for Python, TypeScript, JavaScript, and JSON."""

from __future__ import annotations

import ast
import json
import posixpath
import re
from pathlib import Path
from typing import Any

from context_memory.indexing.web_analyzer import analyze_html_document, parse_css_symbols, parse_js_symbols_and_refs


_TS_IMPORT_RE = re.compile(r"""import\s+(?:type\s+)?(?:[\s\S]*?from\s+)?['"]([^'"]+)['"]""")
_TS_DYNAMIC_IMPORT_RE = re.compile(r"""import\(\s*['"]([^'"]+)['"]\s*\)""")
_TS_REEXPORT_RE = re.compile(r"""export\s+(?:\*|\{[^}]*\})\s+from\s+['"]([^'"]+)['"]""")
_TS_REQUIRE_RE = re.compile(r"""require\(\s*['"]([^'"]+)['"]\s*\)""")
_TS_EXPORT_RE = re.compile(
    r"""export\s+(?:default\s+)?(?:async\s+)?(function|class|interface|type|const|let|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"""
)
_TS_COMPONENT_RE = re.compile(
    r"""(?:export\s+(?:default\s+)?)?(?:function|const)\s+([A-Z][A-Za-z0-9_]*)\s*(?:\(|=|\:)"""
)


class DependencyAnalyzer:
    """Extracts symbols and evidence-backed import/dependency relationships."""

    def analyze(self, rel_path: str, language: str, text: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        """Return (symbols, dependencies) for a source file."""
        if language == "python":
            return self._analyze_python(rel_path, text)
        if language in {"typescript", "javascript"}:
            return self._analyze_ts_js(rel_path, text)
        if language == "html":
            res = analyze_html_document(rel_path, text)
            syms = [{"symbol_name": s["symbol_name"], "symbol_kind": s["symbol_kind"]} for s in res["symbols"][:80]]
            deps = [
                {
                    "target_path": ref["path"],
                    "relation_type": "references_stylesheet" if ref["kind"] == "stylesheet" else "references_script",
                    "symbol_name": ref["kind"],
                }
                for ref in res["external_refs"]
            ]
            return syms, deps
        if language == "css":
            css_syms = parse_css_symbols(text)
            return [{"symbol_name": s["symbol_name"], "symbol_kind": s["symbol_kind"]} for s in css_syms[:80]], []
        if language == "json" and Path(rel_path).name == "package.json":
            return self._analyze_package_json(text)
        return [], []

    def candidate_target_paths(self, source_rel_path: str, raw_target: str) -> list[str]:
        """Generate candidate project relative paths for an import specifier."""
        if raw_target.startswith("."):
            base_dir = posixpath.dirname(source_rel_path)
            joined = posixpath.normpath(posixpath.join(base_dir, raw_target))
            return [
                joined,
                f"{joined}.ts",
                f"{joined}.tsx",
                f"{joined}.js",
                f"{joined}.jsx",
                f"{joined}.py",
                f"{joined}/index.ts",
                f"{joined}/index.tsx",
                f"{joined}/index.js",
                f"{joined}/__init__.py",
            ]
        if "/" not in raw_target and not raw_target.startswith("@"):
            slash = raw_target.replace(".", "/")
            return [
                f"{slash}.py",
                f"{slash}/__init__.py",
                f"src/{slash}.py",
                f"src/{slash}/__init__.py",
            ]
        return []

    def resolve_target_path(self, source_rel_path: str, raw_target: str, known_paths: set[str]) -> str | None:
        """Resolve a relative import specifier to an indexed project relative path if present."""
        for cand in self.candidate_target_paths(source_rel_path, raw_target):
            if cand in known_paths:
                return cand
        return None

    def _analyze_python(self, rel_path: str, text: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return [], []

        symbols: list[dict[str, str]] = []
        deps: list[dict[str, str]] = []
        seen_deps: set[tuple[str, str]] = set()

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                symbols.append({"symbol_name": node.name, "symbol_kind": "class"})
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append({"symbol_name": node.name, "symbol_kind": "function"})
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    key = ("imports", alias.name)
                    if key not in seen_deps:
                        seen_deps.add(key)
                        deps.append({"target_path": alias.name, "relation_type": "imports", "symbol_name": alias.name})
            elif isinstance(node, ast.ImportFrom) and node.module:
                mod = ("." * node.level) + node.module if node.level else node.module
                key = ("imports", mod)
                if key not in seen_deps:
                    seen_deps.add(key)
                    deps.append({"target_path": mod, "relation_type": "imports", "symbol_name": node.module})

        return symbols, deps

    def _analyze_ts_js(self, rel_path: str, text: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        symbols: list[dict[str, str]] = []
        seen_syms: set[str] = set()

        for kind, name in _TS_EXPORT_RE.findall(text):
            if name not in seen_syms:
                seen_syms.add(name)
                symbols.append({"symbol_name": name, "symbol_kind": kind})

        for comp in _TS_COMPONENT_RE.findall(text):
            if comp not in seen_syms:
                seen_syms.add(comp)
                symbols.append({"symbol_name": comp, "symbol_kind": "component"})

        deps: list[dict[str, str]] = []
        seen_targets: set[str] = set()
        for raw, kind in [
            *[(m, "static") for m in _TS_IMPORT_RE.findall(text)],
            *[(m, "dynamic") for m in _TS_DYNAMIC_IMPORT_RE.findall(text)],
            *[(m, "reexport") for m in _TS_REEXPORT_RE.findall(text)],
            *[(m, "require") for m in _TS_REQUIRE_RE.findall(text)],
        ]:
            if raw in seen_targets:
                continue
            seen_targets.add(raw)
            rel_type = "imports" if raw.startswith(".") else "uses_package"
            deps.append({"target_path": raw, "relation_type": rel_type, "symbol_name": kind})

        return symbols, deps

    def _analyze_package_json(self, text: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        try:
            data: dict[str, Any] = json.loads(text)
        except json.JSONDecodeError:
            return [], []
        if not isinstance(data, dict):
            return [], []
        deps: list[dict[str, str]] = []
        for pkg in list((data.get("dependencies") or {}).keys())[:30]:
            deps.append({"target_path": pkg, "relation_type": "uses_package", "symbol_name": ""})
        return [], deps


_TS_FUNC_RE = re.compile(
    r"""(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)"""
)
_TS_CLASS_RE = re.compile(r"""(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_][A-Za-z0-9_]*)""")
_TS_NAMED_IMPORT_RE = re.compile(r"""import\s+\{([^}]+)\}\s+from\s+['"]([^'"]+)['"]""")


def extract_detailed_symbols_and_calls(
    rel_path: str, language: str, text: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    """Extract hierarchical symbols (classes, functions, methods) with line ranges and verified intra-file calls."""
    symbols: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    imported_symbols: list[dict[str, str]] = []

    if language == "python":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return symbols, calls, imported_symbols

        top_funcs: set[str] = set()
        top_classes: set[str] = set()
        class_methods: dict[str, set[str]] = {}

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                top_classes.add(node.name)
                methods_set: set[str] = set()
                symbols.append(
                    {
                        "symbol_name": node.name,
                        "symbol_kind": "class",
                        "parent_symbol": "",
                        "line_start": node.lineno,
                        "line_end": getattr(node, "end_lineno", node.lineno) or node.lineno,
                        "signature": f"class {node.name}",
                    }
                )
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        methods_set.add(child.name)
                        args = [a.arg for a in child.args.args[:5]]
                        sig = f"{'async ' if isinstance(child, ast.AsyncFunctionDef) else ''}def {child.name}({', '.join(args)})"
                        symbols.append(
                            {
                                "symbol_name": child.name,
                                "symbol_kind": "method",
                                "parent_symbol": node.name,
                                "line_start": child.lineno,
                                "line_end": getattr(child, "end_lineno", child.lineno) or child.lineno,
                                "signature": sig,
                            }
                        )
                class_methods[node.name] = methods_set
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                top_funcs.add(node.name)
                args = [a.arg for a in node.args.args[:5]]
                sig = f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {node.name}({', '.join(args)})"
                symbols.append(
                    {
                        "symbol_name": node.name,
                        "symbol_kind": "function",
                        "parent_symbol": "",
                        "line_start": node.lineno,
                        "line_end": getattr(node, "end_lineno", node.lineno) or node.lineno,
                        "signature": sig,
                    }
                )
            elif isinstance(node, ast.ImportFrom) and node.module:
                mod = ("." * node.level) + node.module if node.level else node.module
                for alias in node.names:
                    if alias.name != "*":
                        imported_symbols.append({"module_spec": mod, "symbol_name": alias.name})

        def _collect_calls(fn_node: ast.AST, caller_name: str, caller_parent: str) -> None:
            seen_c: set[tuple[str, str]] = set()
            for sub in ast.walk(fn_node):
                if not isinstance(sub, ast.Call):
                    continue
                if isinstance(sub.func, ast.Name):
                    callee = sub.func.id
                    if (callee in top_funcs or callee in top_classes) and (callee != caller_name or caller_parent):
                        key = (callee, "")
                        if key not in seen_c:
                            seen_c.add(key)
                            calls.append(
                                {
                                    "caller_name": caller_name,
                                    "caller_parent": caller_parent,
                                    "callee_name": callee,
                                    "callee_parent": "",
                                    "relation_type": "calls",
                                }
                            )
                elif isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name):
                    if sub.func.value.id == "self" and caller_parent:
                        callee = sub.func.attr
                        if callee in class_methods.get(caller_parent, set()) and callee != caller_name:
                            key = (callee, caller_parent)
                            if key not in seen_c:
                                seen_c.add(key)
                                calls.append(
                                    {
                                        "caller_name": caller_name,
                                        "caller_parent": caller_parent,
                                        "callee_name": callee,
                                        "callee_parent": caller_parent,
                                        "relation_type": "calls",
                                    }
                                )

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _collect_calls(child, child.name, node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _collect_calls(node, node.name, "")

        return symbols, calls, imported_symbols

    if language == "javascript":
        js_syms, js_refs = parse_js_symbols_and_refs(text, base_line=1, parent_label="")
        for ref in js_refs:
            if ref["type"] == "calls":
                calls.append(
                    {
                        "caller_name": ref["caller"],
                        "caller_parent": "",
                        "callee_name": ref["target"],
                        "callee_parent": "",
                        "relation_type": "calls",
                    }
                )
        for m in _TS_NAMED_IMPORT_RE.finditer(text):
            mod = m.group(2)
            for part in m.group(1).split(","):
                sym = part.strip().split(" as ")[0].strip()
                if sym:
                    imported_symbols.append({"module_spec": mod, "symbol_name": sym})
        return js_syms, calls, imported_symbols

    if language == "typescript":
        seen_ts: set[tuple[str, str]] = set()

        def _line_at(offset: int) -> int:
            return text.count("\n", 0, offset) + 1

        for m in _TS_CLASS_RE.finditer(text):
            name = m.group(1)
            if (name, "class") not in seen_ts:
                seen_ts.add((name, "class"))
                ln = _line_at(m.start())
                symbols.append(
                    {
                        "symbol_name": name,
                        "symbol_kind": "class",
                        "parent_symbol": "",
                        "line_start": ln,
                        "line_end": ln,
                        "signature": f"class {name}",
                    }
                )
        for m in _TS_FUNC_RE.finditer(text):
            name = m.group(1)
            if (name, "function") not in seen_ts:
                seen_ts.add((name, "function"))
                ln = _line_at(m.start())
                symbols.append(
                    {
                        "symbol_name": name,
                        "symbol_kind": "function",
                        "parent_symbol": "",
                        "line_start": ln,
                        "line_end": ln,
                        "signature": f"function {name}({m.group(2).strip()[:60]})",
                    }
                )
        for m in _TS_EXPORT_RE.finditer(text):
            kind, name = m.group(1), m.group(2)
            if (name, kind) not in seen_ts and not any(s["symbol_name"] == name for s in symbols):
                seen_ts.add((name, kind))
                ln = _line_at(m.start())
                symbols.append(
                    {
                        "symbol_name": name,
                        "symbol_kind": kind,
                        "parent_symbol": "",
                        "line_start": ln,
                        "line_end": ln,
                        "signature": f"{kind} {name}",
                    }
                )
        for m in _TS_COMPONENT_RE.finditer(text):
            name = m.group(1)
            if not any(s["symbol_name"] == name for s in symbols):
                ln = _line_at(m.start())
                symbols.append(
                    {
                        "symbol_name": name,
                        "symbol_kind": "component",
                        "parent_symbol": "",
                        "line_start": ln,
                        "line_end": ln,
                        "signature": f"component {name}",
                    }
                )
        for m in _TS_NAMED_IMPORT_RE.finditer(text):
            mod = m.group(2)
            for part in m.group(1).split(","):
                sym = part.strip().split(" as ")[0].strip()
                if sym:
                    imported_symbols.append({"module_spec": mod, "symbol_name": sym})

    return symbols, calls, imported_symbols
