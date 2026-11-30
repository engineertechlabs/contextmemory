"""Dashboard service for Milestone 7.8 Search Analytics & Context Retrieval Observatory."""

from __future__ import annotations

import time
from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.core.context_engine import redact_query_preview
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.retrieval.query_planner import analyze_query
from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

_VALID_RATINGS = {"relevant", "partially_relevant", "irrelevant", "missing_info"}


class RetrievalNotFoundError(Exception):
    """Raised when a retrieval event or context package does not exist in the project."""


class AnalyticsDashboardService:
    """Orchestrates retrieval telemetry, ranking explainability, diagnostics, and benchmarks."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.repo = SearchAnalyticsRepository(cm_app.db)

    def _require_project(self, project_id: str) -> None:
        if not self.cm.project_repo.get_by_id(project_id):
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")

    def get_overview(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_overview(project_id)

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
        self._require_project(project_id)
        return self.repo.list_retrievals(
            project_id,
            outcome=outcome,
            cache_status=cache_status,
            agent_id=agent_id,
            session_id=session_id,
            task_id=task_id,
            search=search,
            date_from=date_from,
            date_to=date_to,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_retrieval_detail(self, project_id: str, retrieval_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        det = self.repo.get_retrieval_detail(project_id, retrieval_id)
        if not det:
            raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' not found in project '{project_id}'")
        return det

    def get_retrieval_ranking(self, project_id: str, retrieval_id: str) -> dict[str, Any]:
        det = self.get_retrieval_detail(project_id, retrieval_id)
        return {
            "project_id": project_id,
            "retrieval_id": retrieval_id,
            "pipeline_stages": det.get("pipeline_stages", []),
            "selected_items": det.get("selected_items", []),
            "excluded_items": det.get("excluded_items", []),
            "ranking_formula": "(text_relevance * 1.5 + importance_norm + confidence) * freshness_weight * source_weight",
        }

    def get_quality(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_quality_analytics(project_id)

    def get_performance(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_performance_analytics(project_id)

    def get_tokens(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        ov = self.repo.get_overview(project_id)
        return {
            "project_id": project_id,
            **ov["token_analytics"],
            "distinction_note": (
                "Estimated tokens use ~4 chars/token heuristics. Measured tokens are only populated when an agent explicitly reports usage."
            ),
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
        self._require_project(project_id)
        return self.repo.list_context_packages(
            project_id,
            search=search,
            freshness=freshness,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_context_package_detail(self, project_id: str, package_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        det = self.repo.get_context_package_detail(project_id, package_id)
        if not det:
            raise RetrievalNotFoundError(f"Context package '{package_id}' not found in project '{project_id}'")
        return det

    def get_cache(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_cache_analytics(project_id)

    def get_diagnostics_info(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return {
            "project_id": project_id,
            "ranking_formula": "(text_relevance * 1.5 + importance_norm + confidence) * freshness_weight * source_weight",
            "supported_feedback_ratings": sorted(_VALID_RATINGS),
            "default_context_budget": self.cm.settings.default_context_budget,
        }

    def run_diagnostic(
        self,
        project_id: str,
        query: str,
        *,
        context_budget: int | None = None,
        record: bool = False,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        if not query or not query.strip():
            raise ValueError("Diagnostic query cannot be empty")
        qplan = analyze_query(query)
        pkg = self.cm.context.retrieve(
            project_id=project_id,
            task_description=query,
            context_budget=context_budget,
            record_telemetry=bool(record),
        )
        return {
            "project_id": project_id,
            "query_preview": redact_query_preview(query),
            "recorded": bool(record),
            "retrieval_id": pkg.get("retrieval_id") if record else None,
            "query_plan": {
                "intent": qplan.intent,
                "identifiers": list(qplan.identifiers),
                "keywords": list(qplan.keywords),
            },
            "estimated_token_count": pkg.get("estimated_token_count", 0),
            "context_retrieval_latency_ms": pkg.get("context_retrieval_latency_ms", 0.0),
            "pipeline_stages": pkg.get("pipeline_stages", []),
            "selected_items": pkg.get("selected_items_evidence", []),
            "excluded_items": pkg.get("excluded_items_evidence", []),
            "duplicates_suppressed": pkg.get("duplicates_suppressed", 0),
        }

    def submit_feedback(self, project_id: str, retrieval_id: str, rating: str, note: str = "") -> dict[str, Any]:
        self._require_project(project_id)
        if rating not in _VALID_RATINGS:
            raise ValueError(f"Invalid rating '{rating}'. Allowed: {sorted(_VALID_RATINGS)}")
        updated = self.repo.record_retrieval_feedback(project_id, retrieval_id, rating, note)
        if not updated:
            raise RetrievalNotFoundError(f"Retrieval '{retrieval_id}' not found in project '{project_id}'")
        return updated

    def run_benchmark(self, project_id: str, query: str = "architecture overview") -> dict[str, Any]:
        self._require_project(project_id)
        latencies: list[float] = []
        last_pkg: dict[str, Any] = {}
        for _ in range(5):
            t0 = time.perf_counter()
            last_pkg = self.cm.context.retrieve(
                project_id=project_id,
                task_description=query,
                record_telemetry=False,
            )
            latencies.append(round((time.perf_counter() - t0) * 1000.0, 2))
        latencies_sorted = sorted(latencies)
        return {
            "project_id": project_id,
            "iterations": len(latencies),
            "query_preview": redact_query_preview(query),
            "latencies_ms": latencies,
            "avg_ms": round(sum(latencies) / len(latencies), 2),
            "median_ms": latencies_sorted[len(latencies_sorted) // 2],
            "min_ms": latencies_sorted[0],
            "max_ms": latencies_sorted[-1],
            "estimated_token_count": last_pkg.get("estimated_token_count", 0),
        }

    def get_exploration_analytics(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_exploration_analytics(project_id)

    def record_exploration_event(
        self,
        project_id: str,
        *,
        event_kind: str,
        source_kind: str = "agent_reported",
        session_id: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
        target_path: str | None = None,
        sufficiency_status: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.record_exploration_event(
            project_id,
            event_kind=event_kind,
            source_kind=source_kind,
            session_id=session_id,
            agent_id=agent_id,
            task_id=task_id,
            target_path=target_path,
            sufficiency_status=sufficiency_status,
            details=details,
        )
