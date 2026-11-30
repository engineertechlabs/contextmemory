"""Session lifecycle, universal agent registration, automatic initialization, and cross-agent handoff."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from context_memory.core.context_engine import ContextEngine
from context_memory.core.memory_manager import MemoryManager
from context_memory.core.project_manager import ProjectManager
from context_memory.integrations.agents.detector import AgentDetector
from context_memory.integrations.agents.registry import AgentAdapterRegistry
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


class SessionManager:
    """Coordinates agent registration, sessions, initialization, checkpoints, and cross-agent handoff."""

    def __init__(
        self,
        project_repo: ProjectRepository,
        session_repo: SessionRepository,
        memory_manager: MemoryManager,
        task_repo: TaskRepository | None = None,
        file_repo: FileRepository | None = None,
        projects: ProjectManager | None = None,
        context_engine: ContextEngine | None = None,
        adapter_registry: AgentAdapterRegistry | None = None,
    ) -> None:
        self.project_repo = project_repo
        self.session_repo = session_repo
        self.memory_manager = memory_manager
        self.task_repo = task_repo
        self.file_repo = file_repo
        self.projects = projects
        self.context_engine = context_engine
        self.adapter_registry = adapter_registry or AgentAdapterRegistry()
        self.detector = AgentDetector(self.adapter_registry)

    def register_agent(
        self,
        project_id: str,
        agent_name: str,
        client_id: str,
        agent_type: str | None = None,
        adapter_type: str | None = None,
        version: str = "1.0",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Idempotently register an agent against a project with declared adapter capabilities."""
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")

        if adapter_type:
            adapter = self.adapter_registry.get(adapter_type)
        else:
            adapter, _ = self.detector.detect_best()
        caps = adapter.get_capabilities()

        return self.session_repo.upsert_agent(
            name=agent_name.strip(),
            client_id=client_id.strip(),
            version=version,
            agent_type=agent_type or caps.agent_type,
            adapter_type=caps.adapter_type,
            project_id=project_id,
            capabilities=caps.to_dict(),
            metadata=metadata,
        )

    def start_session(
        self,
        project_id: str,
        task_title: str,
        agent_name: str = "generic-mcp-agent",
        client_id: str = "default-client",
        agent_version: str = "1.0",
        adapter_type: str = "generic_mcp",
    ) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        agent = self.register_agent(
            project_id=project_id,
            agent_name=agent_name,
            client_id=client_id,
            adapter_type=adapter_type,
            version=agent_version,
        )
        session = self.session_repo.create_session(project_id=project_id, task_title=task_title, agent_id=agent["id"])
        return {
            "session_id": session["id"],
            "project_id": project_id,
            "agent_id": agent["id"],
            "task_title": session["task_title"],
            "status": session["status"],
            "started_at": session["started_at"],
        }

    def initialize_session(
        self,
        root_path: str,
        task_description: str,
        agent_name: str = "generic-mcp-agent",
        client_id: str | None = None,
        adapter_type: str | None = None,
        version: str = "1.0",
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Unified Phase 3 session initialization returning budgeted, freshness-verified context."""
        if not self.projects or not self.context_engine:
            raise RuntimeError("SessionManager requires projects and context_engine for initialize_session")

        init_res = self.projects.initialize(root_path=root_path)
        pid = init_res["project_id"]
        project = self.project_repo.get_by_id(pid)
        assert project is not None

        if adapter_type:
            adapter = self.adapter_registry.get(adapter_type)
        else:
            adapter, _ = self.detector.detect_best(Path(project["root_path"]))
        caps = adapter.get_capabilities()

        resolved_client = client_id or f"{caps.adapter_type}:{agent_name}:{pid[:8]}"
        agent = self.register_agent(
            project_id=pid,
            agent_name=agent_name,
            client_id=resolved_client,
            agent_type=caps.agent_type,
            adapter_type=caps.adapter_type,
            version=version,
        )
        session = self.session_repo.create_session(
            project_id=pid,
            task_title=task_description.strip(),
            agent_id=agent["id"],
        )

        restored_cp = self.session_repo.get_latest_project_checkpoint(pid)
        unfinished_tasks: list[dict[str, Any]] = []
        if self.task_repo:
            unfinished_tasks = [
                t
                for t in self.task_repo.list_tasks(pid)
                if t["status"] in {"pending", "active", "paused"}
            ][:10]

        pkg = self.context_engine.retrieve(
            project_id=pid,
            task_description=task_description,
            context_budget=context_budget,
            session_id=session["id"],
        )

        fp_payload = json_fingerprint_input(pid, task_description, pkg)
        context_fp = hashlib.sha256(fp_payload.encode("utf-8")).hexdigest()[:16]
        reused = False
        if self.task_repo:
            _, reused = self.task_repo.record_context_package(
                project_id=pid,
                fingerprint=context_fp,
                task_description=task_description,
                estimated_tokens=pkg["estimated_token_count"],
                session_id=session["id"],
                agent_id=agent["id"],
                status="prepared",
            )

        return {
            "project": project,
            "agent": agent,
            "session": session,
            "restored_checkpoint": restored_cp,
            "architecture_context": pkg["architecture_context"],
            "constraints": pkg["constraints"],
            "related_decisions": pkg["related_decisions"],
            "unfinished_tasks": unfinished_tasks,
            "relevant_implementation": pkg["relevant_memories"],
            "relevant_file_summaries": pkg["relevant_file_summaries"],
            "source_references": pkg["source_references"],
            "estimated_token_count": pkg["estimated_token_count"],
            "context_fingerprint": context_fp,
            "context_package_reused": reused,
        }

    def checkpoint(
        self,
        session_id: str,
        task_summary: str,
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
        session = self.session_repo.get_session(session_id)
        if not session:
            raise ValueError(f"Unknown session_id: {session_id}")

        file_hashes: dict[str, str] = {}
        if self.file_repo:
            for rel in modified_files or []:
                frec = self.file_repo.get_by_relative_path(session["project_id"], rel)
                if frec:
                    file_hashes[rel] = frec["file_hash"]

        cp = self.session_repo.add_checkpoint(
            session_id=session_id,
            summary=task_summary.strip(),
            completed_work=completed_work,
            pending_work=pending_work,
            modified_files=modified_files,
            important_decisions=important_decisions,
            agent_id=session.get("agent_id"),
            task_objective=session.get("task_title", ""),
            checkpoint_status=checkpoint_status,
            implementation_state=implementation_state,
            problems_encountered=problems_encountered,
            unresolved_issues=unresolved_issues,
            next_actions=next_actions or pending_work,
            file_hashes=file_hashes,
        )
        assert cp is not None

        saved_decision_ids: list[str] = []
        refs = [{"relative_path": f} for f in (modified_files or [])]
        for decision in important_decisions or []:
            if decision.strip():
                mem = self.memory_manager.memory_repo.create(
                    project_id=session["project_id"],
                    category="Decisions",
                    title=f"Decision from session: {session['task_title'][:60]}",
                    content=decision.strip(),
                    source_references=refs,
                    importance=4,
                    source_type="session_checkpoint",
                    provenance_status="reported",
                )
                saved_decision_ids.append(mem["id"])

        return {
            "checkpoint_id": cp["id"],
            "session_id": session_id,
            "summary": cp["summary"],
            "completed_work": cp["completed_work"],
            "pending_work": cp["pending_work"],
            "modified_files": cp["modified_files"],
            "important_decisions": cp["important_decisions"],
            "saved_decision_memory_ids": saved_decision_ids,
            "created_at": cp["created_at"],
        }

    def resume(self, project_id: str, session_id: str | None = None) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")

        if session_id:
            session = self.session_repo.get_session(session_id)
            if not session or session["project_id"] != project_id:
                raise ValueError(f"Session {session_id} not found for project {project_id}")
        else:
            session = self.session_repo.get_latest_session(project_id)
            if not session:
                return {
                    "project_id": project_id,
                    "session": None,
                    "checkpoints": [],
                    "message": "No previous sessions found for this project.",
                }

        checkpoints = self.session_repo.get_checkpoints(session["id"])
        return {
            "project_id": project_id,
            "session": session,
            "checkpoints": checkpoints,
            "latest_checkpoint": checkpoints[0] if checkpoints else None,
        }

    def handoff(
        self,
        project_id: str,
        to_agent_name: str,
        to_client_id: str,
        from_session_id: str | None = None,
        task_description: str = "",
        adapter_type: str = "generic_mcp",
    ) -> dict[str, Any]:
        """Perform a cross-agent handoff distinguishing verified facts from reported progress."""
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")

        if from_session_id:
            src_session = self.session_repo.get_session(from_session_id)
            if not src_session or src_session["project_id"] != project_id:
                raise ValueError(f"Source session {from_session_id} not found for project {project_id}")
            cps = self.session_repo.get_checkpoints(from_session_id)
            latest_cp = cps[0] if cps else None
        else:
            latest_cp = self.session_repo.get_latest_project_checkpoint(project_id)
            src_session = (
                self.session_repo.get_session(latest_cp["session_id"])
                if latest_cp
                else self.session_repo.get_latest_session(project_id)
            )

        stale_files: list[str] = []
        if latest_cp and self.file_repo:
            for rel, old_hash in (latest_cp.get("file_hashes") or {}).items():
                frec = self.file_repo.get_by_relative_path(project_id, rel)
                if not frec or frec["status"] != "indexed" or frec["file_hash"] != old_hash:
                    stale_files.append(rel)

        target_agent = self.register_agent(
            project_id=project_id,
            agent_name=to_agent_name,
            client_id=to_client_id,
            adapter_type=adapter_type,
        )
        effective_task = task_description.strip() or (
            latest_cp.get("task_objective") if latest_cp else (src_session["task_title"] if src_session else "Continue work")
        )
        new_session = self.session_repo.create_session(
            project_id=project_id,
            task_title=effective_task,
            agent_id=target_agent["id"],
        )

        if self.task_repo:
            self.task_repo.record_handoff(
                project_id=project_id,
                from_session_id=src_session["id"] if src_session else None,
                to_session_id=new_session["id"],
                from_agent_id=src_session.get("agent_id") if src_session else None,
                to_agent_id=target_agent["id"],
                checkpoint_id=latest_cp["id"] if latest_cp else None,
            )

        unfinished_tasks = (
            [t for t in self.task_repo.list_tasks(project_id) if t["status"] in {"pending", "active", "paused"}]
            if self.task_repo
            else []
        )

        verified_facts = (
            self.context_engine.retrieve(project_id, effective_task, session_id=new_session["id"])
            if self.context_engine
            else {}
        )

        return {
            "project_id": project_id,
            "target_agent": target_agent,
            "new_session": new_session,
            "source_session_id": src_session["id"] if src_session else None,
            "agent_reported_progress": {
                "checkpoint": latest_cp,
                "checkpoint_is_stale": bool(stale_files),
                "stale_files": stale_files,
                "unfinished_tasks": unfinished_tasks,
                "verification_note": "Agent-reported checkpoint progress; verify against source files before editing.",
            },
            "verified_source_facts": {
                "architecture_context": verified_facts.get("architecture_context", []),
                "constraints": verified_facts.get("constraints", []),
                "related_decisions": verified_facts.get("related_decisions", []),
                "relevant_file_summaries": verified_facts.get("relevant_file_summaries", []),
                "source_references": verified_facts.get("source_references", []),
            },
        }

    def get_agent_activity(self, project_id: str, agent_id: str | None = None) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        agents = self.session_repo.list_agents(project_id)
        if agent_id:
            agents = [a for a in agents if a["id"] == agent_id]
        sessions = self.session_repo.list_sessions(project_id)
        if agent_id:
            sessions = [s for s in sessions if s.get("agent_id") == agent_id]
        tasks = self.task_repo.list_tasks(project_id) if self.task_repo else []
        if agent_id:
            tasks = [t for t in tasks if t.get("agent_id") == agent_id]
        return {
            "project_id": project_id,
            "agents": agents,
            "sessions": sessions,
            "tasks": tasks,
        }

    def complete(self, session_id: str) -> dict[str, Any]:
        session = self.session_repo.complete_session(session_id)
        if not session:
            raise ValueError(f"Unknown session_id: {session_id}")
        checkpoints = self.session_repo.get_checkpoints(session_id)
        return {
            "session_id": session["id"],
            "project_id": session["project_id"],
            "status": session["status"],
            "ended_at": session["ended_at"],
            "checkpoint_count": len(checkpoints),
        }


def json_fingerprint_input(project_id: str, task_description: str, pkg: dict[str, Any]) -> str:
    """Build deterministic string representing retrieved context package contents."""
    ids = [
        item.get("id") or item.get("file_id", "")
        for bucket in ("architecture_context", "constraints", "related_decisions", "relevant_memories", "relevant_file_summaries")
        for item in pkg.get(bucket, [])
    ]
    return f"{project_id}|{task_description.strip().lower()}|{'|'.join(sorted(ids))}"
