"""Project registration, status, and incremental synchronization."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from context_memory.indexing.file_indexer import FileIndexer
from context_memory.indexing.git_analyzer import GitAnalyzer
from context_memory.indexing.scanner import ProjectScanner
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository


class ProjectManager:
    """Coordinates project lifecycle, registration, and incremental sync."""

    def __init__(
        self,
        project_repo: ProjectRepository,
        file_repo: FileRepository,
        memory_repo: MemoryRepository,
        session_repo: SessionRepository,
        scanner: ProjectScanner,
        indexer: FileIndexer,
        git_analyzer: GitAnalyzer,
    ) -> None:
        self.project_repo = project_repo
        self.file_repo = file_repo
        self.memory_repo = memory_repo
        self.session_repo = session_repo
        self.scanner = scanner
        self.indexer = indexer
        self.git_analyzer = git_analyzer

    def initialize(self, root_path: str, project_name: str | None = None) -> dict[str, Any]:
        """Register or recognize a project and perform initial incremental sync."""
        resolved = Path(root_path).expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise ValueError(f"Project root_path does not exist or is not a directory: {resolved}")

        name = project_name.strip() if project_name and project_name.strip() else resolved.name
        project_type = self.scanner.detect_project_type(resolved)
        project, created = self.project_repo.register_or_get(
            root_path=str(resolved),
            name=name,
            project_type=project_type,
        )

        sync_stats = self.indexer.sync_project(project["id"], resolved, force=False)
        self.project_repo.touch_updated(project["id"], project_type=project_type)
        git_info = self.git_analyzer.get_repo_info(resolved)

        return {
            "project_id": project["id"],
            "registration_status": "registered" if created else "existing",
            "indexing_status": "completed",
            "project_metadata": {
                "name": project["name"],
                "root_path": project["root_path"],
                "project_type": project_type,
                "git": git_info,
                "indexed_files": len(sync_stats.changed_files) + len(sync_stats.unchanged_files),
                "newly_indexed": len(sync_stats.changed_files),
                "unchanged_files": len(sync_stats.unchanged_files),
            },
        }

    def status(self, project_id: str) -> dict[str, Any]:
        """Return project memory and indexing status."""
        project = self.project_repo.get_by_id(project_id)
        if not project:
            raise ValueError(f"Unknown project_id: {project_id}")

        file_counts = self.file_repo.count_by_status(project_id)
        stale_memories = self.memory_repo.count_stale(project_id)
        active_sessions = self.session_repo.count_active_sessions(project_id)

        return {
            "project_id": project_id,
            "name": project["name"],
            "root_path": project["root_path"],
            "indexed_files": file_counts.get("indexed", 0),
            "pending_files": file_counts.get("pending", 0),
            "deleted_files": file_counts.get("deleted", 0),
            "stale_memories": stale_memories,
            "active_sessions": active_sessions,
            "last_sync": project["updated_at"],
        }

    def sync(self, project_id: str, force: bool = False, verification_mode: str = "full") -> dict[str, Any]:
        """Synchronize changed project files incrementally."""
        project = self.project_repo.get_by_id(project_id)
        if not project:
            raise ValueError(f"Unknown project_id: {project_id}")

        root = Path(project["root_path"])
        if not root.exists():
            raise ValueError(f"Project root_path no longer exists: {root}")

        stats = self.indexer.sync_project(project_id, root, force=force, verification_mode=verification_mode)
        self.project_repo.touch_updated(project_id)

        return {
            "project_id": project_id,
            "verification_mode": verification_mode,
            "changed_files": stats.changed_files,
            "unchanged_files": stats.unchanged_files,
            "removed_files": stats.removed_files,
            "updated_summaries": stats.updated_summaries,
            "stale_memories_marked": stats.stale_memories_marked,
            "synchronization_status": "completed",
        }
