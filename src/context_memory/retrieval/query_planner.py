"""Deterministic query intent and identifier analysis for FTS5 retrieval planning."""

from __future__ import annotations

import re
from dataclasses import dataclass


_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_CAMEL_OR_DIGIT_RE = re.compile(r"(?:[A-Z][a-z0-9]+){2,}|[A-Za-z_]*\d+[A-Za-z0-9_]*")

STOP_WORDS = frozenset(
    {
        "how", "does", "what", "when", "where", "which", "who", "why",
        "are", "the", "and", "for", "with", "that", "this", "from",
        "into", "have", "has", "had", "can", "could", "should", "would",
        "will", "about", "all", "use", "using", "used",
    }
)

INTENT_CATEGORY_MAP: dict[str, tuple[str, ...]] = {
    "architecture": ("Architecture", "Decisions", "Constraints"),
    "implementation": ("Implementation", "Architecture", "Constraints"),
    "dependency": ("Dependencies", "Architecture", "Implementation"),
    "constraint": ("Constraints", "Architecture", "Decisions"),
    "decision": ("Decisions", "Architecture", "Constraints"),
    "historical": ("Decisions", "Architecture", "Implementation"),
    "error_resolution": ("Errors", "Implementation", "Constraints"),
    "task_continuation": ("Tasks", "Session", "Decisions", "Implementation"),
    "general": ("Architecture", "Decisions", "Constraints", "Implementation"),
}

_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("historical", ("history", "historical", "superseded", "previous", "previously", "earlier", "old", "why did we", "moved to", "move to")),
    ("error_resolution", ("error", "exception", "traceback", "failed", "failure", "bug", "fix", "crash", "timeout", "mismatch")),
    ("dependency", ("dependency", "dependencies", "import", "imports", "package", "library", "module", "depend", "graph")),
    ("constraint", ("constraint", "constraints", "rule", "rules", "policy", "forbidden", "must", "never", "limit", "security", "isolation")),
    ("decision", ("decision", "decisions", "adr", "rationale", "chosen", "choice", "tradeoff", "alternative")),
    ("task_continuation", ("continue", "resume", "handoff", "checkpoint", "next step", "pending", "session")),
    ("architecture", ("architecture", "design", "overview", "structure", "component", "layer", "schema", "pipeline")),
    ("implementation", ("implement", "implementation", "function", "method", "class", "initialize", "endpoint", "route", "handler", "expose")),
)


@dataclass(frozen=True)
class QueryPlan:
    """Structured query classification produced without LLM calls."""

    raw_query: str
    tokens: tuple[str, ...]
    identifiers: tuple[str, ...]
    keywords: tuple[str, ...]
    intent: str  # 'identifier', 'mixed', 'natural_language'
    task_intent: str = "general"
    preferred_categories: tuple[str, ...] = ("Architecture", "Decisions", "Constraints", "Implementation")
    include_historical: bool = False
    strategy_explanation: str = ""


def is_code_identifier(token: str) -> bool:
    """Return True if token looks like a code symbol, snake_case, CamelCase, or error code."""
    if "_" in token or any(ch.isdigit() for ch in token):
        return True
    if _CAMEL_OR_DIGIT_RE.search(token):
        return True
    if token.isupper() and len(token) >= 2:
        return True
    return False


def classify_task_intent(raw_query: str, identifiers: tuple[str, ...]) -> tuple[str, bool, str]:
    """Deterministically classify semantic task intent without an LLM."""
    lower = raw_query.lower()
    for intent_name, markers in _INTENT_KEYWORDS:
        matched = [m for m in markers if m in lower]
        if matched:
            include_hist = intent_name == "historical"
            return (
                intent_name,
                include_hist,
                f"Matched {intent_name} markers ({', '.join(matched[:3])}); prioritizing {', '.join(INTENT_CATEGORY_MAP[intent_name])}.",
            )
    if identifiers:
        return (
            "implementation",
            False,
            f"Detected code identifiers ({', '.join(identifiers[:3])}); prioritizing Implementation & Architecture.",
        )
    return (
        "general",
        False,
        "No specialized intent markers; using balanced Architecture, Decisions, Constraints, and Implementation retrieval.",
    )


def analyze_query(raw_query: str) -> QueryPlan:
    """Classify query tokens into code identifiers, natural-language keywords, and task intent."""
    raw_tokens = list(dict.fromkeys(_TOKEN_RE.findall(raw_query)))
    meaningful = [t for t in raw_tokens if t.lower() not in STOP_WORDS]
    if not meaningful:
        meaningful = raw_tokens

    identifiers = tuple(t for t in meaningful if is_code_identifier(t))
    keywords = tuple(t for t in meaningful if t not in identifiers)

    if identifiers and keywords:
        intent = "mixed"
    elif identifiers:
        intent = "identifier"
    else:
        intent = "natural_language"

    task_intent, include_hist, explanation = classify_task_intent(raw_query, identifiers)
    preferred = INTENT_CATEGORY_MAP.get(task_intent, INTENT_CATEGORY_MAP["general"])

    return QueryPlan(
        raw_query=raw_query,
        tokens=tuple(meaningful[:12]),
        identifiers=identifiers[:8],
        keywords=keywords[:8],
        intent=intent,
        task_intent=task_intent,
        preferred_categories=preferred,
        include_historical=include_hist,
        strategy_explanation=explanation,
    )
