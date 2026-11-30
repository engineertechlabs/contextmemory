"""Automatic memory lifecycle hooks with quality filtering and provenance tracking."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from context_memory.core.context_engine import ContextEngine
from context_memory.core.memory_manager import MemoryManager
from context_memory.core.project_manager import ProjectManager
from context_memory.core.session_manager import SessionManager
from context_memory.storage.repositories.dirty_files import DirtyFileRepository

ALLOWED_AUTO_CATEGORIES = {"Architecture", "Decisions", "Conventions", "Constraints", "Errors"}


class LifecycleManager:
    """Handles automatic agent lifecycle events while filtering low-signal noise."""

    def __init__(
        self,
        projects: ProjectManager,
        sessions: SessionManager,
        memories: MemoryManager,
        context: ContextEngine,
        dirty_repo: DirtyFileRepository,
    ) -> None:
        self.projects = projects
        self.sessions = sessions
        self.memories = memories
        self.context = context
        self.dirty_repo = dirty_repo

    def on_session_start(
        self,
        root_path: str,
        task_title: str,
        agent_name: str = "generic-mcp-agent",
        client_id: str = "default-client",
    ) -> dict[str, Any]:
        init_res = self.projects.initialize(root_path=root_path)
        pid = init_res["project_id"]
        sess = self.sessions.start_session(
            project_id=pid,
            task_title=task_title,
            agent_name=agent_name,
            client_id=client_id,
        )
        return {"project": init_res, "session": sess}

    def on_task_start(
        self,
        project_id: str,
        task_description: str,
        context_budget: int | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        return self.context.retrieve(
            project_id=project_id,
            task_description=task_description,
            context_budget=context_budget,
            session_id=session_id,
        )

    def on_file_change(self, project_id: str, relative_path: str, event_type: str = "modified") -> dict[str, Any]:
        clean_rel = Path(relative_path).as_posix()
        return self.dirty_repo.enqueue(project_id=project_id, relative_path=clean_rel, event_type=event_type)

    def on_task_complete(
        self,
        session_id: str,
        task_summary: str,
        completed_work: list[str] | None = None,
        pending_work: list[str] | None = None,
        modified_files: list[str] | None = None,
        candidate_memories: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Create a checkpoint and persist only high-signal, provenance-tagged memories."""
        session = self.sessions.session_repo.get_session(session_id)
        if not session:
            raise ValueError(f"Unknown session_id: {session_id}")

        cp = self.sessions.checkpoint(
            session_id=session_id,
            task_summary=task_summary,
            completed_work=completed_work,
            pending_work=pending_work,
            modified_files=modified_files,
        )

        persisted_ids: list[str] = []
        skipped_count = 0
        for item in candidate_memories or []:
            category = str(item.get("category", "")).strip()
            title = str(item.get("title", "")).strip()
            content = str(item.get("content", "")).strip()
            verified = bool(item.get("verified", False))

            if category not in ALLOWED_AUTO_CATEGORIES or len(content) < 15 or not title:
                skipped_count += 1
                continue

            mem = self.memories.memory_repo.create(
                project_id=session["project_id"],
                category=category,
                title=title,
                content=content,
                source_type="lifecycle_hook",
                confidence=0.9 if verified else 0.65,
                importance=int(item.get("importance", 3)),
                source_references=item.get("source_references")
                or [{"relative_path": f} for f in (modified_files or [])],
                provenance_status="verified" if verified else "inferred",
            )
            persisted_ids.append(mem["id"])

        return {
            "checkpoint": cp,
            "persisted_memory_ids": persisted_ids,
            "skipped_low_signal": skipped_count,
        }

    def on_session_end(self, session_id: str) -> dict[str, Any]:
        return self.sessions.complete(session_id)
