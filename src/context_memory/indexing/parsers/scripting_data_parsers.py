"""Parsers for Ruby, Shell, SQL, Build files (CMake, Make), and Config/Doc formats (JSON, YAML, TOML, XML, Markdown)."""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
import xml.etree.ElementTree as ET

from context_memory.indexing.parsers.base import (
    LanguageParser,
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    ParserCapabilities,
    stable_symbol_id,
)


def _file_symbol(project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> NormalizedSymbol:
    return NormalizedSymbol(
        id=f"file:{file_id}",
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


class RubyParser(LanguageParser):
    parser_name = "ruby_structural"
    parser_version = "1.0.0"
    languages = ("ruby",)
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        scope_hierarchy=True,
        import_export=True,
        function_method=True,
        type_inheritance=True,
        source_locations=True,
    )

    _MOD_RE = re.compile(r"""^\s*(module|class)\s+([A-Za-z_][A-Za-z0-9_:]*)(?:\s*<\s*([A-Za-z0-9_:]+))?""", re.MULTILINE)
    _DEF_RE = re.compile(r"""^\s*def\s+(?:self\.)?([A-Za-z_][A-Za-z0-9_!?=]*)""", re.MULTILINE)
    _REQ_RE = re.compile(r"""^\s*require(?:_relative)?\s+['"]([^'"]+)['"]""", re.MULTILINE)

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        fsym = _file_symbol(project_id, file_id, rel_path, "ruby", text, file_hash)
        symbols = [fsym]
        rels: list[NormalizedRelationship] = []
        imports = [{"target": m.group(1), "symbol": ""} for m in self._REQ_RE.finditer(text)]
        last_container = fsym.id
        for m in self._MOD_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            stype = "Module" if m.group(1) == "module" else "Class"
            sid = stable_symbol_id(project_id, rel_path, stype, fsym.id, m.group(2), ln)
            symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, m.group(2), stype, "ruby", line_start=ln, line_end=ln, signature=m.group(0).strip(), source_hash=file_hash))
            rels.append(NormalizedRelationship(fsym.id, sid, "CONTAINS", "verified", m.group(1)))
            if m.group(3):
                rels.append(NormalizedRelationship(sid, f"unresolved:{m.group(3)}", "EXTENDS", "inferred", "ruby_inherit"))
            last_container = sid
        for m in self._DEF_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            stype = "Method" if last_container != fsym.id else "Function"
            sid = stable_symbol_id(project_id, rel_path, stype, last_container, m.group(1), ln)
            symbols.append(NormalizedSymbol(sid, project_id, last_container, rel_path, m.group(1), stype, "ruby", line_start=ln, line_end=ln, signature=m.group(0).strip(), source_hash=file_hash))
            rels.append(NormalizedRelationship(last_container, sid, "CONTAINS", "verified", "def"))
        return ParseResult(symbols=symbols, relationships=rels, imports=imports)


class ShellParser(LanguageParser):
    parser_name = "shell_structural"
    parser_version = "1.0.0"
    languages = ("bash", "zsh")
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        import_export=True,
        function_method=True,
        source_locations=True,
    )

    _FN_RE = re.compile(r"""^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*\{""", re.MULTILINE)
    _SRC_RE = re.compile(r"""^\s*(?:source|\.)\s+([^\s;#]+)""", re.MULTILINE)

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        fsym = _file_symbol(project_id, file_id, rel_path, language, text, file_hash)
        symbols = [fsym]
        rels: list[NormalizedRelationship] = []
        imports = [{"target": m.group(1), "symbol": ""} for m in self._SRC_RE.finditer(text)]
        for m in self._FN_RE.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            sid = stable_symbol_id(project_id, rel_path, "Function", fsym.id, m.group(1), ln)
            symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, m.group(1), "Function", language, line_start=ln, line_end=ln, signature=f"function {m.group(1)}()", source_hash=file_hash))
            rels.append(NormalizedRelationship(fsym.id, sid, "CONTAINS", "verified", "shell_fn"))
        return ParseResult(symbols=symbols, relationships=rels, imports=imports)


class SqlParser(LanguageParser):
    parser_name = "sql_schema_parser"
    parser_version = "1.0.0"
    languages = ("sql",)
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        source_locations=True,
    )

    _DDL_RE = re.compile(
        r"""CREATE\s+(?:OR\s+REPLACE\s+)?(?:VIRTUAL\s+)?(TABLE|VIEW|PROCEDURE|FUNCTION)\s+(?:IF\s+NOT\s+EXISTS\s+)?([`"\[]?[A-Za-z_][A-Za-z0-9_.]*[`"\]]?)""",
        re.IGNORECASE,
    )
    _FK_RE = re.compile(r"""REFERENCES\s+([`"\[]?[A-Za-z_][A-Za-z0-9_.]*[`"\]]?)""", re.IGNORECASE)

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        fsym = _file_symbol(project_id, file_id, rel_path, "sql", text, file_hash)
        symbols = [fsym]
        rels: list[NormalizedRelationship] = []
        tables_by_name: dict[str, str] = {}
        for m in self._DDL_RE.finditer(text):
            kind_kw = m.group(1).upper()
            name = m.group(2).strip('`"[]')
            ln = text.count("\n", 0, m.start()) + 1
            stype = (
                "Database Table" if kind_kw == "TABLE" else
                "Database View" if kind_kw == "VIEW" else
                "SQL Procedure"
            )
            sid = stable_symbol_id(project_id, rel_path, stype, fsym.id, name, ln)
            tables_by_name[name] = sid
            symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, name, stype, "sql", line_start=ln, line_end=ln, signature=f"CREATE {kind_kw} {name}", source_hash=file_hash))
            rels.append(NormalizedRelationship(fsym.id, sid, "DEFINES", "verified", f"CREATE {kind_kw}"))
        for m in self._FK_RE.finditer(text):
            ref = m.group(1).strip('`"[]')
            if ref in tables_by_name:
                rels.append(NormalizedRelationship(fsym.id, tables_by_name[ref], "REFERENCES", "verified", "foreign_key"))
        return ParseResult(symbols=symbols, relationships=rels)


class ConfigBuildDocParser(LanguageParser):
    parser_name = "config_build_doc"
    parser_version = "1.0.0"
    languages = ("json", "yaml", "toml", "xml", "markdown", "cmake", "make")
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        source_locations=True,
    )

    def parse(self, *, project_id: str, file_id: str, rel_path: str, language: str, text: str, file_hash: str) -> ParseResult:
        fname = posixpath.basename(rel_path).lower()
        eff_lang = "cmake" if fname == "cmakelists.txt" else ("make" if fname == "makefile" else language)
        fsym = _file_symbol(project_id, file_id, rel_path, eff_lang, text, file_hash)
        symbols = [fsym]
        rels: list[NormalizedRelationship] = []

        if eff_lang == "cmake":
            for m in re.finditer(r"""(?:add_executable|add_library|project)\(\s*([A-Za-z0-9_.-]+)""", text):
                ln = text.count("\n", 0, m.start()) + 1
                sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, m.group(1), ln)
                symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, m.group(1), "Configuration Entity", "cmake", line_start=ln, line_end=ln, signature=m.group(0), source_hash=file_hash))
                rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "cmake_target"))
        elif eff_lang == "make":
            for m in re.finditer(r"""^([A-Za-z0-9_.-]+)\s*:""", text, re.MULTILINE):
                ln = text.count("\n", 0, m.start()) + 1
                sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, m.group(1), ln)
                symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, m.group(1), "Configuration Entity", "make", line_start=ln, line_end=ln, signature=f"target:{m.group(1)}", source_hash=file_hash))
                rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "make_target"))
        elif eff_lang == "json":
            try:
                data = json.loads(text)
                if isinstance(data, dict):
                    for k in list(data.keys())[:25]:
                        sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, str(k), 1)
                        symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, str(k), "Configuration Entity", "json", line_start=1, line_end=1, signature=f"key:{k}", source_hash=file_hash))
                        rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "json_key"))
            except json.JSONDecodeError as exc:
                fsym.extraction_status = "parse_error"
                return ParseResult(symbols=[fsym], extraction_status="parse_error", limitations=[f"JSONDecodeError: {exc.msg}"])
        elif eff_lang == "toml":
            try:
                data = tomllib.loads(text)
                for k in list(data.keys())[:25]:
                    sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, str(k), 1)
                    symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, str(k), "Configuration Entity", "toml", line_start=1, line_end=1, signature=f"[{k}]", source_hash=file_hash))
                    rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "toml_section"))
            except tomllib.TOMLDecodeError as exc:
                fsym.extraction_status = "parse_error"
                return ParseResult(symbols=[fsym], extraction_status="parse_error", limitations=[f"TOMLDecodeError: {exc}"])
        elif eff_lang == "xml":
            try:
                root = ET.fromstring(text)
                tag = root.tag.split("}")[-1]
                sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, tag, 1)
                symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, tag, "Configuration Entity", "xml", line_start=1, line_end=1, signature=f"<{tag}>", source_hash=file_hash))
                rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "xml_root"))
            except ET.ParseError as exc:
                fsym.extraction_status = "parse_error"
                return ParseResult(symbols=[fsym], extraction_status="parse_error", limitations=[f"XML ParseError: {exc}"])
        elif eff_lang == "markdown":
            for m in re.finditer(r"""^(#{1,3})\s+(.+)$""", text, re.MULTILINE):
                ln = text.count("\n", 0, m.start()) + 1
                title = m.group(2).strip()[:80]
                sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, title, ln)
                symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, title, "Configuration Entity", "markdown", line_start=ln, line_end=ln, signature=m.group(0).strip()[:100], source_hash=file_hash))
                rels.append(NormalizedRelationship(fsym.id, sid, "CONTAINS", "verified", "heading"))
        elif eff_lang == "yaml":
            for m in re.finditer(r"""^([A-Za-z0-9_.-]+)\s*:""", text, re.MULTILINE):
                ln = text.count("\n", 0, m.start()) + 1
                sid = stable_symbol_id(project_id, rel_path, "Configuration Entity", fsym.id, m.group(1), ln)
                symbols.append(NormalizedSymbol(sid, project_id, fsym.id, rel_path, m.group(1), "Configuration Entity", "yaml", line_start=ln, line_end=ln, signature=f"{m.group(1)}:", source_hash=file_hash))
                rels.append(NormalizedRelationship(fsym.id, sid, "CONFIGURES", "verified", "yaml_key"))

        return ParseResult(symbols=symbols, relationships=rels)
