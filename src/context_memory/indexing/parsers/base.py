"""Universal normalized symbol/relationship models and extensible ParserRegistry."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


def stable_symbol_id(
    project_id: str,
    file_path: str,
    symbol_type: str,
    parent_id: str,
    symbol_name: str,
    line_start: int | None = None,
) -> str:
    """Deterministic identifier so unchanged symbols keep stable IDs across incremental syncs."""
    raw = f"{project_id}|{file_path}|{symbol_type}|{parent_id}|{symbol_name}|{line_start or 0}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class ParserCapabilities:
    """Explicit capabilities declared by each LanguageParser (never overclaimed)."""

    file_detection: bool = True
    syntax_parsing: bool = False
    symbol_extraction: bool = False
    scope_hierarchy: bool = False
    import_export: bool = False
    function_method: bool = False
    call_extraction: bool = False
    type_inheritance: bool = False
    source_locations: bool = False
    framework_extraction: bool = False


@dataclass
class NormalizedSymbol:
    """Language-agnostic architecture symbol record."""

    id: str
    project_id: str
    parent_id: str
    file_path: str
    symbol_name: str
    symbol_type: str
    language: str
    framework: str = ""
    line_start: int | None = None
    line_end: int | None = None
    col_start: int | None = None
    col_end: int | None = None
    signature: str = ""
    visibility: str = "public"
    documentation: str = ""
    extraction_status: str = "ok"
    source_hash: str = ""


@dataclass
class NormalizedRelationship:
    """Language-agnostic directed relationship between normalized symbols or files."""

    source_id: str
    target_id: str
    relationship_type: str
    confidence_kind: str = "verified"  # verified | inferred | unresolved
    evidence: str = ""


@dataclass
class ParseResult:
    """Normalized output of parsing a single file."""

    symbols: list[NormalizedSymbol] = field(default_factory=list)
    relationships: list[NormalizedRelationship] = field(default_factory=list)
    imports: list[dict[str, str]] = field(default_factory=list)
    extraction_status: str = "ok"  # ok | partial | parse_error
    limitations: list[str] = field(default_factory=list)


class LanguageParser(ABC):
    """Base interface for all language parsers in ParserRegistry."""

    parser_name: str = "base"
    parser_version: str = "1.0.0"
    languages: tuple[str, ...] = ()
    capabilities: ParserCapabilities = ParserCapabilities()

    @abstractmethod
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
        """Parse source text into NormalizedSymbol and NormalizedRelationship records."""


class ParserRegistry:
    """Registry mapping languages and special filenames to LanguageParser instances."""

    def __init__(self) -> None:
        self._by_language: dict[str, LanguageParser] = {}
        self._by_filename: dict[str, LanguageParser] = {}
        self._parsers: list[LanguageParser] = []

    def register(self, parser: LanguageParser, *, filenames: tuple[str, ...] = ()) -> None:
        self._parsers.append(parser)
        for lang in parser.languages:
            self._by_language[lang.lower()] = parser
        for fn in filenames:
            self._by_filename[fn.lower()] = parser

    def get_parser(self, language: str, rel_path: str = "") -> LanguageParser | None:
        name = rel_path.rsplit("/", 1)[-1].lower()
        if name in self._by_filename:
            return self._by_filename[name]
        return self._by_language.get((language or "").lower())

    def list_capabilities(self) -> list[dict[str, Any]]:
        return [
            {
                "parser_name": p.parser_name,
                "parser_version": p.parser_version,
                "languages": list(p.languages),
                "capabilities": {
                    "file_detection": p.capabilities.file_detection,
                    "syntax_parsing": p.capabilities.syntax_parsing,
                    "symbol_extraction": p.capabilities.symbol_extraction,
                    "scope_hierarchy": p.capabilities.scope_hierarchy,
                    "import_export": p.capabilities.import_export,
                    "function_method": p.capabilities.function_method,
                    "call_extraction": p.capabilities.call_extraction,
                    "type_inheritance": p.capabilities.type_inheritance,
                    "source_locations": p.capabilities.source_locations,
                    "framework_extraction": p.capabilities.framework_extraction,
                },
            }
            for p in self._parsers
        ]
