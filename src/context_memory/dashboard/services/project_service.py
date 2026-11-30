"""Project listing and synchronization service for the dashboard."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.project import (
    ProjectListResponse,
    ProjectSummaryItem,
    SyncResponse,
)


class ProjectNotFoundError(LookupError):
    """Raised when a requested project_id does not exist."""


class ProjectDashboardService:
    """Handles project selection and manual synchronization via ContextMemoryApp."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app

    def list_projects(self) -> ProjectListResponse:
        rows = self.cm.project_repo.list_all()
        items: list[ProjectSummaryItem] = []
        for p in rows:
            pid = p["id"]
            counts = self.cm.file_repo.count_by_status(pid)
            pending = self.cm.dirty_repo.count_pending(pid)
            available = Path(p["root_path"]).is_dir()
            sync_status = "unavailable" if not available else ("pending" if pending > 0 else "synced")
            items.append(
                ProjectSummaryItem(
                    id=pid,
                    name=p["name"],
                    root_path=p["root_path"],
                    project_type=p["project_type"],
                    created_at=p["created_at"],
                    updated_at=p["updated_at"],
                    indexed_files=counts.get("indexed", 0),
                    sync_status=sync_status,
                    available=available,
                )
            )
        return ProjectListResponse(projects=items, total=len(items))

    def require_project(self, project_id: str) -> dict:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def sync_project(
        self,
        project_id: str,
        force: bool = False,
        verification_mode: str = "incremental",
    ) -> SyncResponse:
        self.require_project(project_id)
        res = self.cm.projects.sync(
            project_id=project_id,
            force=force,
            verification_mode=verification_mode,
        )
        return SyncResponse(**res)
