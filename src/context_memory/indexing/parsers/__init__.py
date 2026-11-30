"""Extensible multi-language parser registry and normalized architecture models."""

from __future__ import annotations

from context_memory.indexing.parsers.base import (
    LanguageParser,
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    ParserCapabilities,
    ParserRegistry,
    stable_symbol_id,
)
from context_memory.indexing.parsers.brace_parsers import BraceLanguageParser
from context_memory.indexing.parsers.python_parser import PythonAstParser
from context_memory.indexing.parsers.scripting_data_parsers import (
    ConfigBuildDocParser,
    RubyParser,
    ShellParser,
    SqlParser,
)
from context_memory.indexing.parsers.web_parsers import CssStyleParser, HtmlDocumentParser, JsTsParser


def default_parser_registry() -> ParserRegistry:
    """Create the default ParserRegistry with all built-in language parsers."""
    registry = ParserRegistry()
    registry.register(PythonAstParser())
    registry.register(HtmlDocumentParser())
    registry.register(CssStyleParser())
    registry.register(JsTsParser())
    registry.register(BraceLanguageParser())
    registry.register(RubyParser())
    registry.register(ShellParser())
    registry.register(SqlParser())
    registry.register(ConfigBuildDocParser(), filenames=("cmakelists.txt", "makefile"))
    return registry


__all__ = [
    "LanguageParser",
    "NormalizedRelationship",
    "NormalizedSymbol",
    "ParseResult",
    "ParserCapabilities",
    "ParserRegistry",
    "default_parser_registry",
    "stable_symbol_id",
]
