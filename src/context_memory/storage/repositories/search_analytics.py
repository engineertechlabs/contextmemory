"""Read-model repository for Milestone 7.8 Search Analytics & Context Retrieval Observatory."""

from __future__ import annotations

import json
import math
from typing import Any

from context_memory.storage.database import Database, utc_now_iso
from context_memory.storage.repositories.agent_explorer import sanitize_metadata


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (len(sorted_vals) - 1) * pct
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    val = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)
    return round(val, 2)


class SearchAnalyticsRepository:
    """Queries retrieval_events, context_usage, context_packages, and memory_feedback."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_overview(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            ev_rows = conn.execute(
                """
                SELECT outcome, cache_status, duration_ms, fts_ms, ranking_ms, assembly_ms,
                       selected_count, memory_count, file_count, estimated_tokens, measured_tokens,
                       query_fingerprint
                FROM retrieval_events
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchall()

            usage_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(input_tokens_estimated), 0) AS est_retrieved,
                       COALESCE(SUM(total_indexed_tokens), 0) AS est_indexed,
                       COALESCE(SUM(baseline_tokens_estimated), 0) AS est_baseline,
                       SUM(actual_agent_input_tokens) AS measured_input,
                       SUM(source_tokens_read) AS measured_source,
                       COALESCE(AVG(latency_ms), 0.0) AS avg_lat,
                       COALESCE(SUM(cache_hits), 0) AS hits,
                       COALESCE(SUM(cache_misses), 0) AS misses
                FROM context_usage
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

            pkg_row = conn.execute(
                """
                SELECT COUNT(*) AS total_pkgs,
                       SUM(CASE WHEN invalidated = 1 THEN 1 ELSE 0 END) AS invalidated_pkgs,
                       COALESCE(AVG(estimated_tokens), 0.0) AS avg_pkg_tokens,
                       SUM(actual_tokens) AS pkg_actual_tokens
                FROM context_packages
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

        total_reqs = len(ev_rows)
        if total_reqs == 0 and usage_row and int(usage_row["cnt"]) > 0:
            # Fallback to context_usage aggregates if historical retrievals predated M7.8
            total_reqs = int(usage_row["cnt"])

        successful = sum(1 for r in ev_rows if r["outcome"] == "success")
        empty = sum(1 for r in ev_rows if r["outcome"] == "empty")
        failed = sum(1 for r in ev_rows if r["outcome"] == "failed")
        unique_fps = len({r["query_fingerprint"] for r in ev_rows if r["query_fingerprint"]})
        latencies = sorted(float(r["duration_ms"]) for r in ev_rows)
        avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else round(float(usage_row["avg_lat"] or 0.0), 2)
        median_lat = _percentile(latencies, 0.5)
        p95_lat = _percentile(latencies, 0.95)

        cache_hits = sum(1 for r in ev_rows if r["cache_status"] == "hit")
        cache_misses = sum(1 for r in ev_rows if r["cache_status"] != "hit")
        if not ev_rows and usage_row:
            cache_hits = int(usage_row["hits"] or 0)
            cache_misses = int(usage_row["misses"] or 0)
        checks = cache_hits + cache_misses
        hit_ratio = round(cache_hits / checks, 4) if checks > 0 else 0.0

        est_prepared = sum(int(r["estimated_tokens"]) for r in ev_rows) or int(usage_row["est_retrieved"] or 0)
        est_indexed = int(usage_row["est_indexed"] or usage_row["est_baseline"] or 0) if usage_row else 0
        measured_injected = int(usage_row["measured_input"]) if usage_row and usage_row["measured_input"] is not None else None
        measured_pkg = int(pkg_row["pkg_actual_tokens"]) if pkg_row and pkg_row["pkg_actual_tokens"] is not None else None
        measured_consumed = measured_injected if measured_injected is not None else measured_pkg

        return {
            "project_id": project_id,
            "retrieval_activity": {
                "total_requests": total_reqs,
                "successful": successful,
                "empty": empty,
                "failed": failed,
                "unique_queries": unique_fps,
                "avg_latency_ms": avg_lat,
                "median_latency_ms": median_lat,
                "p95_latency_ms": p95_lat,
            },
            "context_preparation": {
                "total_packages": int(pkg_row["total_pkgs"] or 0) if pkg_row else 0,
                "invalidated_packages": int(pkg_row["invalidated_pkgs"] or 0) if pkg_row else 0,
                "cache_hits": cache_hits,
                "cache_misses": cache_misses,
                "cache_hit_ratio": hit_ratio,
                "avg_package_tokens": round(float(pkg_row["avg_pkg_tokens"] or 0.0), 1) if pkg_row else 0.0,
                "avg_memories_retrieved": round(sum(int(r["memory_count"]) for r in ev_rows) / len(ev_rows), 2) if ev_rows else 0.0,
                "avg_files_included": round(sum(int(r["file_count"]) for r in ev_rows) / len(ev_rows), 2) if ev_rows else 0.0,
            },
            "token_analytics": {
                "estimated_tokens_prepared": est_prepared,
                "estimated_indexed_tokens": est_indexed,
                "estimated_tokens_saved": max(0, est_indexed - est_prepared) if est_indexed > 0 else 0,
                "measured_tokens_injected": measured_injected,
                "measured_tokens_consumed": measured_consumed,
                "measured_tokens_saved": None,  # No defensible baseline unless agent reports baseline
            },
        }

    def list_retrievals(
        self,
        project_id: str,
        *,
        outcome: str | None = None,
        cache_status: str | None = None,
        agent_id: str | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        search: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["r.project_id = ?"]
        params: list[Any] = [project_id]
        if outcome:
            clauses.append("r.outcome = ?")
            params.append(outcome)
        if cache_status:
            if cache_status == "miss":
                clauses.append("r.cache_status != 'hit'")
            else:
                clauses.append("r.cache_status = ?")
                params.append(cache_status)
        if agent_id:
            clauses.append("r.agent_id = ?")
            params.append(agent_id)
        if session_id:
            clauses.append("r.session_id = ?")
            params.append(session_id)
        if task_id:
            clauses.append("r.task_id = ?")
            params.append(task_id)
        if search:
            q = f"%{search.strip().lower()}%"
            clauses.append("(LOWER(r.query_preview) LIKE ? OR LOWER(r.normalized_query) LIKE ? OR LOWER(r.query_fingerprint) LIKE ?)")
            params.extend([q, q, q])
        if date_from:
            clauses.append("r.completed_at >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("r.completed_at <= ?")
            params.append(f"{date_to}T23:59:59.999999+99:99" if len(date_to) == 10 else date_to)

        where_sql = " AND ".join(clauses)
        with self.db.read_only() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) AS cnt FROM retrieval_events r WHERE {where_sql}", params).fetchone()["cnt"])
            rows = conn.execute(
                f"""
                SELECT r.*, a.name AS agent_name
                FROM retrieval_events r
                LEFT JOIN agents a ON a.id = r.agent_id
                WHERE {where_sql}
                ORDER BY r.completed_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        items = [self._format_retrieval_summary(dict(r)) for r in rows]
        return {"project_id": project_id, "items": items, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(items) < total}

    def get_retrieval_detail(self, project_id: str, retrieval_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT r.*, a.name AS agent_name
                FROM retrieval_events r
                LEFT JOIN agents a ON a.id = r.agent_id
                WHERE r.id = ? AND r.project_id = ?
                """,
                (retrieval_id, project_id),
            ).fetchone()
            if not row:
                return None
        d = self._format_retrieval_summary(dict(row))
        d["pipeline_stages"] = json.loads(row["pipeline_stages_json"] or "[]")
        d["selected_items"] = json.loads(row["selected_items_json"] or "[]")
        d["excluded_items"] = json.loads(row["excluded_items_json"] or "[]")
        return d

    def record_retrieval_feedback(self, project_id: str, retrieval_id: str, rating: str, note: str = "") -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM retrieval_events WHERE id = ? AND project_id = ?",
                (retrieval_id, project_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE retrieval_events SET feedback_rating = ?, feedback_note = ? WHERE id = ?",
                (rating, note.strip(), retrieval_id),
            )
            updated = conn.execute("SELECT * FROM retrieval_events WHERE id = ?", (retrieval_id,)).fetchone()
        return self._format_retrieval_summary(dict(updated))

    def get_quality_analytics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT id, query_preview, query_fingerprint, outcome, duration_ms,
                       candidate_count, selected_count, duplicates_suppressed,
                       context_budget, estimated_tokens, selected_items_json, feedback_rating, completed_at
                FROM retrieval_events
                WHERE project_id = ?
                ORDER BY completed_at DESC
                LIMIT 500
                """,
                (project_id,),
            ).fetchall()

        zero_results = []
        slow_queries = []
        budget_exhausted = []
        duplicate_heavy = []
        stale_results_count = 0
        low_conf_count = 0
        feedback_counts: dict[str, int] = {}

        for r in rows:
            if r["feedback_rating"]:
                feedback_counts[r["feedback_rating"]] = feedback_counts.get(r["feedback_rating"], 0) + 1
            if r["outcome"] == "empty" or int(r["selected_count"]) == 0:
                zero_results.append({"id": r["id"], "query": r["query_preview"], "completed_at": r["completed_at"]})
            if float(r["duration_ms"]) > 100.0:
                slow_queries.append({"id": r["id"], "query": r["query_preview"], "duration_ms": r["duration_ms"]})
            if int(r["context_budget"]) > 0 and int(r["estimated_tokens"]) >= int(r["context_budget"]) * 0.95:
                budget_exhausted.append({"id": r["id"], "query": r["query_preview"], "estimated_tokens": r["estimated_tokens"], "budget": r["context_budget"]})
            if int(r["duplicates_suppressed"]) > 0:
                duplicate_heavy.append({"id": r["id"], "query": r["query_preview"], "duplicates_suppressed": r["duplicates_suppressed"]})

            sel = json.loads(r["selected_items_json"] or "[]")
            if sel:
                if any(item.get("freshness") == "stale" for item in sel):
                    stale_results_count += 1
                if all(float(item.get("confidence", 1.0)) < 0.6 for item in sel if "confidence" in item):
                    low_conf_count += 1

        return {
            "project_id": project_id,
            "total_evaluated": len(rows),
            "zero_result_count": len(zero_results),
            "zero_result_queries": zero_results[:15],
            "low_confidence_only_count": low_conf_count,
            "slow_query_count": len(slow_queries),
            "slow_queries": slow_queries[:15],
            "budget_exhausted_count": len(budget_exhausted),
            "duplicate_heavy_count": len(duplicate_heavy),
            "stale_provenance_retrievals": stale_results_count,
            "feedback_summary": feedback_counts,
        }

    def get_performance_analytics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT id, query_preview, duration_ms, fts_ms, ranking_ms, assembly_ms,
                       candidate_count, selected_count, cache_status, completed_at
                FROM retrieval_events
                WHERE project_id = ?
                ORDER BY completed_at DESC
                LIMIT 500
                """,
                (project_id,),
            ).fetchall()

        durs = sorted(float(r["duration_ms"]) for r in rows)
        fts_durs = sorted(float(r["fts_ms"]) for r in rows)
        rank_durs = sorted(float(r["ranking_ms"]) for r in rows)
        asm_durs = sorted(float(r["assembly_ms"]) for r in rows)
        slowest = sorted(
            [
                {
                    "id": r["id"],
                    "query": r["query_preview"],
                    "duration_ms": r["duration_ms"],
                    "fts_ms": r["fts_ms"],
                    "ranking_ms": r["ranking_ms"],
                    "assembly_ms": r["assembly_ms"],
                    "candidate_count": r["candidate_count"],
                    "cache_status": r["cache_status"],
                    "completed_at": r["completed_at"],
                }
                for r in rows
            ],
            key=lambda x: x["duration_ms"],
            reverse=True,
        )[:10]

        return {
            "project_id": project_id,
            "sample_count": len(rows),
            "avg_latency_ms": round(sum(durs) / len(durs), 2) if durs else 0.0,
            "median_latency_ms": _percentile(durs, 0.5),
            "p95_latency_ms": _percentile(durs, 0.95),
            "stage_averages_ms": {
                "fts_ms": round(sum(fts_durs) / len(fts_durs), 2) if fts_durs else 0.0,
                "ranking_ms": round(sum(rank_durs) / len(rank_durs), 2) if rank_durs else 0.0,
                "assembly_ms": round(sum(asm_durs) / len(asm_durs), 2) if asm_durs else 0.0,
            },
            "slowest_queries": slowest,
        }

    def list_context_packages(
        self,
        project_id: str,
        *,
        search: str | None = None,
        freshness: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["cp.project_id = ?"]
        params: list[Any] = [project_id]
        if freshness == "valid":
            clauses.append("cp.invalidated = 0")
        elif freshness == "invalidated":
            clauses.append("cp.invalidated = 1")
        if search:
            q = f"%{search.strip().lower()}%"
            clauses.append("(LOWER(cp.task_description) LIKE ? OR LOWER(cp.fingerprint) LIKE ?)")
            params.extend([q, q])

        where_sql = " AND ".join(clauses)
        with self.db.read_only() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) AS cnt FROM context_packages cp WHERE {where_sql}", params).fetchone()["cnt"])
            rows = conn.execute(
                f"""
                SELECT cp.*, a.name AS agent_name
                FROM context_packages cp
                LEFT JOIN agents a ON a.id = cp.agent_id
                WHERE {where_sql}
                ORDER BY cp.created_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        items = [self._format_context_package(dict(r), include_payload=False) for r in rows]
        return {"project_id": project_id, "items": items, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(items) < total}

    def get_context_package_detail(self, project_id: str, package_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT cp.*, a.name AS agent_name
                FROM context_packages cp
                LEFT JOIN agents a ON a.id = cp.agent_id
                WHERE cp.id = ? AND cp.project_id = ?
                """,
                (package_id, project_id),
            ).fetchone()
            return self._format_context_package(dict(row), include_payload=True) if row else None

    def get_cache_analytics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            ev_rows = conn.execute(
                "SELECT cache_status, duration_ms FROM retrieval_events WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            pkg_row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN invalidated = 0 THEN 1 ELSE 0 END) AS valid_cnt,
                       SUM(CASE WHEN invalidated = 1 THEN 1 ELSE 0 END) AS inv_cnt
                FROM context_packages
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()
        hits = [float(r["duration_ms"]) for r in ev_rows if r["cache_status"] == "hit"]
        misses = [float(r["duration_ms"]) for r in ev_rows if r["cache_status"] != "hit"]
        total_checks = len(hits) + len(misses)
        return {
            "project_id": project_id,
            "cache_hits": len(hits),
            "cache_misses": len(misses),
            "cache_hit_ratio": round(len(hits) / total_checks, 4) if total_checks > 0 else 0.0,
            "avg_cached_latency_ms": round(sum(hits) / len(hits), 2) if hits else None,
            "avg_uncached_latency_ms": round(sum(misses) / len(misses), 2) if misses else None,
            "total_packages": int(pkg_row["total"] or 0) if pkg_row else 0,
            "valid_packages": int(pkg_row["valid_cnt"] or 0) if pkg_row else 0,
            "invalidated_packages": int(pkg_row["inv_cnt"] or 0) if pkg_row else 0,
        }

    @staticmethod
    def _format_retrieval_summary(d: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": d["id"],
            "project_id": d["project_id"],
            "agent_id": d.get("agent_id"),
            "agent_name": d.get("agent_name") or ("Unknown Agent" if d.get("agent_id") else None),
            "session_id": d.get("session_id"),
            "task_id": d.get("task_id"),
            "query_fingerprint": d.get("query_fingerprint", ""),
            "query_preview": d.get("query_preview", ""),
            "normalized_query": d.get("normalized_query", ""),
            "intent": d.get("intent", ""),
            "outcome": d.get("outcome", "success"),
            "error_classification": d.get("error_classification", ""),
            "cache_status": d.get("cache_status", "miss"),
            "duration_ms": float(d.get("duration_ms") or 0.0),
            "fts_ms": float(d.get("fts_ms") or 0.0),
            "ranking_ms": float(d.get("ranking_ms") or 0.0),
            "assembly_ms": float(d.get("assembly_ms") or 0.0),
            "candidate_count": int(d.get("candidate_count") or 0),
            "selected_count": int(d.get("selected_count") or 0),
            "excluded_count": int(d.get("excluded_count") or 0),
            "memory_count": int(d.get("memory_count") or 0),
            "file_count": int(d.get("file_count") or 0),
            "duplicates_suppressed": int(d.get("duplicates_suppressed") or 0),
            "context_budget": int(d.get("context_budget") or 0),
            "estimated_tokens": int(d.get("estimated_tokens") or 0),
            "measured_tokens": d.get("measured_tokens"),
            "feedback_rating": d.get("feedback_rating", ""),
            "feedback_note": d.get("feedback_note", ""),
            "started_at": d.get("started_at", ""),
            "completed_at": d.get("completed_at", ""),
        }

    @staticmethod
    def _format_context_package(d: dict[str, Any], *, include_payload: bool) -> dict[str, Any]:
        dep_hashes = json.loads(d.get("dependency_hashes") or "{}")
        payload = json.loads(d.get("package_payload") or "{}") if include_payload else {}
        out: dict[str, Any] = {
            "id": d["id"],
            "project_id": d["project_id"],
            "session_id": d.get("session_id"),
            "agent_id": d.get("agent_id"),
            "agent_name": d.get("agent_name"),
            "fingerprint": d.get("fingerprint", ""),
            "task_description": sanitize_metadata(d.get("task_description", "")),
            "status": d.get("status", "prepared"),
            "invalidated": bool(d.get("invalidated", 0)),
            "freshness": "invalidated" if d.get("invalidated", 0) else "valid",
            "estimated_tokens": int(d.get("estimated_tokens") or 0),
            "actual_tokens": d.get("actual_tokens"),
            "dependency_files_count": len([k for k in dep_hashes.keys() if k != "_mem_versions"]),
            "created_at": d.get("created_at", ""),
        }
        if include_payload:
            out["dependency_hashes"] = sanitize_metadata(dep_hashes)
            out["included_memories"] = [
                {"id": x.get("id"), "title": x.get("title"), "category": x.get("category")}
                for b in ("architecture_context", "constraints", "related_decisions", "relevant_memories")
                for x in payload.get(b, [])
            ]
            out["included_files"] = [
                {"file_id": f.get("file_id"), "relative_path": f.get("relative_path")}
                for f in payload.get("relevant_file_summaries", [])
            ]
        return out

    def record_exploration_event(
        self,
        project_id: str,
        *,
        event_kind: str,
        source_kind: str,
        session_id: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
        target_path: str | None = None,
        sufficiency_status: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import uuid

        valid_events = {
            "retrieval_before_task",
            "context_prepared",
            "file_inspection",
            "directory_scan",
            "implementation_complete",
        }
        valid_sources = {"agent_reported", "ide_observed", "mcp_reported"}
        if event_kind not in valid_events:
            raise ValueError(f"Invalid event_kind '{event_kind}'. Allowed: {sorted(valid_events)}")
        if source_kind not in valid_sources:
            raise ValueError(f"Invalid source_kind '{source_kind}'. Allowed: {sorted(valid_sources)}")

        already_indexed_valid = 0
        if target_path and event_kind == "file_inspection":
            with self.db.read_only() as conn:
                frow = conn.execute(
                    """
                    SELECT f.id, f.status, fs.id AS summary_id
                    FROM files f
                    LEFT JOIN file_summaries fs ON fs.file_id = f.id
                    WHERE f.project_id = ? AND f.relative_path = ?
                    LIMIT 1
                    """,
                    (project_id, target_path),
                ).fetchone()
                if frow and frow["status"] == "indexed" and frow["summary_id"]:
                    already_indexed_valid = 1

        ev_id = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO exploration_telemetry (
                    id, project_id, session_id, agent_id, task_id,
                    event_kind, source_kind, target_path, already_indexed_valid,
                    sufficiency_status, details_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev_id,
                    project_id,
                    session_id,
                    agent_id,
                    task_id,
                    event_kind,
                    source_kind,
                    target_path,
                    already_indexed_valid,
                    sufficiency_status,
                    json.dumps(sanitize_metadata(details or {})),
                    now,
                ),
            )
        return {
            "id": ev_id,
            "project_id": project_id,
            "event_kind": event_kind,
            "source_kind": source_kind,
            "target_path": target_path,
            "already_indexed_valid": bool(already_indexed_valid),
            "created_at": now,
        }

    def get_exploration_analytics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT session_id, agent_id, task_id, event_kind, source_kind,
                       target_path, already_indexed_valid, sufficiency_status,
                       details_json, created_at
                FROM exploration_telemetry
                WHERE project_id = ?
                ORDER BY created_at ASC
                """,
                (project_id,),
            ).fetchall()

            ret_rows = conn.execute(
                """
                SELECT query_fingerprint, intent, query_preview, session_id
                FROM retrieval_events
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchall()

        events = [dict(r) for r in rows]
        by_source = {"agent_reported": 0, "ide_observed": 0, "mcp_reported": 0}
        sufficiency_breakdown = {
            "sufficient": 0,
            "partially_sufficient": 0,
            "insufficient": 0,
            "stale_evidence": 0,
        }

        retrievals_before_task = 0
        context_prepared_count = 0
        files_inspected_after_retrieval = 0
        files_already_valid = 0
        directory_scans = 0
        sessions_with_retrieval: set[str] = set()
        sessions_with_completion: set[str] = set()
        session_file_counts: dict[tuple[str, str], int] = {}
        cross_session_files: dict[str, set[str]] = {}

        for ev in events:
            sk = ev["source_kind"]
            if sk in by_source:
                by_source[sk] += 1
            ek = ev["event_kind"]
            sid = ev.get("session_id") or "_default"
            if ev.get("sufficiency_status") in sufficiency_breakdown:
                sufficiency_breakdown[ev["sufficiency_status"]] += 1

            if ek == "retrieval_before_task":
                retrievals_before_task += 1
                sessions_with_retrieval.add(sid)
            elif ek == "context_prepared":
                context_prepared_count += 1
                sessions_with_retrieval.add(sid)
            elif ek == "file_inspection":
                if sid in sessions_with_retrieval:
                    files_inspected_after_retrieval += 1
                if ev["already_indexed_valid"]:
                    files_already_valid += 1
                tp = ev.get("target_path") or ""
                if tp:
                    session_file_counts[(sid, tp)] = session_file_counts.get((sid, tp), 0) + 1
                    cross_session_files.setdefault(tp, set()).add(sid)
            elif ek == "directory_scan":
                directory_scans += 1
            elif ek == "implementation_complete":
                sessions_with_completion.add(sid)

        repeated_in_session = sum(max(0, c - 1) for c in session_file_counts.values() if c > 1)
        repeated_project_scans = max(0, directory_scans - 1)

        # Duplicate exploration patterns across sessions
        arch_re_reads = [p for p, sids in cross_session_files.items() if len(sids) > 1 and ("arch" in p.lower() or "readme" in p.lower() or "agents" in p.lower())]
        entrypoint_re_reads = [p for p, sids in cross_session_files.items() if len(sids) > 1 and ("main" in p.lower() or "app.py" in p.lower() or "cli.py" in p.lower() or "server" in p.lower())]
        decision_query_sessions: dict[str, set[str]] = {}
        for rr in ret_rows:
            if rr["intent"] in ("architecture", "decision") or "decision" in (rr["query_preview"] or "").lower():
                decision_query_sessions.setdefault(rr["query_fingerprint"], set()).add(rr["session_id"] or "_default")
        repeated_decision_searches = sum(1 for sids in decision_query_sessions.values() if len(sids) > 1)

        correlated_sessions = len(sessions_with_retrieval & sessions_with_completion)
        correlation_rate = round(correlated_sessions / len(sessions_with_completion), 3) if sessions_with_completion else 0.0

        recommendations: list[str] = []
        if repeated_in_session > 0:
            recommendations.append("Use prepared context packages within the session instead of re-reading the same files.")
        if repeated_project_scans > 0:
            recommendations.append("Consult project_status and context_prepare before running directory scans.")
        if arch_re_reads or entrypoint_re_reads:
            recommendations.append("Pin frequently re-read architecture/entrypoint files as high-importance Architecture memories.")

        return {
            "project_id": project_id,
            "telemetry_sources": by_source,
            "retrieval_before_task_count": retrievals_before_task,
            "context_prepared_count": context_prepared_count,
            "files_inspected_after_retrieval": files_inspected_after_retrieval,
            "files_already_represented_by_valid_knowledge": files_already_valid,
            "repeated_file_inspections_in_session": repeated_in_session,
            "repeated_project_scans": repeated_project_scans,
            "context_sufficiency_breakdown": sufficiency_breakdown,
            "retrieval_to_implementation_correlation": {
                "completed_sessions": len(sessions_with_completion),
                "correlated_sessions": correlated_sessions,
                "correlation_rate": correlation_rate,
            },
            "duplicate_exploration_patterns": {
                "repeated_architecture_doc_reads": arch_re_reads,
                "repeated_entrypoint_rediscovery": entrypoint_re_reads,
                "repeated_decision_searches": repeated_decision_searches,
                "recommendations": recommendations,
            },
        }

    def get_adoption_report(self, project_id: str, *, session_id: str | None = None) -> dict[str, Any]:
        """Assess per-session and project-level context-first agent adoption using observed telemetry."""
        with self.db.read_only() as conn:
            sess_sql = "SELECT id, agent_id, task_title, status, started_at, ended_at FROM sessions WHERE project_id = ?"
            sess_params: list[Any] = [project_id]
            if session_id:
                sess_sql += " AND id = ?"
                sess_params.append(session_id)
            sess_sql += " ORDER BY started_at DESC"
            sessions = [dict(r) for r in conn.execute(sess_sql, sess_params).fetchall()]

            exp_sql = (
                "SELECT session_id, agent_id, event_kind, source_kind, target_path, "
                "already_indexed_valid, sufficiency_status, created_at "
                "FROM exploration_telemetry WHERE project_id = ?"
            )
            exp_params: list[Any] = [project_id]
            if session_id:
                exp_sql += " AND session_id = ?"
                exp_params.append(session_id)
            exp_sql += " ORDER BY created_at ASC"
            exp_rows = [dict(r) for r in conn.execute(exp_sql, exp_params).fetchall()]

            ret_sql = (
                "SELECT session_id, agent_id, intent, outcome, cache_status, estimated_tokens, "
                "selected_count, started_at FROM retrieval_events WHERE project_id = ?"
            )
            ret_params: list[Any] = [project_id]
            if session_id:
                ret_sql += " AND session_id = ?"
                ret_params.append(session_id)
            ret_rows = [dict(r) for r in conn.execute(ret_sql, ret_params).fetchall()]

        ev_by_sess: dict[str, list[dict[str, Any]]] = {}
        sources_total = {"agent_reported": 0, "mcp_reported": 0, "ide_observed": 0}
        for e in exp_rows:
            sk = e.get("source_kind", "")
            if sk in sources_total:
                sources_total[sk] += 1
            sid = e.get("session_id") or "_unscoped"
            ev_by_sess.setdefault(sid, []).append(e)

        ret_by_sess: dict[str, list[dict[str, Any]]] = {}
        for r in ret_rows:
            sid = r.get("session_id") or "_unscoped"
            ret_by_sess.setdefault(sid, []).append(r)

        session_ids = [s["id"] for s in sessions]
        for sid in list(ev_by_sess.keys()) + list(ret_by_sess.keys()):
            if sid not in session_ids and sid != "_unscoped":
                session_ids.append(sid)

        assessments: list[dict[str, Any]] = []
        counts = {"adopted": 0, "partially_adopted": 0, "not_adopted": 0, "insufficient_evidence": 0}
        for sid in session_ids:
            evs = ev_by_sess.get(sid, [])
            rets = ret_by_sess.get(sid, [])
            retrievals = [e for e in evs if e["event_kind"] in ("retrieval_before_task", "context_prepared")]
            inspections = [e for e in evs if e["event_kind"] == "file_inspection"]
            scans = [e for e in evs if e["event_kind"] == "directory_scan"]
            completions = [e for e in evs if e["event_kind"] == "implementation_complete"]

            seen_files: set[str] = set()
            repeated = 0
            for ins in inspections:
                tp = ins.get("target_path") or ""
                if tp:
                    if tp in seen_files:
                        repeated += 1
                    seen_files.add(tp)

            has_retrieval = len(retrievals) > 0 or len(rets) > 0
            first_ret_ts = min([e["created_at"] for e in retrievals] + [r["started_at"] for r in rets], default=None)
            first_insp_ts = min([e["created_at"] for e in inspections + scans], default=None)
            retrieval_before_inspection = bool(
                has_retrieval and (first_insp_ts is None or (first_ret_ts is not None and first_ret_ts <= first_insp_ts))
            )

            if not evs and not rets:
                status = "insufficient_evidence"
                reason = "No retrieval or exploration events recorded for this session."
            elif not has_retrieval and (inspections or scans or completions):
                status = "not_adopted"
                reason = "Exploration/implementation occurred without Context Memory retrieval."
            elif has_retrieval and retrieval_before_inspection and len(scans) == 0 and repeated == 0:
                status = "adopted"
                reason = "Context Memory retrieved before file inspection with zero directory scans or repeated reads."
            else:
                status = "partially_adopted"
                reason = "Context Memory was consulted, but unpreceded scans, late retrieval, or repeated reads occurred."

            counts[status] += 1
            assessments.append(
                {
                    "session_id": sid,
                    "adoption_status": status,
                    "reason": reason,
                    "retrieval_events": len(retrievals) + len(rets),
                    "context_prepared": sum(1 for e in evs if e["event_kind"] == "context_prepared"),
                    "files_inspected": len(inspections),
                    "files_already_in_valid_context": sum(1 for e in inspections if e.get("already_indexed_valid")),
                    "repeated_inspections": repeated,
                    "directory_scans": len(scans),
                    "retrieval_before_inspection": retrieval_before_inspection,
                    "implementation_completed": len(completions) > 0,
                }
            )

        return {
            "project_id": project_id,
            "evidence_sources": sources_total,
            "ide_file_read_telemetry": "available" if sources_total["ide_observed"] > 0 else "unavailable",
            "adoption_rules": {
                "adopted": "Retrieval/bootstrap invoked before file inspection, zero directory scans, zero repeated inspections.",
                "partially_adopted": "Retrieval invoked, but accompanied by directory scans, late retrieval, or repeated reads.",
                "not_adopted": "File inspections, scans, or completion recorded without any Context Memory retrieval.",
                "insufficient_evidence": "No retrieval or exploration telemetry recorded for the session.",
            },
            "summary": counts,
            "sessions": assessments,
        }

    def get_token_measurement_report(self, project_id: str) -> dict[str, Any]:
        """Separate estimated vs. actual agent input token measurements; never fabricate actual savings."""
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS samples,
                       COALESCE(SUM(total_indexed_tokens), 0) AS indexed_est,
                       COALESCE(SUM(input_tokens_estimated), 0) AS retrieved_est,
                       COALESCE(SUM(baseline_tokens_estimated), 0) AS baseline_est,
                       SUM(actual_agent_input_tokens) AS actual_input_sum,
                       SUM(source_tokens_read) AS measured_baseline_sum,
                       COUNT(actual_agent_input_tokens) AS actual_input_samples,
                       COUNT(source_tokens_read) AS measured_baseline_samples
                FROM context_usage
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

        samples = int(row["samples"] or 0)
        indexed_est = int(row["indexed_est"] or 0)
        retrieved_est = int(row["retrieved_est"] or 0)
        baseline_est = int(row["baseline_est"] or 0)
        est_reduction = max(0, baseline_est - retrieved_est) if baseline_est > 0 else max(0, indexed_est - retrieved_est)

        actual_samples = int(row["actual_input_samples"] or 0)
        baseline_samples = int(row["measured_baseline_samples"] or 0)
        actual_input = int(row["actual_input_sum"]) if actual_samples > 0 and row["actual_input_sum"] is not None else None
        measured_baseline = (
            int(row["measured_baseline_sum"])
            if baseline_samples > 0 and row["measured_baseline_sum"] is not None
            else None
        )

        if actual_input is not None and measured_baseline is not None:
            actual_reduction: int | None = max(0, measured_baseline - actual_input)
            measurement_status = "measured"
            confidence = "high"
            evidence_source = "client_reported_actual_and_baseline_tokens"
        elif actual_input is not None:
            actual_reduction = None
            measurement_status = "partial_actual"
            confidence = "medium"
            evidence_source = "client_reported_input_tokens_without_measured_baseline"
        elif samples > 0:
            actual_reduction = None
            measurement_status = "unavailable"
            confidence = "estimate_only"
            evidence_source = "heuristic_token_estimates_only"
        else:
            actual_reduction = None
            measurement_status = "unavailable"
            confidence = "none"
            evidence_source = "no_usage_records"

        return {
            "project_id": project_id,
            "measurement_status": measurement_status,
            "measurement_confidence": confidence,
            "evidence_source": evidence_source,
            "usage_samples": samples,
            "indexed_knowledge_token_estimate": indexed_est,
            "retrieved_context_token_estimate": retrieved_est,
            "estimated_token_reduction": est_reduction,
            "actual_agent_input_tokens": actual_input,
            "baseline_input_tokens_measured": measured_baseline,
            "actual_token_reduction": actual_reduction,
            "actual_token_samples": actual_samples,
            "measured_baseline_samples": baseline_samples,
        }

    def get_memory_usefulness_report(self, project_id: str) -> dict[str, Any]:
        """Classify project memories into high_utility, useful, low_utility, or insufficient_evidence."""
        with self.db.read_only() as conn:
            mems = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, category, title, source_type, freshness, provenance_status, importance, created_at, updated_at FROM memories WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
            ]
            ver_counts = {
                r["memory_id"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT memory_id, COUNT(*) AS cnt FROM memory_versions WHERE project_id = ? GROUP BY memory_id",
                    (project_id,),
                ).fetchall()
            }
            rev_counts = {
                r["memory_id"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT memory_id, COUNT(*) AS cnt FROM memory_revalidations WHERE project_id = ? GROUP BY memory_id",
                    (project_id,),
                ).fetchall()
            }
            fb_rows = conn.execute(
                "SELECT mf.memory_id, mf.feedback_type FROM memory_feedback mf JOIN memories m ON m.id = mf.memory_id WHERE m.project_id = ?",
                (project_id,),
            ).fetchall()
            ret_rows = conn.execute(
                "SELECT session_id, selected_items_json FROM retrieval_events WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            rel_rows = conn.execute(
                """
                SELECT mr.source_memory_id, mr.target_memory_id, mr.relation_type
                FROM memory_relations mr
                JOIN memories m ON m.id = mr.source_memory_id
                WHERE m.project_id = ?
                """,
                (project_id,),
            ).fetchall()

        retrieval_counts: dict[str, int] = {}
        session_reuse: dict[str, set[str]] = {}
        for rr in ret_rows:
            sid = rr["session_id"] or "_default"
            try:
                items = json.loads(rr["selected_items_json"] or "[]")
            except ValueError:
                items = []
            for it in items:
                if it.get("kind") == "memory" and it.get("id"):
                    mid = it["id"]
                    retrieval_counts[mid] = retrieval_counts.get(mid, 0) + 1
                    session_reuse.setdefault(mid, set()).add(sid)

        useful_fb: dict[str, int] = {}
        neg_fb: dict[str, int] = {}
        for fr in fb_rows:
            mid = fr["memory_id"]
            if fr["feedback_type"] == "useful":
                useful_fb[mid] = useful_fb.get(mid, 0) + 1
            elif fr["feedback_type"] in ("irrelevant", "outdated", "incorrect", "conflicting"):
                neg_fb[mid] = neg_fb.get(mid, 0) + 1

        superseded_cnt: dict[str, int] = {}
        conflict_cnt: dict[str, int] = {}
        for rel in rel_rows:
            rt = rel["relation_type"]
            if rt == "superseded_by":
                superseded_cnt[rel["source_memory_id"]] = superseded_cnt.get(rel["source_memory_id"], 0) + 1
            elif rt == "conflicts_with":
                conflict_cnt[rel["source_memory_id"]] = conflict_cnt.get(rel["source_memory_id"], 0) + 1
                conflict_cnt[rel["target_memory_id"]] = conflict_cnt.get(rel["target_memory_id"], 0) + 1

        summary = {"high_utility": 0, "useful": 0, "low_utility": 0, "insufficient_evidence": 0}
        entries: list[dict[str, Any]] = []
        for m in mems:
            mid = m["id"]
            rc = retrieval_counts.get(mid, 0)
            sessions_used = len(session_reuse.get(mid, set()))
            pos = useful_fb.get(mid, 0)
            neg = neg_fb.get(mid, 0)
            sup = superseded_cnt.get(mid, 0)
            conf = conflict_cnt.get(mid, 0)

            if rc == 0 and pos == 0 and neg == 0 and sup == 0:
                utility = "insufficient_evidence"
                conf_level = "none"
            elif (sessions_used >= 2 or rc >= 3 or pos >= 2) and neg == 0 and m.get("freshness") == "current" and sup == 0:
                utility = "high_utility"
                conf_level = "high" if sessions_used >= 2 or pos >= 1 else "medium"
            elif (rc >= 1 or pos >= 1) and neg <= pos and sup == 0:
                utility = "useful"
                conf_level = "medium"
            else:
                utility = "low_utility"
                conf_level = "medium" if (neg > 0 or sup > 0) else "low"

            summary[utility] += 1
            entries.append(
                {
                    "memory_id": mid,
                    "title": m["title"],
                    "category": m["category"],
                    "utility_class": utility,
                    "confidence": conf_level,
                    "evidence_source": "retrieval_events_and_feedback",
                    "retrieval_count": rc,
                    "cross_session_reuse": sessions_used,
                    "version_count": ver_counts.get(mid, 1),
                    "revalidation_count": rev_counts.get(mid, 0),
                    "supersession_count": sup,
                    "conflict_count": conf,
                    "positive_feedback": pos,
                    "negative_feedback": neg,
                    "freshness": m["freshness"],
                }
            )

        return {
            "project_id": project_id,
            "classification_rules": {
                "high_utility": "Retrieved across >=2 sessions or >=3 times (or >=2 useful feedback) with current freshness and zero negative/supersession signals.",
                "useful": "Retrieved >=1 time or positive feedback with no net negative signals or supersession.",
                "low_utility": "Superseded, stale/negative feedback outweighs positive, or repeated retrieval issues.",
                "insufficient_evidence": "Never retrieved and no feedback/supersession evidence yet (never inferred useless from missing IDE telemetry).",
            },
            "summary": summary,
            "memories": entries,
        }
