"""Timeline Explorer & Project Activity History dashboard service."""

from __future__ import annotations

from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.timeline import (
    EntityHistoryResponse,
    TimelineEventItem,
    TimelineFiltersResponse,
    TimelineListResponse,
    TimelineRelatedResponse,
    TimelineStatisticsResponse,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.repositories.timeline import (
    TimelineRepository,
    VALID_TIMELINE_CATEGORIES,
)


class TimelineEventNotFoundError(LookupError):
    """Raised when a requested timeline event_id does not exist in the project."""


class TimelineDashboardService:
    """Provides project-scoped unified timeline querying, statistics, and entity history."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.repo = TimelineRepository(cm_app.db)

    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def get_statistics(self, project_id: str) -> TimelineStatisticsResponse:
        self._require_project(project_id)
        return TimelineStatisticsResponse(project_id=project_id, **self.repo.get_statistics(project_id))

    def get_filters(self, project_id: str) -> TimelineFiltersResponse:
        self._require_project(project_id)
        return TimelineFiltersResponse(project_id=project_id, **self.repo.get_filter_options(project_id))

    def list_events(
        self,
        project_id: str,
        *,
        category: str | None = None,
        severity: str | None = None,
        source_subsystem: str | None = None,
        origin: str | None = None,
        file_path: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
        decision_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        query: str | None = None,
        sort: str = "newest",
        limit: int = 30,
        offset: int = 0,
    ) -> TimelineListResponse:
        self._require_project(project_id)
        if category and category not in VALID_TIMELINE_CATEGORIES:
            raise ValueError(f"Invalid category '{category}'. Allowed: {', '.join(VALID_TIMELINE_CATEGORIES)}")
        bounded_limit = max(1, min(100, limit))
        bounded_offset = max(0, offset)
        res = self.repo.list_events(
            project_id,
            category=category,
            severity=severity,
            source_subsystem=source_subsystem,
            origin=origin,
            file_path=file_path,
            agent_id=agent_id,
            task_id=task_id,
            decision_id=decision_id,
            date_from=date_from,
            date_to=date_to,
            query=query,
            sort=sort,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return TimelineListResponse(
            project_id=project_id,
            items=[TimelineEventItem(**i) for i in res["items"]],
            total=res["total"],
            limit=bounded_limit,
            offset=bounded_offset,
            has_more=res["has_more"],
        )

    def get_event_detail(self, project_id: str, event_id: str) -> TimelineEventItem:
        self._require_project(project_id)
        ev = self.repo.get_event_detail(project_id, event_id)
        if not ev:
            raise TimelineEventNotFoundError(f"Timeline event '{event_id}' not found in project '{project_id}'")
        return TimelineEventItem(**ev)

    def get_related_events(self, project_id: str, event_id: str) -> TimelineRelatedResponse:
        ev = self.get_event_detail(project_id, event_id)
        if ev.relative_path:
            hist = self.repo.list_events(project_id, file_path=ev.relative_path, limit=20, offset=0)
        elif ev.entity_id:
            hist = self.repo.get_entity_history(project_id, ev.entity_type, ev.entity_id, limit=20, offset=0)
        else:
            hist = {"items": []}
        related = [TimelineEventItem(**i) for i in hist["items"] if i["event_id"] != event_id]
        return TimelineRelatedResponse(
            project_id=project_id,
            event_id=event_id,
            entity_type=ev.entity_type,
            entity_id=ev.entity_id,
            related_events=related,
        )

    def get_entity_history(
        self,
        project_id: str,
        entity_type: str,
        entity_id: str,
        limit: int = 40,
        offset: int = 0,
    ) -> EntityHistoryResponse:
        self._require_project(project_id)
        bounded_limit = max(1, min(100, limit))
        bounded_offset = max(0, offset)
        res = self.repo.get_entity_history(project_id, entity_type, entity_id, limit=bounded_limit, offset=bounded_offset)
        return EntityHistoryResponse(
            project_id=project_id,
            entity_type=entity_type,
            entity_id=entity_id,
            items=[TimelineEventItem(**i) for i in res["items"]],
            total=res["total"],
            limit=bounded_limit,
            offset=bounded_offset,
            has_more=res["has_more"],
        )
