"""Web language parsers (HTML, CSS/SCSS/Sass, JavaScript/TypeScript) producing normalized symbols."""

from __future__ import annotations

import posixpath
import re

from context_memory.indexing.parsers.base import (
    LanguageParser,
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    ParserCapabilities,
    stable_symbol_id,
)
from context_memory.indexing.web_analyzer import (
    analyze_html_document,
    parse_css_symbols,
    parse_js_symbols_and_refs,
)

_HTML_KIND_MAP = {
    "html_document": "Module",
    "html_element": "HTML Element",
    "css_selector": "CSS Selector",
    "css_rule": "Configuration Entity",
    "js_class": "Class",
    "js_method": "Method",
    "js_function": "Function",
    "js_variable": "Variable",
}

_HTML_REL_MAP = {
    "contains_document": "CONTAINS",
    "contains_element": "CONTAINS",
    "contains_style": "CONTAINS",
    "contains_script": "CONTAINS",
    "has_inline_style": "STYLES",
    "matches_element": "STYLES",
    "references_dom": "REFERENCES",
    "invokes_handler": "HANDLES_EVENT",
    "calls": "CALLS",
    "references_stylesheet": "IMPORTS",
    "references_script": "IMPORTS",
}


class HtmlDocumentParser(LanguageParser):
    """Parser for HTML documents with embedded CSS, inline styles, embedded JS, and event handlers."""

    parser_name = "html_dom_parser"
    parser_version = "1.0.0"
    languages = ("html",)
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        scope_hierarchy=True,
        import_export=True,
        function_method=True,
        call_extraction=True,
        source_locations=True,
    )

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        file_sym_id = f"file:{file_id}"
        file_sym = NormalizedSymbol(
            id=file_sym_id,
            project_id=project_id,
            parent_id=f"dir:{posixpath.dirname(rel_path) or '.'}",
            file_path=rel_path,
            symbol_name=posixpath.basename(rel_path),
            symbol_type="File",
            language="html",
            line_start=1,
            line_end=text.count("\n") + 1,
            signature=rel_path,
            source_hash=file_hash,
        )
        res = analyze_html_document(rel_path, text)
        symbols: list[NormalizedSymbol] = [file_sym]
        rels: list[NormalizedRelationship] = []
        key_to_id: dict[str, str] = {}

        for s in res["symbols"]:
            stype = _HTML_KIND_MAP.get(s["symbol_kind"], "Configuration Entity")
            sid = stable_symbol_id(project_id, rel_path, stype, file_sym_id, s["symbol_name"], s.get("line_start"))
            key_to_id[s["_key"]] = sid
            symbols.append(
                NormalizedSymbol(
                    id=sid,
                    project_id=project_id,
                    parent_id=file_sym_id,
                    file_path=rel_path,
                    symbol_name=s["symbol_name"],
                    symbol_type=stype,
                    language="html",
                    line_start=s.get("line_start"),
                    line_end=s.get("line_end"),
                    signature=s.get("signature") or s["symbol_name"],
                    source_hash=file_hash,
                )
            )
        if "html_doc" in key_to_id:
            rels.append(NormalizedRelationship(file_sym_id, key_to_id["html_doc"], "CONTAINS", "verified", "html_document"))

        for e in res["edges"]:
            src = key_to_id.get(e["source"])
            tgt = key_to_id.get(e["target"])
            if src and tgt:
                rels.append(
                    NormalizedRelationship(
                        src,
                        tgt,
                        _HTML_REL_MAP.get(e["relation_type"], "REFERENCES"),
                        "verified",
                        e["relation_type"],
                    )
                )

        imports = [{"target": ref["path"], "symbol": ref["kind"]} for ref in res["external_refs"]]
        return ParseResult(symbols=symbols, relationships=rels, imports=imports, extraction_status="ok")


class CssStyleParser(LanguageParser):
    """Parser for CSS, SCSS, and Sass stylesheets."""

    parser_name = "css_block_parser"
    parser_version = "1.0.0"
    languages = ("css", "scss", "sass")
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        scope_hierarchy=True,
        source_locations=True,
    )

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        file_sym_id = f"file:{file_id}"
        file_sym = NormalizedSymbol(
            id=file_sym_id,
            project_id=project_id,
            parent_id=f"dir:{posixpath.dirname(rel_path) or '.'}",
            file_path=rel_path,
            symbol_name=posixpath.basename(rel_path),
            symbol_type="File",
            language=language,
            line_start=1,
            line_end=text.count("\n") + 1,
            signature=rel_path,
            source_hash=file_hash,
        )
        symbols: list[NormalizedSymbol] = [file_sym]
        rels: list[NormalizedRelationship] = []
        for s in parse_css_symbols(text):
            stype = "CSS Selector" if s["symbol_kind"] == "css_selector" else "Configuration Entity"
            sid = stable_symbol_id(project_id, rel_path, stype, file_sym_id, s["symbol_name"], s.get("line_start"))
            symbols.append(
                NormalizedSymbol(
                    id=sid,
                    project_id=project_id,
                    parent_id=file_sym_id,
                    file_path=rel_path,
                    symbol_name=s["symbol_name"],
                    symbol_type=stype,
                    language=language,
                    line_start=s.get("line_start"),
                    line_end=s.get("line_end"),
                    signature=s.get("signature") or s["symbol_name"],
                    source_hash=file_hash,
                )
            )
            rels.append(NormalizedRelationship(file_sym_id, sid, "CONTAINS", "verified", s["symbol_kind"]))
        return ParseResult(symbols=symbols, relationships=rels, extraction_status="ok")


_TS_IMPORT_RE = re.compile(r"""import\s+(?:type\s+)?(?:[\s\S]*?from\s+)?['"]([^'"]+)['"]""")
_TS_INTERFACE_RE = re.compile(r"""(?:export\s+)?interface\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+extends\s+([A-Za-z0-9_,\s]+))?""")
_TS_TYPE_RE = re.compile(r"""(?:export\s+)?type\s+([A-Za-z_][A-Za-z0-9_]*)\s*=""")
_TS_ENUM_RE = re.compile(r"""(?:export\s+)?enum\s+([A-Za-z_][A-Za-z0-9_]*)""")


class JsTsParser(LanguageParser):
    """Structured parser for JavaScript, TypeScript, JSX, TSX, Vue, and Svelte."""

    parser_name = "js_ts_structural"
    parser_version = "1.0.0"
    languages = ("javascript", "typescript", "vue", "svelte")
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
    )

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        file_sym_id = f"file:{file_id}"
        file_sym = NormalizedSymbol(
            id=file_sym_id,
            project_id=project_id,
            parent_id=f"dir:{posixpath.dirname(rel_path) or '.'}",
            file_path=rel_path,
            symbol_name=posixpath.basename(rel_path),
            symbol_type="File",
            language=language,
            line_start=1,
            line_end=text.count("\n") + 1,
            signature=rel_path,
            source_hash=file_hash,
        )
        symbols: list[NormalizedSymbol] = [file_sym]
        rels: list[NormalizedRelationship] = []
        js_syms, js_refs = parse_js_symbols_and_refs(text, base_line=1, parent_label="")
        id_by_name: dict[str, str] = {}
        class_ids: dict[str, str] = {}

        for s in js_syms:
            kind = s["symbol_kind"]
            stype = (
                "Class" if kind == "js_class" else
                "Method" if kind == "js_method" else
                "Function" if kind == "js_function" else
                "Variable"
            )
            parent_id = class_ids.get(s.get("parent_symbol", ""), file_sym_id)
            sid = stable_symbol_id(project_id, rel_path, stype, parent_id, s["symbol_name"], s.get("line_start"))
            if stype == "Class":
                class_ids[s["symbol_name"]] = sid
            id_by_name[s["symbol_name"]] = sid
            symbols.append(
                NormalizedSymbol(
                    id=sid,
                    project_id=project_id,
                    parent_id=parent_id,
                    file_path=rel_path,
                    symbol_name=s["symbol_name"],
                    symbol_type=stype,
                    language=language,
                    line_start=s.get("line_start"),
                    line_end=s.get("line_end"),
                    signature=s.get("signature") or s["symbol_name"],
                    source_hash=file_hash,
                )
            )
            rels.append(NormalizedRelationship(parent_id, sid, "CONTAINS", "verified", kind))

        if language in {"typescript", "vue", "svelte"}:
            for pattern, stype in ((_TS_INTERFACE_RE, "Interface"), (_TS_TYPE_RE, "Type"), (_TS_ENUM_RE, "Enum")):
                for m in pattern.finditer(text):
                    name = m.group(1)
                    ln = text.count("\n", 0, m.start()) + 1
                    sid = stable_symbol_id(project_id, rel_path, stype, file_sym_id, name, ln)
                    symbols.append(
                        NormalizedSymbol(
                            id=sid,
                            project_id=project_id,
                            parent_id=file_sym_id,
                            file_path=rel_path,
                            symbol_name=name,
                            symbol_type=stype,
                            language=language,
                            line_start=ln,
                            line_end=ln,
                            signature=f"{stype.lower()} {name}",
                            source_hash=file_hash,
                        )
                    )
                    rels.append(NormalizedRelationship(file_sym_id, sid, "CONTAINS", "verified", f"ts_{stype.lower()}"))

        for ref in js_refs:
            if ref["type"] == "calls":
                src = id_by_name.get(ref["caller"])
                tgt = id_by_name.get(ref["target"])
                if src and tgt:
                    rels.append(NormalizedRelationship(src, tgt, "CALLS", "verified", "js_call"))

        imports = [{"target": m, "symbol": ""} for m in _TS_IMPORT_RE.findall(text)]
        return ParseResult(symbols=symbols, relationships=rels, imports=imports, extraction_status="ok")
