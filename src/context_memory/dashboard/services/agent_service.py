"""Dashboard service for Milestone 7.6 Agent & Session Explorer."""

from __future__ import annotations

from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.repositories.agent_explorer import AgentExplorerRepository
from context_memory.storage.repositories.intelligence import IntelligenceRepository
from context_memory.storage.repositories.timeline import TimelineRepository


class AgentEntityNotFoundError(Exception):
    """Raised when a requested agent, session, task, or handoff does not exist in the project."""


class AgentDashboardService:
    """Orchestrates read-model queries and safe user-initiated lifecycle operations."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.repo = AgentExplorerRepository(cm_app.db)
        self.timeline_repo = TimelineRepository(cm_app.db)
        self.intel_repo = IntelligenceRepository(cm_app.db)

    def _require_project(self, project_id: str) -> None:
        if not self.cm.project_repo.get_by_id(project_id):
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.get_statistics(project_id)

    def list_agents(
        self,
        project_id: str,
        *,
        search: str | None = None,
        status: str | None = None,
        adapter_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_agents(
            project_id,
            search=search,
            status=status,
            adapter_type=adapter_type,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_agent_detail(self, project_id: str, agent_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        detail = self.repo.get_agent_detail(project_id, agent_id)
        if not detail:
            raise AgentEntityNotFoundError(f"Agent '{agent_id}' not found in project '{project_id}'")
        return detail

    def get_agent_activity(
        self,
        project_id: str,
        agent_id: str | None = None,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        activity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        if agent_id and not self.repo.get_agent_detail(project_id, agent_id):
            raise AgentEntityNotFoundError(f"Agent '{agent_id}' not found in project '{project_id}'")

        # Reuse TimelineRepository's unified read-model without duplicating events
        if session_id:
            res = self.timeline_repo.get_entity_history(
                project_id, "session", session_id, limit=max(1, min(limit, 200)), offset=max(0, offset)
            )
            return {
                "project_id": project_id,
                "items": res["items"],
                "total": res["total"],
                "limit": res["limit"],
                "offset": res["offset"],
                "has_more": res["has_more"],
            }
        if task_id:
            res = self.timeline_repo.get_entity_history(
                project_id, "task", task_id, limit=max(1, min(limit, 200)), offset=max(0, offset)
            )
            return {
                "project_id": project_id,
                "items": res["items"],
                "total": res["total"],
                "limit": res["limit"],
                "offset": res["offset"],
                "has_more": res["has_more"],
            }

        category_filter = None
        if activity_type in {"agents", "sessions", "tasks"}:
            category_filter = activity_type
        res = self.timeline_repo.list_events(
            project_id,
            category=category_filter,
            agent_id=agent_id,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )
        items = res["items"]
        if not category_filter:
            # Keep agent/session/task/handoff/knowledge-relevant lifecycle events
            agent_cats = {"agents", "sessions", "tasks"}
            filtered = [i for i in items if i["category"] in agent_cats or "handoff" in (i.get("event_type") or "")]
            items = filtered
        if activity_type and activity_type not in {"agents", "sessions", "tasks"}:
            items = [i for i in items if i.get("event_type") == activity_type]
        return {
            "project_id": project_id,
            "items": items,
            "total": len(items) if activity_type else res.get("total", len(items)),
            "limit": res.get("limit", limit),
            "offset": res.get("offset", offset),
            "has_more": res.get("has_more", False),
        }

    def list_sessions(
        self,
        project_id: str,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_sessions(
            project_id,
            agent_id=agent_id,
            status=status,
            search=search,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_session_detail(self, project_id: str, session_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        detail = self.repo.get_session_detail(project_id, session_id)
        if not detail:
            raise AgentEntityNotFoundError(f"Session '{session_id}' not found in project '{project_id}'")
        return detail

    def list_session_checkpoints(self, project_id: str, session_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        self._require_project(project_id)
        res = self.repo.list_session_checkpoints(project_id, session_id, limit=max(1, min(limit, 200)), offset=max(0, offset))
        if res is None:
            raise AgentEntityNotFoundError(f"Session '{session_id}' not found in project '{project_id}'")
        return res

    def restore_session(self, project_id: str, session_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        try:
            res = self.cm.sessions.resume(project_id=project_id, session_id=session_id)
        except ValueError as exc:
            raise AgentEntityNotFoundError(str(exc)) from exc

        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type="session_restored",
            title=f"User restored session {session_id[:8]}",
            entity_id=session_id,
            agent_id=(res.get("session") or {}).get("agent_id"),
            details={"provenance_origin": "user_initiated", "checkpoint_count": len(res.get("checkpoints") or [])},
        )
        return {
            "project_id": project_id,
            "session_id": session_id,
            "restoration_status": "restored",
            "checkpoints_count": len(res.get("checkpoints") or []),
            "latest_checkpoint": res.get("latest_checkpoint"),
        }

    def list_tasks(
        self,
        project_id: str,
        *,
        status: str | None = None,
        agent_id: str | None = None,
        session_id: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_tasks(
            project_id,
            status=status,
            agent_id=agent_id,
            session_id=session_id,
            search=search,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_task_detail(self, project_id: str, task_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        detail = self.repo.get_task_detail(project_id, task_id)
        if not detail:
            raise AgentEntityNotFoundError(f"Task '{task_id}' not found in project '{project_id}'")
        return detail

    def list_task_checkpoints(self, project_id: str, task_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        self._require_project(project_id)
        res = self.repo.list_task_checkpoints(project_id, task_id, limit=max(1, min(limit, 200)), offset=max(0, offset))
        if res is None:
            raise AgentEntityNotFoundError(f"Task '{task_id}' not found in project '{project_id}'")
        return res

    def resume_task(self, project_id: str, task_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        existing = self.cm.task_repo.get_task(task_id)
        if not existing or existing["project_id"] != project_id:
            raise AgentEntityNotFoundError(f"Task '{task_id}' not found in project '{project_id}'")
        res = self.cm.tasks.resume(task_id)
        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type="task_resumed",
            title=f"User resumed task: {existing['description'][:80]}",
            entity_id=task_id,
            agent_id=existing.get("agent_id"),
            details={"provenance_origin": "user_initiated", "is_stale": res["checkpoint_staleness"]["is_stale"]},
        )
        return res

    def cancel_task(self, project_id: str, task_id: str, reason: str = "") -> dict[str, Any]:
        self._require_project(project_id)
        existing = self.cm.task_repo.get_task(task_id)
        if not existing or existing["project_id"] != project_id:
            raise AgentEntityNotFoundError(f"Task '{task_id}' not found in project '{project_id}'")
        res = self.cm.tasks.cancel(task_id, reason=reason.strip())
        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type="task_cancelled",
            title=f"User cancelled task: {existing['description'][:80]}",
            entity_id=task_id,
            agent_id=existing.get("agent_id"),
            details={"provenance_origin": "user_initiated", "reason": reason.strip()},
        )
        return res

    def list_handoffs(
        self,
        project_id: str,
        *,
        status: str | None = None,
        agent_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        return self.repo.list_handoffs(
            project_id,
            status=status,
            agent_id=agent_id,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )

    def get_handoff_detail(self, project_id: str, handoff_id: str) -> dict[str, Any]:
        self._require_project(project_id)
        detail = self.repo.get_handoff_detail(project_id, handoff_id)
        if not detail:
            raise AgentEntityNotFoundError(f"Handoff '{handoff_id}' not found in project '{project_id}'")
        return detail
