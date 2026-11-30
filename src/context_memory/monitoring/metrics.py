"""Monitoring, token-efficiency analytics, and system diagnostics."""

from __future__ import annotations

from typing import Any

from context_memory.indexing.file_watcher import FileWatcherManager
from context_memory.storage.database import Database
from context_memory.storage.repositories.analytics import AnalyticsRepository
from context_memory.storage.repositories.dirty_files import DirtyFileRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


class MetricsService:
    """Provides project-level context reuse, token analytics, and runtime diagnostics."""

    def __init__(
        self,
        db: Database,
        project_repo: ProjectRepository,
        analytics_repo: AnalyticsRepository,
        dirty_repo: DirtyFileRepository,
        memory_repo: MemoryRepository,
        session_repo: SessionRepository,
        task_repo: TaskRepository,
        watcher: FileWatcherManager,
    ) -> None:
        self.db = db
        self.project_repo = project_repo
        self.analytics_repo = analytics_repo
        self.dirty_repo = dirty_repo
        self.memory_repo = memory_repo
        self.session_repo = session_repo
        self.task_repo = task_repo
        self.watcher = watcher

    def get_summary(self, project_id: str) -> dict[str, Any]:
        base = self.analytics_repo.get_project_metrics(project_id)
        base.update(self.task_repo.get_analytics_counts(project_id))
        return base

    def get_diagnostics(self, project_id: str | None = None) -> dict[str, Any]:
        projects = self.project_repo.list_all()
        mem_counts = self.memory_repo.count_by_source_and_category(project_id)
        task_counts = self.task_repo.count_tasks_by_status(project_id)
        pkg_counts = self.task_repo.get_analytics_counts(project_id)
        return {
            "database": {
                "path": str(self.db.db_path),
                "exists": self.db.db_path.exists(),
                "registered_projects": len(projects),
            },
            "agents_and_sessions": {
                "registered_agents": len(self.session_repo.list_agents(project_id)),
                "active_sessions": self.session_repo.count_active_sessions(project_id),
                "checkpoint_count": self.session_repo.count_checkpoints(project_id),
                "cross_agent_handoffs": pkg_counts["cross_agent_handoffs"],
            },
            "tasks": {
                "active": task_counts.get("active", 0),
                "paused": task_counts.get("paused", 0),
                "completed": task_counts.get("completed", 0),
                "pending": task_counts.get("pending", 0),
                "cancelled": task_counts.get("cancelled", 0),
            },
            "context_packages": {
                "prepared": pkg_counts["context_packages_prepared"],
                "injected": pkg_counts["context_packages_injected"],
                "reuse_rate": pkg_counts["context_reuse_rate"],
            },
            "memories": mem_counts,
            "watcher": {
                "running": self.watcher.is_running,
                "worker_running": self.watcher.worker.is_running,
                "watched_project_ids": self.watcher.watched_project_ids(),
            },
            "dirty_queue": {
                "pending_total": self.dirty_repo.count_pending(),
                "pending_for_project": self.dirty_repo.count_pending(project_id) if project_id else None,
            },
        }
