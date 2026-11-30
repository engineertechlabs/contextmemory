"""HTML, CSS, and Embedded/External JavaScript structural symbol & relationship extractor."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

_LANDMARK_TAGS = {
    "html",
    "head",
    "body",
    "header",
    "nav",
    "main",
    "section",
    "article",
    "aside",
    "footer",
    "form",
    "table",
    "script",
    "style",
    "link",
}

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def _strip_css_comments(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text)


def _strip_js_comments_and_strings(text: str) -> str:
    """Replace comments with spaces/newlines to preserve line offsets for structural scanning."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            out.append("  ")
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_css_symbols(css_text: str, base_line: int = 1, parent_label: str = "") -> list[dict[str, Any]]:
    """Parse CSS rules, selectors, at-rules (@media, @keyframes), and custom properties."""
    cleaned = _strip_css_comments(css_text)
    symbols: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    n = len(cleaned)
    i = 0

    def _line_at(pos: int) -> int:
        return base_line + cleaned.count("\n", 0, pos)

    def _scan_block(start_idx: int, end_idx: int, container: str) -> None:
        idx = start_idx
        buf_start = idx
        while idx < end_idx:
            ch = cleaned[idx]
            if ch == "{":
                header = cleaned[buf_start:idx].strip()
                # Find matching closing brace
                depth = 1
                j = idx + 1
                while j < end_idx and depth > 0:
                    if cleaned[j] == "{":
                        depth += 1
                    elif cleaned[j] == "}":
                        depth -= 1
                    j += 1
                body_start = idx + 1
                body_end = j - 1 if depth == 0 else end_idx
                ln = _line_at(buf_start)

                if header.startswith("@"):
                    kind = "css_rule"
                    key = (kind, header[:80], ln)
                    if key not in seen:
                        seen.add(key)
                        symbols.append(
                            {
                                "symbol_name": header[:80],
                                "symbol_kind": kind,
                                "parent_symbol": container,
                                "line_start": ln,
                                "line_end": _line_at(body_end),
                                "signature": header[:120],
                            }
                        )
                    if header.lower().startswith(("@media", "@supports", "@layer")):
                        _scan_block(body_start, body_end, header[:60])
                elif header:
                    # Extract individual comma-separated selectors
                    for raw_sel in header.split(","):
                        sel = " ".join(raw_sel.split())
                        if not sel:
                            continue
                        key = ("css_selector", sel[:80], ln)
                        if key not in seen:
                            seen.add(key)
                            symbols.append(
                                {
                                    "symbol_name": sel[:80],
                                    "symbol_kind": "css_selector",
                                    "parent_symbol": container,
                                    "line_start": ln,
                                    "line_end": _line_at(body_end),
                                    "signature": sel[:120],
                                }
                            )
                    # Extract CSS custom properties (--var) in declarations
                    body_text = cleaned[body_start:body_end]
                    for pm in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:", body_text):
                        prop = pm.group(1)
                        pln = _line_at(body_start + pm.start())
                        pkey = ("css_rule", prop, pln)
                        if pkey not in seen:
                            seen.add(pkey)
                            symbols.append(
                                {
                                    "symbol_name": prop,
                                    "symbol_kind": "css_rule",
                                    "parent_symbol": header[:60],
                                    "line_start": pln,
                                    "line_end": pln,
                                    "signature": f"{prop} (custom property)",
                                }
                            )
                idx = j
                buf_start = idx
            elif ch == ";":
                stmt = cleaned[buf_start:idx].strip()
                if stmt.startswith("@"):
                    ln = _line_at(buf_start)
                    key = ("css_rule", stmt[:80], ln)
                    if key not in seen:
                        seen.add(key)
                        symbols.append(
                            {
                                "symbol_name": stmt[:80],
                                "symbol_kind": "css_rule",
                                "parent_symbol": container,
                                "line_start": ln,
                                "line_end": ln,
                                "signature": stmt[:120],
                            }
                        )
                idx += 1
                buf_start = idx
            else:
                idx += 1

    _scan_block(i, n, parent_label)
    return symbols


_JS_FUNC_DECL_RE = re.compile(r"""(?:^|[;\s{}])(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(([^)]*)\)""")
_JS_ARROW_VAR_RE = re.compile(
    r"""(?:^|[;\s{}])(?:export\s+)?(const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"""
)
_JS_VAR_RE = re.compile(r"""(?:^|[;\s{}])(?:export\s+)?(const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=""")
_JS_CLASS_RE = re.compile(r"""(?:^|[;\s{}])(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)""")
_JS_METHOD_RE = re.compile(r"""^\s*(?:async\s+)?([A-Za-z_$][A-Za-z0-9_$]*)\s*\(([^)]*)\)\s*\{""", re.MULTILINE)
_JS_DOM_ID_RE = re.compile(r"""getElementById\(\s*['"]([A-Za-z0-9_-]+)['"]\s*\)""")
_JS_QUERY_SEL_RE = re.compile(r"""querySelector(?:All)?\(\s*['"]([^'"]+)['"]\s*\)""")
_JS_EVENT_LISTENER_RE = re.compile(r"""addEventListener\(\s*['"]([A-Za-z0-9_-]+)['"]\s*,\s*([A-Za-z_$][A-Za-z0-9_$]*)""")
_JS_CALL_RE = re.compile(r"""\b([A-Za-z_$][A-Za-z0-9_$]*)\s*\(""")
_JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "typeof", "new", "super", "import", "await"}


def parse_js_symbols_and_refs(
    js_text: str, base_line: int = 1, parent_label: str = ""
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract JS classes, methods, functions, arrow functions, variables, calls, and DOM/listener refs."""
    cleaned = _strip_js_comments_and_strings(js_text)
    symbols: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    seen_sym: set[tuple[str, str, int]] = set()

    def _line_at(pos: int) -> int:
        return base_line + cleaned.count("\n", 0, pos)

    def _find_block_end(open_brace_idx: int) -> int:
        depth = 1
        j = open_brace_idx + 1
        n = len(cleaned)
        while j < n and depth > 0:
            if cleaned[j] == "{":
                depth += 1
            elif cleaned[j] == "}":
                depth -= 1
            j += 1
        return j

    # 1. Classes and their methods
    class_ranges: list[tuple[int, int, str]] = []
    for m in _JS_CLASS_RE.finditer(cleaned):
        cname = m.group(1)
        brace_idx = cleaned.find("{", m.end())
        if brace_idx == -1:
            continue
        end_idx = _find_block_end(brace_idx)
        ln = _line_at(m.start(1))
        end_ln = _line_at(end_idx)
        class_ranges.append((brace_idx, end_idx, cname))
        if ("js_class", cname, ln) not in seen_sym:
            seen_sym.add(("js_class", cname, ln))
            symbols.append(
                {
                    "symbol_name": cname,
                    "symbol_kind": "js_class",
                    "parent_symbol": parent_label,
                    "line_start": ln,
                    "line_end": end_ln,
                    "signature": f"class {cname}",
                }
            )
        body = cleaned[brace_idx + 1 : max(brace_idx + 1, end_idx - 1)]
        for mm in _JS_METHOD_RE.finditer(body):
            mname = mm.group(1)
            if mname in _JS_KEYWORDS:
                continue
            mln = _line_at(brace_idx + 1 + mm.start(1))
            if ("js_method", mname, mln) not in seen_sym:
                seen_sym.add(("js_method", mname, mln))
                symbols.append(
                    {
                        "symbol_name": mname,
                        "symbol_kind": "js_method",
                        "parent_symbol": cname,
                        "line_start": mln,
                        "line_end": mln,
                        "signature": f"{cname}.{mname}({mm.group(2).strip()[:50]})",
                    }
                )

    def _in_class(pos: int) -> bool:
        return any(s <= pos <= e for s, e, _ in class_ranges)

    # 2. Function declarations
    fn_spans: list[tuple[int, int, str, str]] = []
    for m in _JS_FUNC_DECL_RE.finditer(cleaned):
        fname = m.group(1)
        if _in_class(m.start(1)):
            continue
        ln = _line_at(m.start(1))
        brace_idx = cleaned.find("{", m.end())
        end_idx = _find_block_end(brace_idx) if brace_idx != -1 else m.end()
        end_ln = _line_at(end_idx)
        fn_spans.append((m.start(1), end_idx, fname, ""))
        if ("js_function", fname, ln) not in seen_sym:
            seen_sym.add(("js_function", fname, ln))
            symbols.append(
                {
                    "symbol_name": fname,
                    "symbol_kind": "js_function",
                    "parent_symbol": parent_label,
                    "line_start": ln,
                    "line_end": end_ln,
                    "signature": f"function {fname}({m.group(2).strip()[:50]})",
                }
            )

    # 3. Arrow functions assigned to variables
    arrow_names: set[str] = set()
    for m in _JS_ARROW_VAR_RE.finditer(cleaned):
        vname = m.group(2)
        if _in_class(m.start(2)):
            continue
        arrow_names.add(vname)
        ln = _line_at(m.start(2))
        brace_idx = cleaned.find("{", m.end())
        end_idx = _find_block_end(brace_idx) if brace_idx != -1 and brace_idx - m.end() < 8 else cleaned.find("\n", m.end())
        if end_idx == -1:
            end_idx = len(cleaned)
        fn_spans.append((m.start(2), end_idx, vname, ""))
        if ("js_function", vname, ln) not in seen_sym:
            seen_sym.add(("js_function", vname, ln))
            symbols.append(
                {
                    "symbol_name": vname,
                    "symbol_kind": "js_function",
                    "parent_symbol": parent_label,
                    "line_start": ln,
                    "line_end": _line_at(end_idx),
                    "signature": f"{m.group(1)} {vname} = (...) => ...",
                }
            )

    # 4. Top-level variables (non-arrow)
    for m in _JS_VAR_RE.finditer(cleaned):
        vname = m.group(2)
        if vname in arrow_names or _in_class(m.start(2)):
            continue
        # Skip loop-local variables with high indentation inside functions
        if any(s < m.start(2) < e for s, e, _, _ in fn_spans):
            continue
        ln = _line_at(m.start(2))
        if ("js_variable", vname, ln) not in seen_sym:
            seen_sym.add(("js_variable", vname, ln))
            symbols.append(
                {
                    "symbol_name": vname,
                    "symbol_kind": "js_variable",
                    "parent_symbol": parent_label,
                    "line_start": ln,
                    "line_end": ln,
                    "signature": f"{m.group(1)} {vname}",
                }
            )

    defined_fn_names = {s["symbol_name"] for s in symbols if s["symbol_kind"] in {"js_function", "js_method", "js_class"}}

    # 5. Extract calls, DOM references, and addEventListener within each function body
    def _scan_refs(text_slice: str, caller_name: str) -> None:
        for cm in _JS_CALL_RE.finditer(text_slice):
            callee = cm.group(1)
            if callee in defined_fn_names and callee != caller_name and callee not in _JS_KEYWORDS:
                refs.append({"type": "calls", "caller": caller_name, "target": callee})
        for dm in _JS_DOM_ID_RE.finditer(text_slice):
            refs.append({"type": "references_dom", "caller": caller_name, "selector": f"#{dm.group(1)}"})
        for qm in _JS_QUERY_SEL_RE.finditer(text_slice):
            refs.append({"type": "references_dom", "caller": caller_name, "selector": qm.group(1).strip()})
        for em in _JS_EVENT_LISTENER_RE.finditer(text_slice):
            refs.append({"type": "invokes_handler", "caller": caller_name, "event": em.group(1), "handler": em.group(2)})

    for s, e, fname, _ in fn_spans:
        _scan_refs(cleaned[s:e], fname)
    # Also scan top-level script for addEventListener / DOM refs
    _scan_refs(cleaned, parent_label or "__script__")

    return symbols, refs


class _DomHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.elements: list[dict[str, Any]] = []
        self.styles: list[dict[str, Any]] = []
        self.scripts: list[dict[str, Any]] = []
        self.external_refs: list[dict[str, str]] = []
        self._stack: list[dict[str, Any]] = []
        self._in_style: dict[str, Any] | None = None
        self._in_script: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ln, _ = self.getpos()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        el_id = attr_map.get("id", "").strip()
        classes = [c for c in attr_map.get("class", "").split() if c]
        inline_style = attr_map.get("style", "").strip()
        inline_events = {k: v for k, v in attr_map.items() if k.startswith("on") and v.strip()}

        if t == "link" and "stylesheet" in attr_map.get("rel", "").lower() and attr_map.get("href"):
            self.external_refs.append({"kind": "stylesheet", "path": attr_map["href"].strip(), "line": str(ln)})
        elif t == "script" and attr_map.get("src"):
            self.external_refs.append({"kind": "script", "path": attr_map["src"].strip(), "line": str(ln)})

        is_meaningful = (
            t in _LANDMARK_TAGS
            or bool(el_id)
            or bool(classes)
            or bool(inline_style)
            or bool(inline_events)
        )
        parent_name = ""
        for anc in reversed(self._stack):
            if anc["is_meaningful"]:
                parent_name = anc["label"]
                break

        label = f"<{t}>"
        if el_id:
            label = f"<{t}#{el_id}>"
        elif classes:
            label = f"<{t}.{classes[0]}>"

        rec = {
            "tag": t,
            "id_attr": el_id,
            "classes": classes,
            "inline_style": inline_style,
            "inline_events": inline_events,
            "line_start": ln,
            "label": label,
            "parent_label": parent_name,
            "is_meaningful": is_meaningful,
        }
        if is_meaningful and t not in {"script", "style"}:
            self.elements.append(rec)

        if t not in _VOID_TAGS:
            self._stack.append(rec)
        if t == "style":
            self._in_style = {"line_start": ln + 1, "chunks": []}
        elif t == "script" and not attr_map.get("src"):
            self._in_script = {"line_start": ln + 1, "chunks": []}

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "style" and self._in_style is not None:
            self.styles.append({"line_start": self._in_style["line_start"], "text": "".join(self._in_style["chunks"])})
            self._in_style = None
        elif t == "script" and self._in_script is not None:
            self.scripts.append({"line_start": self._in_script["line_start"], "text": "".join(self._in_script["chunks"])})
            self._in_script = None
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx]["tag"] == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._in_style is not None:
            self._in_style["chunks"].append(data)
        elif self._in_script is not None:
            self._in_script["chunks"].append(data)


def analyze_html_document(rel_path: str, text: str) -> dict[str, Any]:
    """Parse an HTML document into structural elements, internal/inline CSS, embedded JS, and verified edges."""
    parser = _DomHtmlParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        pass

    symbols: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def _add_edge(src: str, tgt: str, rtype: str) -> None:
        if src == tgt:
            return
        k = (src, tgt, rtype)
        if k not in seen_edges:
            seen_edges.add(k)
            edges.append({"source": src, "target": tgt, "relation_type": rtype})

    doc_label = rel_path.rsplit("/", 1)[-1]
    symbols.append(
        {
            "symbol_name": doc_label,
            "symbol_kind": "html_document",
            "parent_symbol": "",
            "line_start": 1,
            "line_end": text.count("\n") + 1,
            "signature": f"document {rel_path}",
            "_key": "html_doc",
        }
    )

    # Index elements for CSS & DOM matching
    el_by_id: dict[str, str] = {}
    el_by_class: dict[str, list[str]] = {}
    el_by_tag: dict[str, list[str]] = {}
    el_key_by_label: dict[str, str] = {}

    for idx, el in enumerate(parser.elements):
        ekey = f"el:{idx}:{el['line_start']}"
        el_key_by_label[el["label"]] = ekey
        symbols.append(
            {
                "symbol_name": el["label"],
                "symbol_kind": "html_element",
                "parent_symbol": el["parent_label"] or doc_label,
                "line_start": el["line_start"],
                "line_end": el["line_start"],
                "signature": el["label"],
                "_key": ekey,
            }
        )
        parent_key = el_key_by_label.get(el["parent_label"], "html_doc")
        _add_edge(parent_key, ekey, "contains_element")

        if el["id_attr"]:
            el_by_id[el["id_attr"]] = ekey
        for cls in el["classes"]:
            el_by_class.setdefault(cls, []).append(ekey)
        el_by_tag.setdefault(el["tag"], []).append(ekey)

        if el["inline_style"]:
            skey = f"inline_css:{idx}:{el['line_start']}"
            symbols.append(
                {
                    "symbol_name": f"style@{el['label']}",
                    "symbol_kind": "css_rule",
                    "parent_symbol": el["label"],
                    "line_start": el["line_start"],
                    "line_end": el["line_start"],
                    "signature": f"style=\"{el['inline_style'][:60]}\"",
                    "_key": skey,
                }
            )
            _add_edge(ekey, skey, "has_inline_style")

    # Internal <style> blocks
    for s_idx, sb in enumerate(parser.styles):
        css_syms = parse_css_symbols(sb["text"], base_line=sb["line_start"], parent_label="<style>")
        for c_idx, cs in enumerate(css_syms):
            ckey = f"css:{s_idx}:{c_idx}:{cs['line_start']}"
            cs["_key"] = ckey
            symbols.append(cs)
            _add_edge("html_doc", ckey, "contains_style")
            if cs["symbol_kind"] == "css_selector":
                sel = cs["symbol_name"]
                # Match #id, .class, or simple tag
                if sel.startswith("#") and " " not in sel and ":" not in sel:
                    tgt = el_by_id.get(sel[1:])
                    if tgt:
                        _add_edge(ckey, tgt, "matches_element")
                elif sel.startswith(".") and " " not in sel and ":" not in sel:
                    for tgt in el_by_class.get(sel[1:], [])[:10]:
                        _add_edge(ckey, tgt, "matches_element")
                elif re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]*", sel):
                    for tgt in el_by_tag.get(sel.lower(), [])[:10]:
                        _add_edge(ckey, tgt, "matches_element")

    # Embedded <script> blocks
    js_fn_key_by_name: dict[str, str] = {}
    all_js_refs: list[dict[str, Any]] = []
    for j_idx, jb in enumerate(parser.scripts):
        js_syms, js_refs = parse_js_symbols_and_refs(jb["text"], base_line=jb["line_start"], parent_label="<script>")
        for k_idx, js in enumerate(js_syms):
            jkey = f"js:{j_idx}:{k_idx}:{js['line_start']}"
            js["_key"] = jkey
            symbols.append(js)
            _add_edge("html_doc", jkey, "contains_script")
            if js["symbol_kind"] in {"js_function", "js_method", "js_class"}:
                js_fn_key_by_name[js["symbol_name"]] = jkey
        all_js_refs.extend(js_refs)

    # Link JS calls, DOM refs, and addEventListener
    for ref in all_js_refs:
        src_key = js_fn_key_by_name.get(ref.get("caller", ""), "html_doc")
        if ref["type"] == "calls":
            tgt_key = js_fn_key_by_name.get(ref["target"])
            if tgt_key:
                _add_edge(src_key, tgt_key, "calls")
        elif ref["type"] == "references_dom":
            sel = ref.get("selector", "")
            if sel.startswith("#") and sel[1:] in el_by_id:
                _add_edge(src_key, el_by_id[sel[1:]], "references_dom")
            elif sel.startswith(".") and sel[1:] in el_by_class:
                for tgt in el_by_class[sel[1:]][:10]:
                    _add_edge(src_key, tgt, "references_dom")
        elif ref["type"] == "invokes_handler":
            tgt_key = js_fn_key_by_name.get(ref.get("handler", ""))
            if tgt_key:
                _add_edge(src_key, tgt_key, "invokes_handler")

    # Link inline HTML event handlers (onclick="handleClick()") -> JS function
    for idx, el in enumerate(parser.elements):
        ekey = f"el:{idx}:{el['line_start']}"
        for ev_name, ev_code in el["inline_events"].items():
            for cm in _JS_CALL_RE.finditer(ev_code):
                fn_name = cm.group(1)
                tgt_key = js_fn_key_by_name.get(fn_name)
                if tgt_key:
                    _add_edge(ekey, tgt_key, "invokes_handler")

    return {
        "symbols": symbols,
        "edges": edges,
        "external_refs": parser.external_refs,
    }
