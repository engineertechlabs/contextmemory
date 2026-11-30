"""Deterministic ranking and token estimation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from context_memory.retrieval.query_planner import INTENT_CATEGORY_MAP

RANKING_VERSION = "m8.5-v1"


FRESHNESS_WEIGHT: dict[str, float] = {
    "current": 1.0,
    "uncertain": 0.65,
    "stale": 0.35,
}

SOURCE_TYPE_WEIGHT: dict[str, float] = {
    "agent": 1.15,
    "session_checkpoint": 1.15,
    "lifecycle_hook": 1.1,
    "extracted": 1.0,
}


def estimate_tokens(text: str) -> int:
    """Approximate token count (~4 characters per token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def file_importance_boost(relative_path: str) -> float:
    """Compute structural importance boost for a file path."""
    lower = relative_path.lower()
    name = Path(lower).name
    boost = 0.0
    if name in {"package.json", "pyproject.toml", "tsconfig.json", "readme.md", "agents.md", "architecture.md"}:
        boost += 0.6
    elif name in {"main.tsx", "main.ts", "index.tsx", "index.ts", "app.tsx", "app.ts", "mcp_server.py", "cli.py"}:
        boost += 0.5
    elif lower.startswith("src/") or lower.startswith("lib/"):
        boost += 0.3
    if "architecture" in lower or "schema" in lower:
        boost += 0.25
    return boost


class RankingEngine:
    """Scores retrieved memories and file summaries deterministically."""

    def score_memory(self, memory: dict[str, Any]) -> float:
        """Compute higher-is-better relevance score for a memory entry."""
        return self.explain_memory_score(memory)["final_score"]

    def explain_memory_score(
        self,
        memory: dict[str, Any],
        *,
        query_identifiers: list[str] | None = None,
        include_historical: bool = False,
        task_intent: str = "general",
        ranking_mode: str = "m85_optimized",
    ) -> dict[str, Any]:
        """Return exact deterministic ranking components matching score_memory()."""
        bm25 = float(memory.get("bm25_score", 0.0))
        text_relevance = max(0.0, -bm25) + 0.5
        importance = float(memory.get("importance", 3)) / 5.0
        confidence = float(memory.get("confidence", 0.8))
        freshness_key = str(memory.get("freshness", "current"))
        freshness = FRESHNESS_WEIGHT.get(freshness_key, 0.5)
        source_key = str(memory.get("source_type", "agent"))
        source_boost = SOURCE_TYPE_WEIGHT.get(source_key, 1.0)

        if ranking_mode == "m84_baseline":
            prov_key = str(memory.get("provenance_status", "unverified"))
            prov_weight = 0.95 if (include_historical and prov_key in ("superseded", "historical_decision", "archived")) else (
                0.15 if prov_key in ("superseded", "historical_decision", "archived") else (
                    1.1 if prov_key == "verified" else (0.7 if prov_key in ("stale", "missing", "stale_evidence", "outdated") else 1.0)
                )
            )
            ident_hits = 0
            if query_identifiers:
                hay = f"{memory.get('title', '')} {memory.get('content', '')}".lower()
                ident_hits = sum(1 for ident in query_identifiers if ident.lower() in hay)
            identifier_boost = round(ident_hits * 0.45, 4)
            intent_boost = 0.0
            final_score = round(
                ((text_relevance * 1.5 + importance + confidence + identifier_boost) * freshness * source_boost * prov_weight),
                4,
            )
            return {
                "ranking_version": "m84-baseline",
                "bm25_score": round(bm25, 4),
                "text_relevance": round(text_relevance, 4),
                "identifier_boost": identifier_boost,
                "intent_boost": 0.0,
                "task_intent": task_intent,
                "freshness_weight": freshness,
                "provenance_weight": prov_weight,
                "final_score": final_score,
            }

        prov_key = str(memory.get("provenance_status", "unverified"))
        if prov_key in ("superseded", "historical_decision", "archived"):
            prov_weight = 1.05 if include_historical else 0.15
            if include_historical:
                freshness = max(freshness, 0.95)
        elif prov_key == "verified":
            prov_weight = 1.1
        elif prov_key in ("stale", "missing", "stale_evidence", "outdated"):
            prov_weight = 0.7
        elif prov_key == "conflicting":
            prov_weight = 1.05
        else:
            prov_weight = 1.0

        ident_hits = 0
        if query_identifiers:
            hay = f"{memory.get('title', '')} {memory.get('content', '')}".lower()
            ident_hits = sum(1 for ident in query_identifiers if ident.lower() in hay)
        identifier_boost = round(min(2.4, ident_hits * 0.75), 4)

        pref_cats = INTENT_CATEGORY_MAP.get(task_intent, ())
        mem_cat = str(memory.get("category", ""))
        intent_boost = 0.85 if pref_cats and mem_cat == pref_cats[0] else (0.35 if mem_cat in pref_cats else 0.0)

        final_score = round(
            ((text_relevance * 1.5 + importance + confidence + identifier_boost + intent_boost) * freshness * source_boost * prov_weight),
            4,
        )
        return {
            "ranking_version": RANKING_VERSION,
            "bm25_score": round(bm25, 4),
            "bm25_direction": "more_negative_is_stronger_fts5_match",
            "text_relevance": round(text_relevance, 4),
            "identifier_boost": identifier_boost,
            "intent_boost": intent_boost,
            "task_intent": task_intent,
            "importance_normalized": round(importance, 4),
            "confidence": round(confidence, 4),
            "freshness": freshness_key,
            "freshness_weight": freshness,
            "provenance_status": prov_key,
            "provenance_weight": prov_weight,
            "source_type": source_key,
            "source_type_weight": source_boost,
            "formula": "(text_relevance * 1.5 + importance_norm + confidence + identifier_boost + intent_boost) * freshness_weight * source_weight * provenance_weight",
            "final_score": final_score,
        }

    def rank_memories(
        self,
        memories: list[dict[str, Any]],
        *,
        query_identifiers: list[str] | None = None,
        include_historical: bool = False,
        task_intent: str = "general",
        ranking_mode: str = "m85_optimized",
    ) -> list[dict[str, Any]]:
        scored = []
        for m in memories:
            item = dict(m)
            item["relevance_score"] = self.explain_memory_score(
                item,
                query_identifiers=query_identifiers,
                include_historical=include_historical,
                task_intent=task_intent,
                ranking_mode=ranking_mode,
            )["final_score"]
            scored.append(item)
        scored.sort(key=lambda x: x["relevance_score"], reverse=True)
        return scored

    def rank_file_summaries(
        self,
        summaries: list[dict[str, Any]],
        *,
        query_identifiers: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        scored = []
        for s in summaries:
            item = dict(s)
            bm25 = float(item.get("bm25_score", 0.0))
            boost = file_importance_boost(str(item.get("relative_path", "")))
            ident_hits = 0
            if query_identifiers:
                hay = f"{item.get('relative_path', '')} {item.get('summary', '')}".lower()
                ident_hits = sum(1 for ident in query_identifiers if ident.lower() in hay)
            item["relevance_score"] = round(max(0.0, -bm25) + 0.5 + boost + ident_hits * 0.45, 4)
            scored.append(item)
        scored.sort(key=lambda x: x["relevance_score"], reverse=True)
        return scored
