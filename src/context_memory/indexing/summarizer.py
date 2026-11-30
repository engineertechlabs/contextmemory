"""Deterministic, content-aware file summarizer for Markdown, TS/JS, JSON, Python, and configs."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path


_TS_IMPORT_RE = re.compile(r"""import\s+(?:[\s\S]*?from\s+)?['"]([^'"]+)['"]""")
_JS_FUNC_RE = re.compile(r"\b(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_JS_WINDOW_RE = re.compile(r"\bwindow\.([A-Za-z_][A-Za-z0-9_]*)\s*=")
_TS_EXPORT_RE = re.compile(
    r"""export\s+(?:default\s+)?(?:async\s+)?(?:function|class|interface|type|const|let|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"""
)
_TS_COMPONENT_RE = re.compile(
    r"""(?:export\s+(?:default\s+)?)?(?:function|const)\s+([A-Z][A-Za-z0-9_]*)\s*(?:\(|=|\:)"""
)
_CONSTRAINT_SIGNAL_RE = re.compile(
    r"""\b(must|never|always|do not|don't|required|constraint|forbidden|cannot|only|ownerfield|rls)\b""",
    re.IGNORECASE,
)


def summarize_content(rel_path: str, language: str, text: str, max_chars: int = 1500) -> str:
    """Generate a rich, deterministic, content-aware summary from decoded file text."""
    lines = text.splitlines()
    line_count = len(lines)

    if language == "python":
        summary = _summarize_python(rel_path, text, line_count)
    elif language == "markdown":
        summary = _summarize_markdown(rel_path, lines, line_count)
    elif language in {"javascript", "typescript"}:
        summary = _summarize_ts_js(rel_path, language, text, line_count)
    elif language == "json":
        summary = _summarize_json(rel_path, text, line_count)
    else:
        non_empty = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")][:8]
        preview = " | ".join(non_empty)
        summary = f"{language} {rel_path} ({line_count} lines). {preview}"

    if len(summary) > max_chars:
        return summary[: max_chars - 3] + "..."
    return summary


def _strip_frontmatter(lines: list[str]) -> tuple[dict[str, str], list[str]]:
    """Extract optional YAML frontmatter key-values and return remaining Markdown lines."""
    if not lines or lines[0].strip() != "---":
        return {}, lines
    meta: dict[str, str] = {}
    for idx in range(1, min(len(lines), 40)):
        s = lines[idx].strip()
        if s == "---":
            return meta, lines[idx + 1 :]
        if ":" in s:
            k, v = s.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    return {}, lines


def _summarize_markdown(rel_path: str, lines: list[str], line_count: int) -> str:
    meta, body_lines = _strip_frontmatter(lines)

    sections: list[tuple[str, list[str]]] = []
    current_heading = "Overview"
    current_body: list[str] = []
    in_code_block = False

    for raw in body_lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        if stripped.startswith("#"):
            if current_body:
                sections.append((current_heading, current_body))
            current_heading = stripped.lstrip("#").strip()
            current_body = []
        elif stripped:
            # Summarize markdown table rows compactly by extracting column/field names
            if stripped.startswith("|") and stripped.endswith("|"):
                if set(stripped.replace("|", "").replace("-", "").replace(":", "").strip()) == set():
                    continue
                cells = [c.strip().strip("`") for c in stripped.strip("|").split("|") if c.strip()]
                if cells:
                    current_body.append(cells[0] if len(cells) == 1 else f"{cells[0]} ({cells[1]})")
            else:
                current_body.append(stripped)

    if current_body:
        sections.append((current_heading, current_body))

    parts = [f"Markdown {rel_path} ({line_count} lines)."]
    if meta.get("description"):
        parts.append(f"Summary: {meta['description'][:240]}")

    for heading, body in sections[:6]:
        snippet = " ".join(body)[:240]
        if snippet:
            parts.append(f"[{heading}]: {snippet}")

    rules = [
        ln.strip()
        for ln in body_lines
        if ln.strip() and not ln.strip().startswith("#") and _CONSTRAINT_SIGNAL_RE.search(ln)
    ][:3]
    if rules:
        parts.append("Key rules: " + " | ".join(r[:160] for r in rules))

    if len(parts) == 1:
        # Headings-only markdown fallback
        headings = [ln.lstrip("#").strip() for ln in body_lines if ln.lstrip().startswith("#")][:8]
        if headings:
            parts.append("Headings: " + "; ".join(headings))

    return " ".join(parts)


def _summarize_ts_js(rel_path: str, language: str, text: str, line_count: int) -> str:
    imports = list(dict.fromkeys(_TS_IMPORT_RE.findall(text)))
    external_deps = [imp for imp in imports if not imp.startswith(".")]
    local_deps = [imp for imp in imports if imp.startswith(".")]

    exports = list(dict.fromkeys(_TS_EXPORT_RE.findall(text)))
    components = list(dict.fromkeys(_TS_COMPONENT_RE.findall(text)))
    funcs = list(dict.fromkeys(_JS_FUNC_RE.findall(text)))
    globals_ = list(dict.fromkeys(_JS_WINDOW_RE.findall(text)))

    is_entry = (
        Path(rel_path).name in {"main.tsx", "main.ts", "index.tsx", "index.ts", "vite.config.ts"}
        or "createRoot(" in text
        or "ReactDOM.render(" in text
    )

    parts = [f"{language} {rel_path} ({line_count} lines)."]
    if is_entry:
        parts.append("Role: entry point / bootstrap.")
    if globals_:
        parts.append(f"Globals: {', '.join(globals_[:8])}.")
    if components:
        parts.append(f"Components/Types: {', '.join(components[:8])}.")
    if exports:
        parts.append(f"Exports: {', '.join(exports[:12])}.")
    if funcs:
        parts.append(f"Functions: {', '.join(funcs[:24])}.")
    if local_deps:
        parts.append(f"Module imports: {', '.join(local_deps[:8])}.")
    if external_deps:
        parts.append(f"External deps: {', '.join(external_deps[:8])}.")
    return " ".join(parts)


def _summarize_json(rel_path: str, text: str, line_count: int) -> str:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return f"json {rel_path} ({line_count} lines, invalid JSON)."

    if not isinstance(data, dict):
        return f"json {rel_path} ({line_count} lines, {type(data).__name__} root)."

    name = Path(rel_path).name
    if name == "package.json":
        pkg_name = data.get("name", "unnamed")
        scripts = list((data.get("scripts") or {}).keys())[:8]
        deps = list((data.get("dependencies") or {}).keys())[:12]
        dev_deps = list((data.get("devDependencies") or {}).keys())[:10]
        parts = [f"Manifest {rel_path}: package '{pkg_name}' ({data.get('version', '0.0.0')})."]
        if scripts:
            parts.append(f"Scripts: {', '.join(scripts)}.")
        if deps:
            parts.append(f"Dependencies: {', '.join(deps)}.")
        if dev_deps:
            parts.append(f"DevDependencies: {', '.join(dev_deps)}.")
        return " ".join(parts)

    if name == "tsconfig.json":
        opts = data.get("compilerOptions") or {}
        important = {k: opts[k] for k in ("target", "module", "jsx", "strict", "baseUrl", "paths") if k in opts}
        return f"TypeScript config {rel_path}: compilerOptions={json.dumps(important)}, include={data.get('include', [])}."

    top_keys = list(data.keys())[:12]
    return f"json {rel_path} ({line_count} lines). Keys: {', '.join(str(k) for k in top_keys)}."


def _summarize_python(rel_path: str, text: str, line_count: int) -> str:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return f"Python {rel_path} ({line_count} lines, syntax error on parse)"

    doc = ast.get_docstring(tree)
    first_doc_line = doc.splitlines()[0].strip() if doc else ""

    classes: list[str] = []
    functions: list[str] = []
    imports: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))][:6]
            classes.append(f"{node.name}({', '.join(methods)})" if methods else node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)
        elif isinstance(node, ast.Import):
            imports.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".")[0])

    parts = [f"Python {rel_path} ({line_count} lines)."]
    if first_doc_line:
        parts.append(f"Doc: {first_doc_line}.")
    if classes:
        parts.append(f"Classes: {', '.join(classes[:8])}.")
    if functions:
        parts.append(f"Functions: {', '.join(functions[:10])}.")
    if imports:
        uniq_imports = list(dict.fromkeys(imports))[:8]
        parts.append(f"Imports: {', '.join(uniq_imports)}.")
    return " ".join(parts)
