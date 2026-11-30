"""Analytics and context usage repository with explicit estimated vs actual metrics."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class AnalyticsRepository:
    """Records and summarizes context retrieval, latency, cache hit rate, and token metrics."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def record_usage(
        self,
        project_id: str,
        retrieved_memory_ids: list[str],
        input_tokens_estimated: int,
        baseline_tokens_estimated: int,
        total_indexed_tokens: int = 0,
        actual_agent_input_tokens: int | None = None,
        source_tokens_read: int | None = None,
        latency_ms: float = 0.0,
        cache_hits: int = 0,
        cache_misses: int = 0,
        session_id: str | None = None,
        agent_id: str | None = None,
    ) -> str:
        usage_id = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO context_usage (
                    id, session_id, agent_id, project_id, retrieved_memories,
                    input_tokens_estimated, baseline_tokens_estimated,
                    total_indexed_tokens, actual_agent_input_tokens, source_tokens_read,
                    latency_ms, cache_hits, cache_misses, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    usage_id,
                    session_id,
                    agent_id,
                    project_id,
                    json.dumps(retrieved_memory_ids),
                    input_tokens_estimated,
                    baseline_tokens_estimated,
                    total_indexed_tokens,
                    actual_agent_input_tokens,
                    source_tokens_read,
                    latency_ms,
                    cache_hits,
                    cache_misses,
                    now,
                ),
            )
        return usage_id

    def get_project_metrics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS retrieval_count,
                       COALESCE(SUM(input_tokens_estimated), 0) AS total_retrieved_tokens,
                       COALESCE(SUM(total_indexed_tokens), 0) AS total_indexed_tokens,
                       COALESCE(SUM(baseline_tokens_estimated), 0) AS total_baseline_tokens,
                       SUM(actual_agent_input_tokens) AS total_actual_agent_input_tokens,
                       SUM(source_tokens_read) AS total_source_tokens_read,
                       COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                       COALESCE(SUM(cache_hits), 0) AS total_cache_hits,
                       COALESCE(SUM(cache_misses), 0) AS total_cache_misses
                FROM context_usage
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

            total_retrieved = int(row["total_retrieved_tokens"]) if row else 0
            total_indexed = int(row["total_indexed_tokens"]) if row else 0
            total_baseline = int(row["total_baseline_tokens"]) if row else 0
            cache_hits = int(row["total_cache_hits"]) if row else 0
            cache_misses = int(row["total_cache_misses"]) if row else 0
            total_cache_checks = cache_hits + cache_misses
            cache_hit_rate = round(cache_hits / total_cache_checks, 4) if total_cache_checks > 0 else 1.0

            return {
                "retrieval_count": int(row["retrieval_count"]) if row else 0,
                "total_indexed_knowledge_tokens": total_indexed or total_baseline,
                "retrieved_context_tokens": total_retrieved,
                "estimated_knowledge_reduction_tokens": max(0, (total_indexed or total_baseline) - total_retrieved),
                "actual_agent_input_tokens": row["total_actual_agent_input_tokens"] if row else None,
                "source_tokens_read_by_agent": row["total_source_tokens_read"] if row else None,
                "avg_context_retrieval_latency_ms": round(float(row["avg_latency_ms"]), 2) if row else 0.0,
                "cache_hit_rate": cache_hit_rate,
                "cache_hits": cache_hits,
                "cache_misses": cache_misses,
                "measurement_note": (
                    "estimated_knowledge_reduction_tokens compares retrieved context against total indexed "
                    "project knowledge; it is a compression metric, not guaranteed real-world token savings."
                ),
            }
