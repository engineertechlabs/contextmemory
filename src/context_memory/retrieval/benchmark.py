"""Deterministic retrieval quality evaluation & baseline comparison (M8.4 Phase 5)."""

from __future__ import annotations

import math
import time
from typing import Any


def _precision_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if k <= 0 or not retrieved:
        return 0.0
    top = retrieved[:k]
    hits = sum(1 for item in top if item in relevant)
    return round(hits / len(top), 4)


def _recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    top = retrieved[:k]
    hits = sum(1 for item in top if item in relevant)
    return round(hits / len(relevant), 4)


def _reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    for idx, item in enumerate(retrieved, start=1):
        if item in relevant:
            return round(1.0 / idx, 4)
    return 0.0


def _ndcg_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant or k <= 0:
        return 0.0
    dcg = 0.0
    for idx, item in enumerate(retrieved[:k], start=1):
        if item in relevant:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return round(dcg / idcg, 4) if idcg > 0 else 0.0


def evaluate_retrieval_suite(
    cm_app: Any,
    project_id: str,
    dataset: list[dict[str, Any]],
    *,
    k: int = 5,
    context_budget: int | None = None,
    ranking_mode: str = "m85_optimized",
) -> dict[str, Any]:
    """Run a deterministic retrieval benchmark dataset and compute IR & context metrics."""
    precisions_5: list[float] = []
    precisions_10: list[float] = []
    recalls_5: list[float] = []
    recalls_10: list[float] = []
    mrrs: list[float] = []
    ndcgs_5: list[float] = []
    ndcgs_10: list[float] = []
    latencies: list[float] = []
    utilizations: list[float] = []
    stale_exposures = 0
    conflict_exposures = 0
    per_query: list[dict[str, Any]] = []
    by_intent: dict[str, list[dict[str, float]]] = {}

    budget = context_budget or cm_app.settings.default_context_budget

    for case in dataset:
        query = str(case["query"])
        expected_ids = set(case.get("expected_ids") or [])
        expected_paths = set(case.get("expected_paths") or [])
        relevant = expected_ids | expected_paths

        t0 = time.perf_counter()
        pkg = cm_app.context.retrieve(
            project_id=project_id,
            task_description=query,
            context_budget=budget,
            record_telemetry=False,
            ranking_mode=ranking_mode,
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies.append(ms)

        scored_items: list[tuple[float, str]] = []
        for bucket in ("architecture_context", "related_decisions", "constraints", "relevant_memories"):
            for m in pkg.get(bucket, []):
                scored_items.append((float(m.get("relevance_score", 0.0)), m["id"]))
                if m.get("freshness") != "current" or m.get("provenance_status") in ("stale", "stale_evidence", "missing"):
                    stale_exposures += 1
        for f in pkg.get("relevant_file_summaries", []):
            if f.get("relative_path"):
                scored_items.append((float(f.get("relevance_score", 0.0)), f["relative_path"]))
        scored_items.sort(key=lambda x: x[0], reverse=True)
        retrieved_keys = [k_id for _, k_id in scored_items]

        if pkg.get("active_conflicts"):
            conflict_exposures += 1

        p_5 = _precision_at_k(retrieved_keys, relevant, 5)
        p_10 = _precision_at_k(retrieved_keys, relevant, 10)
        r_5 = _recall_at_k(retrieved_keys, relevant, 5)
        r_10 = _recall_at_k(retrieved_keys, relevant, 10)
        rr = _reciprocal_rank(retrieved_keys, relevant)
        ndcg_5 = _ndcg_at_k(retrieved_keys, relevant, 5)
        ndcg_10 = _ndcg_at_k(retrieved_keys, relevant, 10)
        util = round(pkg["estimated_token_count"] / budget, 4) if budget > 0 else 0.0

        precisions_5.append(p_5)
        precisions_10.append(p_10)
        recalls_5.append(r_5)
        recalls_10.append(r_10)
        mrrs.append(rr)
        ndcgs_5.append(ndcg_5)
        ndcgs_10.append(ndcg_10)
        utilizations.append(util)
        intent_cat = str(case.get("category", "general"))
        by_intent.setdefault(intent_cat, []).append({"p5": p_5, "p10": p_10, "r5": r_5, "r10": r_10, "mrr": rr, "ndcg5": ndcg_5, "ndcg10": ndcg_10})
        per_query.append(
            {
                "category": intent_cat,
                "query": query,
                "precision_at_5": p_5,
                "precision_at_10": p_10,
                "recall_at_5": r_5,
                "recall_at_10": r_10,
                "mrr": rr,
                "ndcg_at_5": ndcg_5,
                "ndcg_at_10": ndcg_10,
                "latency_ms": ms,
                "sufficiency": (pkg.get("context_sufficiency") or {}).get("status"),
                "token_utilization": util,
            }
        )

    sorted_lat = sorted(latencies)
    n = max(1, len(per_query))
    p95_idx = min(len(sorted_lat) - 1, max(0, int(math.ceil(0.95 * len(sorted_lat)) - 1))) if sorted_lat else 0

    intent_summary = {
        ic: {
            "count": len(rows),
            "precision_at_5": round(sum(r["p5"] for r in rows) / len(rows), 4),
            "recall_at_5": round(sum(r["r5"] for r in rows) / len(rows), 4),
            "mrr": round(sum(r["mrr"] for r in rows) / len(rows), 4),
            "ndcg_at_5": round(sum(r["ndcg5"] for r in rows) / len(rows), 4),
        }
        for ic, rows in by_intent.items()
    }

    return {
        "project_id": project_id,
        "query_count": len(per_query),
        "k": k,
        "metrics": {
            "precision_at_5": round(sum(precisions_5) / n, 4),
            "precision_at_10": round(sum(precisions_10) / n, 4),
            "recall_at_5": round(sum(recalls_5) / n, 4),
            "recall_at_10": round(sum(recalls_10) / n, 4),
            "precision_at_k": round(sum(precisions_5) / n, 4),
            "recall_at_k": round(sum(recalls_5) / n, 4),
            "mrr": round(sum(mrrs) / n, 4),
            "ndcg_at_5": round(sum(ndcgs_5) / n, 4),
            "ndcg_at_10": round(sum(ndcgs_10) / n, 4),
            "ndcg_at_k": round(sum(ndcgs_5) / n, 4),
            "latency_median_ms": sorted_lat[len(sorted_lat) // 2] if sorted_lat else 0.0,
            "latency_p95_ms": sorted_lat[p95_idx] if sorted_lat else 0.0,
            "avg_token_utilization": round(sum(utilizations) / n, 4),
            "relevant_evidence_coverage": round(sum(1 for r in recalls_10 if r > 0) / n, 4),
            "stale_evidence_exposures": stale_exposures,
            "contradictory_evidence_exposures": conflict_exposures,
        },
        "by_intent": intent_summary,
        "queries": per_query,
    }
