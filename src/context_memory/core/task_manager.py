"""Task lifecycle management and structured checkpointing."""

from __future__ import annotations

from typing import Any

from context_memory.core.memory_manager import MemoryManager
from context_memory.storage.database import utc_now_iso
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


VALID_TASK_STATUSES = {"pending", "active", "paused", "completed", "cancelled"}


class TaskManager:
    """Manages task states, structured checkpoints, and stale-checkpoint detection."""

    def __init__(
        self,
        project_repo: ProjectRepository,
        session_repo: SessionRepository,
        task_repo: TaskRepository,
        file_repo: FileRepository,
        memory_manager: MemoryManager,
    ) -> None:
        self.project_repo = project_repo
        self.session_repo = session_repo
        self.task_repo = task_repo
        self.file_repo = file_repo
        self.memory_manager = memory_manager

    def start(
        self,
        project_id: str,
        description: str,
        session_id: str | None = None,
        agent_id: str | None = None,
        related_files: list[str] | None = None,
    ) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        if session_id and not self.session_repo.get_session(session_id):
            raise ValueError(f"Unknown session_id: {session_id}")
        return self.task_repo.create_task(
            project_id=project_id,
            description=description.strip(),
            agent_id=agent_id,
            session_id=session_id,
            status="active",
            related_files=related_files,
        )

    def update(
        self,
        task_id: str,
        status: str | None = None,
        description: str | None = None,
        related_files: list[str] | None = None,
        decisions_made: list[str] | None = None,
    ) -> dict[str, Any]:
        if status is not None and status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{status}'. Allowed: {sorted(VALID_TASK_STATUSES)}")
        completed_at = utc_now_iso() if status == "completed" else None
        updated = self.task_repo.update_task(
            task_id=task_id,
            status=status,
            description=description.strip() if description else None,
            related_files=related_files,
            decisions_made=decisions_made,
            completed_at=completed_at,
        )
        if not updated:
            raise ValueError(f"Unknown task_id: {task_id}")
        return updated

    def checkpoint(
        self,
        task_id: str,
        summary: str,
        completed_work: list[str] | None = None,
        pending_work: list[str] | None = None,
        modified_files: list[str] | None = None,
        important_decisions: list[str] | None = None,
        problems_encountered: list[str] | None = None,
        unresolved_issues: list[str] | None = None,
        next_actions: list[str] | None = None,
        implementation_state: str = "",
        checkpoint_status: str = "paused",
    ) -> dict[str, Any]:
        task = self.task_repo.get_task(task_id)
        if not task:
            raise ValueError(f"Unknown task_id: {task_id}")
        session_id = task.get("session_id")
        if not session_id:
            raise ValueError(f"Task {task_id} has no associated session_id")

        project_id = task["project_id"]
        mod_files = modified_files if modified_files is not None else task["related_files"]
        file_hashes: dict[str, str] = {}
        source_refs: list[dict[str, str]] = []
        for rel in mod_files:
            frec = self.file_repo.get_by_relative_path(project_id, rel)
            if frec:
                file_hashes[rel] = frec["file_hash"]
                source_refs.append({"relative_path": rel, "source_hash": frec["file_hash"]})
            else:
                source_refs.append({"relative_path": rel})

        cp = self.session_repo.add_checkpoint(
            session_id=session_id,
            summary=summary.strip(),
            completed_work=completed_work,
            pending_work=pending_work or next_actions,
            modified_files=mod_files,
            important_decisions=important_decisions,
            task_id=task_id,
            agent_id=task.get("agent_id"),
            task_objective=task["description"],
            checkpoint_status=checkpoint_status,
            implementation_state=implementation_state,
            problems_encountered=problems_encountered,
            unresolved_issues=unresolved_issues,
            next_actions=next_actions or pending_work,
            source_references=source_refs,
            file_hashes=file_hashes,
        )
        assert cp is not None

        saved_decision_ids: list[str] = []
        conflict_warnings: list[dict[str, Any]] = []
        for dec in important_decisions or []:
            if not dec.strip():
                continue
            existing_decs = self.memory_manager.memory_repo.list_by_project(project_id, category="Decisions")
            for ex in existing_decs:
                if ex["freshness"] == "current" and ex["content"].strip().lower() != dec.strip().lower():
                    if any(w in ex["content"].lower() for w in dec.lower().split()[:4] if len(w) > 4):
                        conflict_warnings.append(
                            {
                                "existing_memory_id": ex["id"],
                                "existing_title": ex["title"],
                                "existing_content": ex["content"],
                                "new_decision": dec.strip(),
                            }
                        )
                        break

            mem = self.memory_manager.memory_repo.create(
                project_id=project_id,
                category="Decisions",
                title=f"Decision ({task['description'][:50]})",
                content=dec.strip(),
                source_type="session_checkpoint",
                confidence=0.8,
                importance=4,
                source_references=source_refs,
                provenance_status="reported",
            )
            saved_decision_ids.append(mem["id"])

        new_task_status = "paused" if checkpoint_status == "paused" else task["status"]
        merged_decisions = list(dict.fromkeys([*task["decisions_made"], *(important_decisions or [])]))
        self.task_repo.update_task(
            task_id=task_id,
            status=new_task_status,
            related_files=list(dict.fromkeys([*task["related_files"], *mod_files])),
            decisions_made=merged_decisions,
            append_checkpoint_id=cp["id"],
        )

        return {
            "checkpoint": cp,
            "task_id": task_id,
            "saved_decision_memory_ids": saved_decision_ids,
            "conflict_warnings": conflict_warnings,
        }

    def complete(
        self,
        task_id: str,
        summary: str = "",
        completed_work: list[str] | None = None,
        modified_files: list[str] | None = None,
    ) -> dict[str, Any]:
        task = self.task_repo.get_task(task_id)
        if not task:
            raise ValueError(f"Unknown task_id: {task_id}")
        if summary and task.get("session_id"):
            self.checkpoint(
                task_id=task_id,
                summary=summary,
                completed_work=completed_work,
                modified_files=modified_files,
                checkpoint_status="completed",
            )
        updated = self.task_repo.update_task(
            task_id=task_id,
            status="completed",
            completed_at=utc_now_iso(),
        )
        assert updated is not None
        return updated

    def cancel(self, task_id: str, reason: str = "") -> dict[str, Any]:
        task = self.task_repo.get_task(task_id)
        if not task:
            raise ValueError(f"Unknown task_id: {task_id}")
        updated = self.task_repo.update_task(task_id=task_id, status="cancelled")
        assert updated is not None
        if reason:
            updated["cancellation_reason"] = reason
        return updated

    def resume(self, task_id: str) -> dict[str, Any]:
        task = self.task_repo.get_task(task_id)
        if not task:
            raise ValueError(f"Unknown task_id: {task_id}")
        resumed = self.task_repo.update_task(task_id=task_id, status="active")
        assert resumed is not None

        checkpoints = self.session_repo.get_checkpoints(task["session_id"]) if task.get("session_id") else []
        task_cps = [cp for cp in checkpoints if cp.get("task_id") == task_id] or checkpoints
        latest = task_cps[0] if task_cps else None
        staleness = self.check_checkpoint_staleness(task["project_id"], latest) if latest else {"is_stale": False, "stale_files": []}

        return {
            "task": resumed,
            "latest_checkpoint": latest,
            "checkpoint_staleness": staleness,
        }

    def check_checkpoint_staleness(self, project_id: str, checkpoint: dict[str, Any] | None) -> dict[str, Any]:
        """Verify whether files recorded in a checkpoint have changed since it was created."""
        if not checkpoint:
            return {"is_stale": False, "stale_files": []}
        recorded = checkpoint.get("file_hashes") or {}
        stale_files: list[str] = []
        for rel_path, old_hash in recorded.items():
            frec = self.file_repo.get_by_relative_path(project_id, rel_path)
            if not frec or frec["status"] != "indexed" or frec["file_hash"] != old_hash:
                stale_files.append(rel_path)
        return {"is_stale": bool(stale_files), "stale_files": stale_files}
