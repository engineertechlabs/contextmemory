"""MCP Gateway exposing Context Memory tools and resources via MCPServer."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from context_memory.app import ContextMemoryApp


def _configure_stderr_logging() -> None:
    """Ensure all diagnostic logs go to stderr so stdout stays strictly for MCP JSON-RPC."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)


def create_mcp_server(db_path: Path | None = None) -> tuple[MCPServer, ContextMemoryApp]:
    """Create and configure the Context Memory MCP server."""
    _configure_stderr_logging()
    app = ContextMemoryApp.create(db_path=db_path)
    mcp = MCPServer("context-memory-mcp")

    # ------------------------------------------------------------------
    # 5.1 Project Tools
    # ------------------------------------------------------------------

    @mcp.tool()
    def project_initialize(root_path: str, project_name: str | None = None) -> dict[str, Any]:
        """Register or recognize a development project and run incremental indexing."""
        result = app.projects.initialize(root_path=root_path, project_name=project_name)
        if app.settings.watcher_enabled and app.watcher.is_running:
            app.watcher.watch_project(result["project_id"], Path(result["project_metadata"]["root_path"]))
        return result

    @mcp.tool()
    def project_status(project_id: str) -> dict[str, Any]:
        """Return project memory, indexing status, stale memories, and active sessions."""
        return app.projects.status(project_id=project_id)

    @mcp.tool()
    def project_sync(project_id: str, force: bool = False) -> dict[str, Any]:
        """Synchronize changed project files incrementally."""
        return app.projects.sync(project_id=project_id, force=force)

    @mcp.tool()
    def project_diagnostics(project_id: str | None = None) -> dict[str, Any]:
        """Return runtime diagnostics for database, file watcher, and dirty-file queue."""
        return app.metrics.get_diagnostics(project_id=project_id)

    # ------------------------------------------------------------------
    # 5.2 Context Tools
    # ------------------------------------------------------------------

    @mcp.tool()
    def context_retrieve(
        project_id: str,
        task_description: str,
        context_budget: int | None = None,
        include_categories: list[str] | None = None,
        session_id: str | None = None,
        actual_agent_input_tokens: int | None = None,
        source_tokens_read: int | None = None,
    ) -> dict[str, Any]:
        """Retrieve relevant, freshness-verified, budgeted knowledge for the current task."""
        return app.context.retrieve(
            project_id=project_id,
            task_description=task_description,
            context_budget=context_budget,
            include_categories=include_categories,
            session_id=session_id,
            actual_agent_input_tokens=actual_agent_input_tokens,
            source_tokens_read=source_tokens_read,
        )

    @mcp.tool()
    def context_explain(memory_id: str) -> dict[str, Any]:
        """Explain why a particular memory entry was retrieved, with sources and freshness."""
        return app.context.explain(memory_id=memory_id)

    # ------------------------------------------------------------------
    # 5.3 Memory Tools
    # ------------------------------------------------------------------

    @mcp.tool()
    def memory_save(
        project_id: str,
        category: str,
        title: str,
        content: str,
        source_references: list[dict[str, str]] | None = None,
        importance: int = 3,
    ) -> dict[str, Any]:
        """Persist new development knowledge (Architecture, Decisions, Conventions, etc.)."""
        return app.memories.save_memory(
            project_id=project_id,
            category=category,
            title=title,
            content=content,
            source_references=source_references,
            importance=importance,
        )

    @mcp.tool()
    def memory_search(
        project_id: str,
        query: str,
        category: str | None = None,
        source_types: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Search existing project knowledge across saved memories, extracted knowledge, and file summaries."""
        return app.memories.search_memories(
            project_id=project_id,
            query=query,
            category=category,
            source_types=source_types,
        )

    @mcp.tool()
    def memory_update(
        memory_id: str,
        updated_content: str | None = None,
        update_reason: str = "",
        project_id: str | None = None,
        title: str | None = None,
        category: str | None = None,
        source_references: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Update existing knowledge, recalculate content_hash, and resync FTS5."""
        return app.memories.update_memory(
            memory_id=memory_id,
            updated_content=updated_content,
            update_reason=update_reason,
            project_id=project_id,
            title=title,
            category=category,
            source_references=source_references,
        )

    @mcp.tool()
    def memory_verify(project_id: str, memory_id: str) -> dict[str, Any]:
        """Verify canonical content hash and per-source provenance for a project memory."""
        mem = app.memory_repo.get_by_id(memory_id)
        if not mem or mem.get("project_id") != project_id:
            raise ValueError(f"Unknown memory_id '{memory_id}' in project '{project_id}'")
        return {
            "memory_id": mem["id"],
            "project_id": mem["project_id"],
            "category": mem["category"],
            "title": mem["title"],
            "content_integrity": mem.get("content_integrity", "missing"),
            "content_hash": mem.get("content_hash", ""),
            "provenance_status": mem.get("provenance_status", "unverified"),
            "provenance_summary": mem.get("provenance_summary", {}),
            "source_verification": mem.get("source_verification", []),
            "freshness": mem.get("freshness", "current"),
        }

    @mcp.tool()
    def memory_delete(project_id: str, memory_id: str) -> dict[str, Any]:
        """Delete an explicit memory scoped to project_id, cleaning FTS5 and cascading relations."""
        deleted = app.memories.delete_memory(project_id, memory_id)
        return {"project_id": project_id, "memory_id": memory_id, "deleted": deleted}

    @mcp.tool()
    def memory_feedback(
        memory_id: str,
        feedback_type: str,
        explanation: str = "",
    ) -> dict[str, Any]:
        """Record agent feedback (useful, irrelevant, outdated, incorrect, conflicting)."""
        return app.memories.record_feedback(
            memory_id=memory_id,
            feedback_type=feedback_type,
            explanation=explanation,
        )

    # ------------------------------------------------------------------
    # 5.4 Session Tools
    # ------------------------------------------------------------------

    @mcp.tool()
    def session_start(
        project_id: str,
        task_title: str,
        agent_name: str = "generic-mcp-agent",
        client_id: str = "default-client",
    ) -> dict[str, Any]:
        """Create a new agent development session for a project."""
        return app.sessions.start_session(
            project_id=project_id,
            task_title=task_title,
            agent_name=agent_name,
            client_id=client_id,
        )

    @mcp.tool()
    def session_checkpoint(
        session_id: str,
        task_summary: str,
        completed_work: list[str] | None = None,
        pending_work: list[str] | None = None,
        modified_files: list[str] | None = None,
        important_decisions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Store current development progress and persist important decisions."""
        return app.sessions.checkpoint(
            session_id=session_id,
            task_summary=task_summary,
            completed_work=completed_work,
            pending_work=pending_work,
            modified_files=modified_files,
            important_decisions=important_decisions,
        )

    @mcp.tool()
    def session_resume(project_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Restore previous development context and checkpoints for a project."""
        return app.sessions.resume(project_id=project_id, session_id=session_id)

    @mcp.tool()
    def session_complete(session_id: str) -> dict[str, Any]:
        """Mark a development session as completed while preserving its knowledge."""
        return app.sessions.complete(session_id=session_id)

    # ------------------------------------------------------------------
    # 5.5 Universal Agent & Task Lifecycle Tools (Milestone 5)
    # ------------------------------------------------------------------

    @mcp.tool()
    def agent_register(
        project_id: str,
        agent_name: str,
        client_id: str,
        agent_type: str | None = None,
        adapter_type: str | None = None,
        version: str = "1.0",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Idempotently register an AI agent against a project with adapter capabilities."""
        return app.sessions.register_agent(
            project_id=project_id,
            agent_name=agent_name,
            client_id=client_id,
            agent_type=agent_type,
            adapter_type=adapter_type,
            version=version,
            metadata=metadata,
        )

    @mcp.tool()
    def agent_capabilities(adapter_type: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
        """Return declared capabilities for a specific adapter or all universal agent adapters."""
        if adapter_type:
            return app.adapter_registry.get(adapter_type).get_capabilities().to_dict()
        return app.adapter_registry.list_capabilities()

    @mcp.tool()
    def session_initialize(
        root_path: str,
        task_description: str,
        agent_name: str = "generic-mcp-agent",
        client_id: str | None = None,
        adapter_type: str | None = None,
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Initialize project, agent, session, checkpoint restoration, and budgeted context."""
        return app.sessions.initialize_session(
            root_path=root_path,
            task_description=task_description,
            agent_name=agent_name,
            client_id=client_id,
            adapter_type=adapter_type,
            context_budget=context_budget,
        )

    @mcp.tool()
    def session_restore(project_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Restore a previous session and its checkpoints for a project."""
        return app.sessions.resume(project_id=project_id, session_id=session_id)

    @mcp.tool()
    def task_start(
        project_id: str,
        description: str,
        session_id: str | None = None,
        agent_id: str | None = None,
        related_files: list[str] | None = None,
    ) -> dict[str, Any]:
        """Start tracking a development task within a project session."""
        return app.tasks.start(
            project_id=project_id,
            description=description,
            session_id=session_id,
            agent_id=agent_id,
            related_files=related_files,
        )

    @mcp.tool()
    def task_update(
        task_id: str,
        status: str | None = None,
        description: str | None = None,
        related_files: list[str] | None = None,
        decisions_made: list[str] | None = None,
    ) -> dict[str, Any]:
        """Update task status, description, related files, or decisions."""
        return app.tasks.update(
            task_id=task_id,
            status=status,
            description=description,
            related_files=related_files,
            decisions_made=decisions_made,
        )

    @mcp.tool()
    def task_checkpoint(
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
        """Create a structured, source-tracked checkpoint for a task."""
        return app.tasks.checkpoint(
            task_id=task_id,
            summary=summary,
            completed_work=completed_work,
            pending_work=pending_work,
            modified_files=modified_files,
            important_decisions=important_decisions,
            problems_encountered=problems_encountered,
            unresolved_issues=unresolved_issues,
            next_actions=next_actions,
            implementation_state=implementation_state,
            checkpoint_status=checkpoint_status,
        )

    @mcp.tool()
    def task_complete(
        task_id: str,
        summary: str = "",
        completed_work: list[str] | None = None,
        modified_files: list[str] | None = None,
    ) -> dict[str, Any]:
        """Mark a task completed and optionally record a final checkpoint."""
        return app.tasks.complete(
            task_id=task_id,
            summary=summary,
            completed_work=completed_work,
            modified_files=modified_files,
        )

    @mcp.tool()
    def task_cancel(task_id: str, reason: str = "") -> dict[str, Any]:
        """Cancel a tracked development task."""
        return app.tasks.cancel(task_id=task_id, reason=reason)

    @mcp.tool()
    def task_resume(task_id: str) -> dict[str, Any]:
        """Resume a paused/pending task and check checkpoint freshness against files."""
        return app.tasks.resume(task_id=task_id)

    @mcp.tool()
    def session_handoff(
        project_id: str,
        to_agent_name: str,
        to_client_id: str,
        from_session_id: str | None = None,
        task_description: str = "",
        adapter_type: str = "generic_mcp",
    ) -> dict[str, Any]:
        """Hand off project context and latest checkpoint from one agent to another."""
        return app.sessions.handoff(
            project_id=project_id,
            to_agent_name=to_agent_name,
            to_client_id=to_client_id,
            from_session_id=from_session_id,
            task_description=task_description,
            adapter_type=adapter_type,
        )

    @mcp.tool()
    def agent_activity(project_id: str, agent_id: str | None = None) -> dict[str, Any]:
        """Inspect registered agents, sessions, and tasks for a project."""
        return app.sessions.get_agent_activity(project_id=project_id, agent_id=agent_id)

    # ------------------------------------------------------------------
    # 5.6 Autonomous Project Intelligence Tools (Milestone 6)
    # ------------------------------------------------------------------

    @mcp.tool()
    def project_timeline(
        project_id: str,
        limit: int = 50,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return persistent project development timeline events."""
        return app.intel_repo.list_timeline(project_id=project_id, event_type=event_type, limit=limit)

    @mcp.tool()
    def project_changes(project_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Return structured source change events with symbol diffs and affected components."""
        return app.intel_repo.list_change_events(project_id=project_id, limit=limit)

    @mcp.tool()
    def dependency_graph(project_id: str, relative_path: str | None = None) -> dict[str, Any]:
        """Return the incremental dependency graph for a project or specific file."""
        return app.intel_repo.get_dependency_graph(project_id=project_id, relative_path=relative_path)

    @mcp.tool()
    def knowledge_invalidation_status(project_id: str) -> dict[str, Any]:
        """Return memory freshness counts and recent change-driven invalidation events."""
        return app.invalidation.get_invalidation_status(project_id=project_id)

    @mcp.tool()
    def project_consistency_check(project_id: str) -> dict[str, Any]:
        """Detect broken dependencies, stale checkpoints, documentation drift, and decision conflicts."""
        return app.consistency.run_consistency_check(project_id=project_id)

    @mcp.tool()
    def project_health(project_id: str) -> dict[str, Any]:
        """Return transparent project health diagnostics and detailed warning evidence."""
        return app.consistency.get_project_health(project_id=project_id)

    @mcp.tool()
    def file_history(project_id: str, relative_path: str) -> dict[str, Any]:
        """Return change events and timeline history for a specific project file."""
        return {
            "project_id": project_id,
            "relative_path": relative_path,
            "changes": app.intel_repo.list_change_events(project_id=project_id, relative_path=relative_path),
            "timeline": app.intel_repo.list_timeline(project_id=project_id, relative_path=relative_path),
        }

    @mcp.tool()
    def decision_history(project_id: str) -> list[dict[str, Any]]:
        """Return all historical and current architectural decisions for a project."""
        return app.memory_repo.list_by_project(project_id=project_id, category="Decisions")

    @mcp.tool()
    def context_prepare(
        project_id: str,
        task_description: str,
        session_id: str | None = None,
        agent_id: str | None = None,
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Proactively prepare and cache a dependency-fingerprinted context package."""
        return app.context.prepare_context(
            project_id=project_id,
            task_description=task_description,
            intel_repo=app.intel_repo,
            session_id=session_id,
            agent_id=agent_id,
            context_budget=context_budget,
        )

    @mcp.tool()
    def context_cache_status(project_id: str) -> dict[str, Any]:
        """Return prepared context package cache counts (valid vs invalidated)."""
        return app.intel_repo.get_cache_status(project_id=project_id)

    @mcp.tool()
    def context_bootstrap(
        root_path_or_project_id: str,
        task_description: str,
        agent_name: str = "antigravity-agent",
        client_id: str = "default-client",
        adapter_type: str = "antigravity",
        session_id: str | None = None,
        context_budget: int | None = None,
    ) -> dict[str, Any]:
        """Single-call agent bootstrap: identify project & agent, init/restore session, prepare bounded context, and assess sufficiency."""
        proj = app.project_repo.get_by_id(root_path_or_project_id)
        if proj:
            pid = proj["id"]
            root_path = proj["root_path"]
        else:
            root_path = str(Path(root_path_or_project_id).expanduser().resolve())
            proj = app.project_repo.get_by_root_path(root_path)
            pid = proj["id"] if proj else app.projects.initialize(root_path)["project_id"]

        if session_id:
            resumed = app.sessions.resume(project_id=pid, session_id=session_id)
            sid = session_id
            aid = (resumed.get("session") or {}).get("agent_id")
            latest_cp = resumed.get("latest_checkpoint")
            restored = True
        else:
            init_sess = app.sessions.initialize_session(
                root_path=root_path,
                task_description=task_description,
                agent_name=agent_name,
                client_id=client_id,
                adapter_type=adapter_type,
                context_budget=context_budget,
            )
            sid = init_sess.get("session_id") or (init_sess.get("session") or {}).get("id")
            aid = init_sess.get("agent_id") or (init_sess.get("agent") or {}).get("id")
            latest_cp = init_sess.get("latest_checkpoint")
            restored = bool(init_sess.get("restored", False))

        pkg = app.context.prepare_context(
            project_id=pid,
            task_description=task_description,
            intel_repo=app.intel_repo,
            session_id=sid,
            agent_id=aid,
            context_budget=context_budget,
        )
        suf = pkg.get("context_sufficiency", {})
        return {
            "project_id": pid,
            "agent_id": aid,
            "session_id": sid,
            "restored": restored,
            "latest_checkpoint": latest_cp,
            "context_sufficiency": suf,
            "missing_evidence": suf.get("missing_evidence", []),
            "relevant_source_references": [
                f.get("relative_path")
                for f in pkg.get("relevant_file_summaries", [])
                if f.get("relative_path")
            ],
            "context_package": pkg,
        }

    @mcp.tool()
    def exploration_record(
        project_id: str,
        event_kind: str,
        source_kind: str = "agent_reported",
        session_id: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
        target_path: str | None = None,
        sufficiency_status: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record agent-reported or MCP-reported exploration telemetry (file inspections, scans, completions)."""
        from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

        repo = SearchAnalyticsRepository(app.db)
        return repo.record_exploration_event(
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

    @mcp.tool()
    def adoption_report(project_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Return per-session context-first agent adoption assessment and evidence breakdown."""
        from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return SearchAnalyticsRepository(app.db).get_adoption_report(project_id, session_id=session_id)

    @mcp.tool()
    def token_report(project_id: str) -> dict[str, Any]:
        """Return separated estimated vs. actual token consumption and reduction metrics."""
        from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return SearchAnalyticsRepository(app.db).get_token_measurement_report(project_id)

    @mcp.tool()
    def memory_history(project_id: str, memory_id: str) -> dict[str, Any]:
        """List all recorded versions of a project memory."""
        versions = app.memory_repo.list_versions(project_id, memory_id)
        return {"project_id": project_id, "memory_id": memory_id, "version_count": len(versions), "versions": versions}

    @mcp.tool()
    def memory_revalidate(
        project_id: str,
        memory_id: str,
        outcome: str,
        rationale: str = "",
        actor: str = "agent",
        updated_content: str | None = None,
        superseding_memory_id: str | None = None,
    ) -> dict[str, Any]:
        """Explicitly revalidate a stale or unverified memory (confirmed, updated, superseded, archived, unresolved)."""
        return app.memory_repo.revalidate_memory(
            project_id,
            memory_id,
            outcome=outcome,
            rationale=rationale,
            actor=actor,
            updated_content=updated_content,
            superseding_memory_id=superseding_memory_id,
        )

    @mcp.tool()
    def memory_supersede(
        project_id: str,
        old_memory_id: str,
        new_memory_id: str,
        rationale: str = "",
    ) -> dict[str, Any]:
        """Explicitly mark old_memory_id as superseded by new_memory_id within project_id."""
        return app.memory_repo.supersede_memory(project_id, old_memory_id, new_memory_id, rationale=rationale)

    @mcp.tool()
    def memory_conflicts(project_id: str) -> dict[str, Any]:
        """Detect exact duplicates, direct contradictions, and semantically similar memories."""
        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return app.memory_repo.detect_conflicts(project_id)

    @mcp.tool()
    def memory_resolve_conflict(
        project_id: str,
        memory_a_id: str,
        memory_b_id: str,
        resolution: str,
        winning_memory_id: str | None = None,
        rationale: str = "",
    ) -> dict[str, Any]:
        """Resolve a conflict between two memories (confirm_both, supersede, archive_one, leave_unresolved)."""
        return app.memory_repo.resolve_memory_conflict(
            project_id,
            memory_a_id,
            memory_b_id,
            resolution=resolution,
            winning_memory_id=winning_memory_id,
            rationale=rationale,
        )

    @mcp.tool()
    def memory_utility_report(project_id: str) -> dict[str, Any]:
        """Return memory usefulness analytics across sessions and retrievals."""
        from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return SearchAnalyticsRepository(app.db).get_memory_usefulness_report(project_id)

    @mcp.tool()
    def migrate_memory_hashes(project_id: str, dry_run: bool = True) -> dict[str, Any]:
        """Inspect or migrate legacy content_hash records transactionally with audit logging."""
        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return app.memory_repo.migrate_legacy_hashes(project_id, dry_run=dry_run)

    @mcp.tool()
    def knowledge_health(project_id: str) -> dict[str, Any]:
        """Return non-destructive knowledge lifecycle maintenance recommendations."""
        if not app.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return app.memory_repo.get_knowledge_health_report(project_id)

    # ------------------------------------------------------------------
    # MCP Resources
    # ------------------------------------------------------------------

    @mcp.resource("context://projects")
    def list_projects_resource() -> str:
        """List all registered projects in JSON format."""
        return json.dumps(app.project_repo.list_all(), indent=2)

    @mcp.resource("context://project/{project_id}/status")
    def project_status_resource(project_id: str) -> str:
        """Return project status in JSON format."""
        return json.dumps(app.projects.status(project_id), indent=2)

    return mcp, app


def main() -> None:
    """Entry point for running the MCP stdio server."""
    import os

    db_env = os.environ.get("CONTEXT_MEMORY_DB_PATH")
    mcp, app = create_mcp_server(db_path=Path(db_env) if db_env else None)
    app.start_background_services()
    try:
        mcp.run()
    finally:
        app.shutdown()


if __name__ == "__main__":
    main()
