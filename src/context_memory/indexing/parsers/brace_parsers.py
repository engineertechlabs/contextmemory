"""Brace-structured multi-language parsers (C, C++, Java, Kotlin, C#, Go, Rust, PHP, Dart, Swift)."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from context_memory.indexing.parsers.base import (
    LanguageParser,
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    ParserCapabilities,
    stable_symbol_id,
)


def _strip_c_comments(text: str) -> str:
    """Strip // and /* */ comments while preserving newline offsets."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_sq = False
    in_dq = False
    while i < n:
        ch = text[i]
        if in_sq:
            out.append(" " if ch != "\n" else "\n")
            if ch == "\\" and i + 1 < n:
                out.append(" ")
                i += 2
                continue
            if ch == "'":
                in_sq = False
            i += 1
        elif in_dq:
            out.append(" " if ch != "\n" else "\n")
            if ch == "\\" and i + 1 < n:
                out.append(" ")
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
        elif ch == "'":
            in_sq = True
            out.append(ch)
            i += 1
        elif ch == '"':
            in_dq = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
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


def _brace_blocks(cleaned: str) -> list[tuple[int, int, str]]:
    """Return top-level and class-level (header_start, block_end, header_text) brace blocks."""
    blocks: list[tuple[int, int, str]] = []
    n = len(cleaned)
    stack: list[tuple[int, str]] = []
    stmt_start = 0
    i = 0
    while i < n:
        ch = cleaned[i]
        if ch == "{":
            header = " ".join(cleaned[stmt_start:i].split())
            stack.append((stmt_start, header))
            stmt_start = i + 1
        elif ch == "}":
            if stack:
                h_start, header = stack.pop()
                blocks.append((h_start, i, header))
            stmt_start = i + 1
        elif ch == ";":
            stmt_start = i + 1
        i += 1
    return blocks


class BraceLanguageParser(LanguageParser):
    """Structured brace/block-aware parser for C-family, JVM, Go, Rust, PHP, Dart, and Swift."""

    parser_name = "brace_structural"
    parser_version = "1.0.0"
    languages = ("c", "cpp", "java", "kotlin", "csharp", "go", "rust", "php", "dart", "swift")
    capabilities = ParserCapabilities(
        file_detection=True,
        syntax_parsing=True,
        symbol_extraction=True,
        scope_hierarchy=True,
        import_export=True,
        function_method=True,
        call_extraction=False,
        type_inheritance=True,
        source_locations=True,
    )

    _IMPORT_RE = {
        "c": re.compile(r"""^\s*#\s*include\s+[<"]([^>"]+)[>"]""", re.MULTILINE),
        "cpp": re.compile(r"""^\s*#\s*include\s+[<"]([^>"]+)[>"]""", re.MULTILINE),
        "java": re.compile(r"""^\s*import\s+(?:static\s+)?([A-Za-z0-9_.*]+)\s*;""", re.MULTILINE),
        "kotlin": re.compile(r"""^\s*import\s+([A-Za-z0-9_.*]+)""", re.MULTILINE),
        "csharp": re.compile(r"""^\s*using\s+([A-Za-z0-9_.]+)\s*;""", re.MULTILINE),
        "go": re.compile(r"""['"]([A-Za-z0-9_./-]+)['"]"""),
        "rust": re.compile(r"""^\s*use\s+([A-Za-z0-9_:{}, *]+)\s*;""", re.MULTILINE),
        "php": re.compile(r"""^\s*(?:use|require_once|require|include_once|include)\s+['"]?([A-Za-z0-9_\\./-]+)""", re.MULTILINE),
        "dart": re.compile(r"""^\s*import\s+['"]([^'"]+)['"]""", re.MULTILINE),
        "swift": re.compile(r"""^\s*import\s+([A-Za-z0-9_.]+)""", re.MULTILINE),
    }

    _TYPE_RE = re.compile(
        r"""\b(namespace|package|module|mod|class|interface|struct|enum|trait|protocol|mixin|impl)\s+([A-Za-z_][A-Za-z0-9_:]*)"""
    )
    _EXTENDS_RE = re.compile(r"""(?:\bextends\b|\bwith\b|\s:\s*(?:public|protected|private)?)\s*([A-Za-z_][A-Za-z0-9_:]*)""")
    _IMPLEMENTS_RE = re.compile(r"""\bimplements\s+([A-Za-z0-9_,\s]+)""")
    _FUNC_RE = re.compile(
        r"""(?:^|\s)(?:pub\s+|public\s+|private\s+|protected\s+|internal\s+|static\s+|virtual\s+|override\s+|async\s+|suspend\s+|final\s+)*(?:func|fn|fun|function|def|void|int|bool|string|String|Future<[^>]+>|Widget|Task<[^>]+>|[A-Za-z_][A-Za-z0-9_<>*&\s]*)\s+([A-Za-z_~][A-Za-z0-9_]*)\s*\(([^)]*)\)"""
    )
    _SKIP_NAMES = {"if", "for", "while", "switch", "catch", "sizeof", "return", "else", "match", "when"}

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
            language=language,
            line_start=1,
            line_end=text.count("\n") + 1,
            signature=rel_path,
            source_hash=file_hash,
        )
        symbols: list[NormalizedSymbol] = [file_sym]
        rels: list[NormalizedRelationship] = []
        imports: list[dict[str, str]] = []

        cleaned = _strip_c_comments(text)
        imp_re = self._IMPORT_RE.get(language)
        if imp_re:
            for m in imp_re.finditer(cleaned):
                imports.append({"target": m.group(1).strip(), "symbol": ""})

        # Sort blocks by start offset so parent containers appear before nested methods
        blocks = sorted(_brace_blocks(cleaned), key=lambda b: b[0])
        container_spans: list[tuple[int, int, str, str]] = []
        seen_syms: set[tuple[str, str, int]] = set()

        def _line_at(pos: int) -> int:
            return cleaned.count("\n", 0, max(0, pos)) + 1

        for h_start, b_end, header in blocks:
            if not header:
                continue
            ln = _line_at(h_start)
            end_ln = _line_at(b_end)
            tm = self._TYPE_RE.search(header)
            if tm:
                kw, name = tm.group(1), tm.group(2)
                stype = (
                    "Namespace" if kw in {"namespace", "package"} else
                    "Module" if kw in {"module", "mod"} else
                    "Interface" if kw in {"interface", "protocol"} else
                    "Struct" if kw == "struct" else
                    "Enum" if kw == "enum" else
                    "Trait" if kw in {"trait", "mixin"} else
                    "Class"
                )
                if (stype, name, ln) in seen_syms:
                    continue
                seen_syms.add((stype, name, ln))
                parent_id = file_sym_id
                for cs, ce, cid, _ in reversed(container_spans):
                    if cs < h_start and b_end < ce:
                        parent_id = cid
                        break
                sid = stable_symbol_id(project_id, rel_path, stype, parent_id, name, ln)
                symbols.append(
                    NormalizedSymbol(
                        id=sid,
                        project_id=project_id,
                        parent_id=parent_id,
                        file_path=rel_path,
                        symbol_name=name,
                        symbol_type=stype,
                        language=language,
                        line_start=ln,
                        line_end=end_ln,
                        signature=header[:140],
                        source_hash=file_hash,
                    )
                )
                rels.append(NormalizedRelationship(parent_id, sid, "CONTAINS", "verified", kw))
                container_spans.append((h_start, b_end, sid, name))

                em = self._EXTENDS_RE.search(header)
                if em and em.group(1) != name:
                    rels.append(NormalizedRelationship(sid, f"unresolved:{em.group(1)}", "EXTENDS", "inferred", "extends"))
                im = self._IMPLEMENTS_RE.search(header)
                if im:
                    for iface in im.group(1).split(","):
                        if_name = iface.strip().split("<")[0].strip()
                        if if_name:
                            rels.append(NormalizedRelationship(sid, f"unresolved:{if_name}", "IMPLEMENTS", "inferred", "implements"))
                continue

            fm = self._FUNC_RE.search(header)
            if fm:
                fname = fm.group(1)
                if fname in self._SKIP_NAMES:
                    continue
                parent_id = file_sym_id
                parent_name = ""
                for cs, ce, cid, cname in reversed(container_spans):
                    if cs < h_start and b_end < ce:
                        parent_id = cid
                        parent_name = cname
                        break
                stype = "Constructor" if parent_name and fname == parent_name else ("Method" if parent_id != file_sym_id else "Function")
                if (stype, fname, ln) in seen_syms:
                    continue
                seen_syms.add((stype, fname, ln))
                sid = stable_symbol_id(project_id, rel_path, stype, parent_id, fname, ln)
                vis = "private" if "private" in header else ("protected" if "protected" in header else "public")
                symbols.append(
                    NormalizedSymbol(
                        id=sid,
                        project_id=project_id,
                        parent_id=parent_id,
                        file_path=rel_path,
                        symbol_name=fname,
                        symbol_type=stype,
                        language=language,
                        line_start=ln,
                        line_end=end_ln,
                        signature=header[:140],
                        visibility=vis,
                        source_hash=file_hash,
                    )
                )
                rels.append(NormalizedRelationship(parent_id, sid, "CONTAINS", "verified", stype.lower()))

        return ParseResult(symbols=symbols, relationships=rels, imports=imports, extraction_status="ok")
