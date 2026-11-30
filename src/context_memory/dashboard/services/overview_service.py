"""Overview, statistics, language/knowledge distribution, activity, and health service."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.overview import (
    ActivityEvent,
    ActivityResponse,
    ConsistencyWarningItem,
    HealthResponse,
    IndexingStatusSummary,
    KnowledgeCategoryStat,
    KnowledgeDistributionResponse,
    LanguageDistributionResponse,
    LanguageStat,
    ProjectOverviewResponse,
    ProjectStatistics,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


class OverviewDashboardService:
    """Aggregates project overview data strictly from existing repositories and engines."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app

    def _require_project(self, project_id: str) -> dict:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def get_statistics(self, project_id: str) -> ProjectStatistics:
        self._require_project(project_id)
        file_counts = self.cm.file_repo.count_by_status(project_id)
        mem_counts = self.cm.memory_repo.count_by_source_and_category(project_id)
        by_src = mem_counts["by_source_type"]
        by_cat = mem_counts["by_category"]

        extracted = by_src.get("extracted", 0)
        total_memories = sum(by_src.values())
        explicit = total_memories - extracted

        task_counts = self.cm.task_repo.count_tasks_by_status(project_id)
        active_tasks = task_counts.get("active", 0) + task_counts.get("paused", 0)
        active_agents = len(self.cm.session_repo.list_agents(project_id))
        warnings = self.cm.intel_repo.list_consistency_warnings(project_id)
        stale_memories = self.cm.memory_repo.count_stale(project_id)

        return ProjectStatistics(
            indexed_files=file_counts.get("indexed", 0),
            total_memories=total_memories,
            explicit_memories=explicit,
            extracted_knowledge=extracted,
            architecture_entries=by_cat.get("Architecture", 0),
            implementation_entries=by_cat.get("Implementation", 0),
            constraints=by_cat.get("Constraints", 0),
            decisions=by_cat.get("Decisions", 0),
            dependencies=by_cat.get("Dependencies", 0),
            errors=by_cat.get("Errors", 0),
            active_agents=active_agents,
            active_tasks=active_tasks,
            open_consistency_warnings=len(warnings),
            stale_memories=stale_memories,
        )

    def get_languages(self, project_id: str, max_buckets: int = 6) -> LanguageDistributionResponse:
        self._require_project(project_id)
        raw = self.cm.file_repo.count_by_language(project_id)
        total = sum(r["count"] for r in raw)
        if total == 0:
            return LanguageDistributionResponse(project_id=project_id, total_files=0, languages=[])

        items: list[LanguageStat] = []
        if len(raw) > max_buckets:
            top = raw[: max_buckets - 1]
            other_cnt = sum(r["count"] for r in raw[max_buckets - 1 :])
            for r in top:
                items.append(
                    LanguageStat(
                        language=r["language"],
                        count=r["count"],
                        percentage=round((r["count"] / total) * 100.0, 1),
                    )
                )
            items.append(
                LanguageStat(
                    language="other",
                    count=other_cnt,
                    percentage=round((other_cnt / total) * 100.0, 1),
                )
            )
        else:
            for r in raw:
                items.append(
                    LanguageStat(
                        language=r["language"],
                        count=r["count"],
                        percentage=round((r["count"] / total) * 100.0, 1),
                    )
                )
        return LanguageDistributionResponse(project_id=project_id, total_files=total, languages=items)

    def get_knowledge_distribution(self, project_id: str) -> KnowledgeDistributionResponse:
        self._require_project(project_id)
        mem_counts = self.cm.memory_repo.count_by_source_and_category(project_id)
        by_src = mem_counts["by_source_type"]
        by_cat = mem_counts["by_category"]
        extracted = by_src.get("extracted", 0)
        total = sum(by_src.values())
        explicit = total - extracted

        ordered_cats = ["Architecture", "Implementation", "Constraints", "Decisions", "Dependencies", "Errors"]
        categories = [KnowledgeCategoryStat(category=c, count=by_cat.get(c, 0)) for c in ordered_cats]
        for cat, cnt in sorted(by_cat.items()):
            if cat not in ordered_cats:
                categories.append(KnowledgeCategoryStat(category=cat, count=cnt))

        return KnowledgeDistributionResponse(
            project_id=project_id,
            total_memories=total,
            explicit_memories=explicit,
            extracted_knowledge=extracted,
            categories=categories,
        )

    def get_activity(self, project_id: str, limit: int = 20, offset: int = 0) -> ActivityResponse:
        self._require_project(project_id)
        rows, has_more = self.cm.intel_repo.list_timeline_paginated(
            project_id=project_id,
            limit=max(1, min(100, limit)),
            offset=max(0, offset),
        )
        events = [
            ActivityEvent(
                id=r["id"],
                event_type=r["event_type"],
                title=r["title"],
                relative_path=r.get("relative_path", ""),
                agent_id=r.get("agent_id"),
                details=r.get("details", {}),
                created_at=r["created_at"],
            )
            for r in rows
        ]
        return ActivityResponse(
            project_id=project_id,
            events=events,
            limit=limit,
            offset=offset,
            has_more=has_more,
        )

    def get_health(self, project_id: str) -> HealthResponse:
        self._require_project(project_id)
        raw = self.cm.consistency.get_project_health(project_id)
        warnings = [
            ConsistencyWarningItem(
                id=w["id"],
                warning_type=w["warning_type"],
                severity=w["severity"],
                description=w["description"],
                affected_sources=w.get("affected_sources", []),
                evidence=w.get("evidence", ""),
                confidence=float(w.get("confidence", 0.8)),
                suggested_investigation=w.get("suggested_investigation", ""),
            )
            for w in raw["warnings"]
        ]
        return HealthResponse(
            project_id=project_id,
            health_status=raw["health_status"],
            metrics=raw["metrics"],
            warnings=warnings,
        )

    def get_overview(self, project_id: str) -> ProjectOverviewResponse:
        project = self._require_project(project_id)
        available = Path(project["root_path"]).is_dir()
        pending_dirty = self.cm.dirty_repo.count_pending(project_id)
        failed_jobs = self.cm.file_repo.count_failed_jobs(project_id)
        sync_status = "unavailable" if not available else ("pending" if pending_dirty > 0 else "synced")

        health = self.get_health(project_id)
        stats = self.get_statistics(project_id)
        lang_resp = self.get_languages(project_id)
        know_resp = self.get_knowledge_distribution(project_id)

        indexing = IndexingStatusSummary(
            indexed_files=stats.indexed_files,
            pending_dirty_files=pending_dirty,
            failed_indexing_jobs=failed_jobs,
            last_sync=project["updated_at"],
            watcher_running=self.cm.watcher.is_running,
            worker_running=self.cm.watcher.worker.is_running,
            indexing_status=sync_status,
        )

        return ProjectOverviewResponse(
            project_id=project_id,
            name=project["name"],
            root_path=project["root_path"],
            project_type=project["project_type"],
            detected_languages=[l.language for l in lang_resp.languages if l.language != "other"],
            created_at=project["created_at"],
            last_sync=project["updated_at"],
            sync_status=sync_status,
            available=available,
            statistics=stats,
            indexing=indexing,
            languages=lang_resp.languages,
            knowledge_distribution=know_resp,
            health=health,
        )
