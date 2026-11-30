"""Typer CLI for managing Context Memory MCP locally."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import typer

from context_memory.app import ContextMemoryApp
from context_memory.server.mcp_server import create_mcp_server

app = typer.Typer(name="context-memory", help="Local-first persistent memory MCP CLI.")


def _resolve_project_id(cm_app: ContextMemoryApp, project_ref: str) -> str:
    """Accept either a project UUID or a filesystem root path."""
    by_id = cm_app.project_repo.get_by_id(project_ref)
    if by_id:
        return by_id["id"]
    resolved = str(Path(project_ref).expanduser().resolve())
    by_path = cm_app.project_repo.get_by_root_path(resolved)
    if by_path:
        return by_path["id"]
    raise typer.BadParameter(f"Project not found for '{project_ref}'. Run 'init' first.")


@app.command("init")
def init_project(
    root_path: Path = typer.Argument(..., help="Path to project root directory"),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="Optional project name"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Register or recognize a project and index its files."""
    cm = ContextMemoryApp.create(db_path=db_path)
    result = cm.projects.initialize(str(root_path), project_name=name)
    typer.echo(json.dumps(result, indent=2))


@app.command("status")
def project_status(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Show indexing and memory status for a project."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.projects.status(pid), indent=2))


@app.command("sync")
def project_sync(
    project: str = typer.Argument(..., help="Project ID or root path"),
    force: bool = typer.Option(False, "--force", "-f", help="Re-index all files regardless of hash"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Incrementally sync changed files in a project."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.projects.sync(pid, force=force), indent=2))


@app.command("watch")
def watch_project(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Watch a project directory for file changes and sync automatically."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    proj = cm.project_repo.get_by_id(pid)
    assert proj is not None
    cm.watcher.start()
    cm.watcher.watch_project(pid, Path(proj["root_path"]))
    typer.echo(f"Watching project {proj['name']} ({pid}) at {proj['root_path']}. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        typer.echo("\nStopping watcher...")
    finally:
        cm.shutdown()


@app.command("retrieve")
def retrieve_context(
    project: str = typer.Argument(..., help="Project ID or root path"),
    task: str = typer.Argument(..., help="Task description"),
    budget: Optional[int] = typer.Option(None, "--budget", "-b", help="Token budget"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Retrieve a budgeted context package for a task."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.context.retrieve(pid, task_description=task, context_budget=budget), indent=2))


@app.command("save-memory")
def save_memory(
    project: str = typer.Argument(..., help="Project ID or root path"),
    category: str = typer.Option(..., "--category", "-c", help="Memory category"),
    title: str = typer.Option(..., "--title", "-t", help="Memory title"),
    content: str = typer.Option(..., "--content", help="Memory content"),
    importance: int = typer.Option(3, "--importance", "-i", help="Importance 1-5"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Save a persistent memory entry for a project."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    res = cm.memories.save_memory(pid, category=category, title=title, content=content, importance=importance)
    typer.echo(json.dumps(res, indent=2))


@app.command("search")
def search_memories(
    project: str = typer.Argument(..., help="Project ID or root path"),
    query: str = typer.Argument(..., help="Search query"),
    category: Optional[str] = typer.Option(None, "--category", "-c", help="Optional category filter"),
    source_type: Optional[list[str]] = typer.Option(
        None, "--source-type", "-s", help="Filter by saved_memory, extracted_knowledge, or file_summary"
    ),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Unified search across saved memories, extracted knowledge, and indexed file summaries."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(
        json.dumps(
            cm.memories.search_memories(pid, query=query, category=category, source_types=source_type),
            indent=2,
        )
    )


@app.command("metrics")
def project_metrics(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Show context reuse and token efficiency metrics."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.metrics.get_summary(pid), indent=2))


@app.command("diagnostics")
def diagnostics(
    project: Optional[str] = typer.Argument(None, help="Optional project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Show database, watcher, and dirty-file queue diagnostics."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project) if project else None
    typer.echo(json.dumps(cm.metrics.get_diagnostics(pid), indent=2))


@app.command("list-projects")
def list_projects(
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """List all registered projects."""
    cm = ContextMemoryApp.create(db_path=db_path)
    typer.echo(json.dumps(cm.project_repo.list_all(), indent=2))


@app.command("session-init")
def session_init(
    root_path: Path = typer.Argument(..., help="Project root directory"),
    task: str = typer.Argument(..., help="Task description"),
    agent_name: str = typer.Option("terminal-agent", "--agent", "-a", help="Agent name"),
    adapter: str = typer.Option("terminal", "--adapter", help="Adapter type"),
    budget: Optional[int] = typer.Option(None, "--budget", "-b", help="Token budget"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Initialize project, agent session, and retrieve budgeted context."""
    cm = ContextMemoryApp.create(db_path=db_path)
    res = cm.sessions.initialize_session(
        root_path=str(root_path),
        task_description=task,
        agent_name=agent_name,
        adapter_type=adapter,
        context_budget=budget,
    )
    typer.echo(json.dumps(res, indent=2))


@app.command("task-start")
def cli_task_start(
    project: str = typer.Argument(..., help="Project ID or root path"),
    description: str = typer.Argument(..., help="Task description"),
    session_id: Optional[str] = typer.Option(None, "--session", "-s", help="Session ID"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Start tracking a development task."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.tasks.start(pid, description=description, session_id=session_id), indent=2))


@app.command("task-checkpoint")
def cli_task_checkpoint(
    task_id: str = typer.Argument(..., help="Task ID"),
    summary: str = typer.Argument(..., help="Progress summary"),
    completed: Optional[list[str]] = typer.Option(None, "--completed", help="Completed item"),
    pending: Optional[list[str]] = typer.Option(None, "--pending", help="Pending item"),
    modified_file: Optional[list[str]] = typer.Option(None, "--file", "-f", help="Modified file"),
    decision: Optional[list[str]] = typer.Option(None, "--decision", "-d", help="Decision made"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Create a structured checkpoint for a task."""
    cm = ContextMemoryApp.create(db_path=db_path)
    res = cm.tasks.checkpoint(
        task_id=task_id,
        summary=summary,
        completed_work=completed,
        pending_work=pending,
        modified_files=modified_file,
        important_decisions=decision,
    )
    typer.echo(json.dumps(res, indent=2))


@app.command("task-complete")
def cli_task_complete(
    task_id: str = typer.Argument(..., help="Task ID"),
    summary: str = typer.Option("", "--summary", "-s", help="Completion summary"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Mark a task completed."""
    cm = ContextMemoryApp.create(db_path=db_path)
    typer.echo(json.dumps(cm.tasks.complete(task_id=task_id, summary=summary), indent=2))


@app.command("session-handoff")
def cli_session_handoff(
    project: str = typer.Argument(..., help="Project ID or root path"),
    to_agent: str = typer.Option(..., "--to-agent", help="Target agent name"),
    to_client_id: str = typer.Option(..., "--to-client", help="Target client ID"),
    from_session: Optional[str] = typer.Option(None, "--from-session", help="Source session ID"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Hand off latest checkpoint and verified context to another agent."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    res = cm.sessions.handoff(
        project_id=pid,
        to_agent_name=to_agent,
        to_client_id=to_client_id,
        from_session_id=from_session,
        adapter_type="terminal",
    )
    typer.echo(json.dumps(res, indent=2))


@app.command("agents")
def cli_list_agents(
    project: Optional[str] = typer.Argument(None, help="Optional project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """List registered agents and adapter capabilities."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project) if project else None
    typer.echo(
        json.dumps(
            {
                "registered_agents": cm.session_repo.list_agents(pid),
                "available_adapters": cm.adapter_registry.list_capabilities(),
            },
            indent=2,
        )
    )


@app.command("serve")
def serve(
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Run the Context Memory MCP server over stdio."""
    mcp, cm = create_mcp_server(db_path=db_path)
    cm.start_background_services()
    try:
        mcp.run()
    finally:
        cm.shutdown()


@app.command("dashboard")
def run_dashboard(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host (localhost by default)"),
    port: int = typer.Option(8765, "--port", "-p", help="Bind port"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Launch the local Context Memory Project Intelligence Dashboard."""
    import uvicorn

    from context_memory.dashboard.app import create_dashboard_app

    asgi_app = create_dashboard_app(db_path=db_path)
    typer.echo(f"Context Memory Dashboard running at http://{host}:{port}")
    uvicorn.run(asgi_app, host=host, port=port, log_level="warning")


@app.command("integrate")
def integrate_workspace(
    root_path: Path = typer.Argument(..., help="Path to workspace root directory"),
    agent: str = typer.Option("antigravity", "--agent", "-a", help="Target: antigravity, claude_code, generic_mcp, terminal"),
    write_agents_md: bool = typer.Option(False, "--write-agents-md", help="Upsert context-first section into workspace AGENTS.md"),
    write_mcp_config: bool = typer.Option(False, "--write-mcp-config", help="Write workspace-scoped .agents/plugins/context-memory/mcp_config.json"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Generate or apply workspace-scoped agent integration without modifying global IDE config."""
    from context_memory.integrations.instructions import (
        build_antigravity_mcp_config,
        build_antigravity_plugin_manifest,
        generate_agent_instructions,
        upsert_agents_md,
    )

    ws = root_path.expanduser().resolve()
    instructions = generate_agent_instructions(agent)
    mcp_cfg = build_antigravity_mcp_config(project_root=ws, db_path=db_path)
    written: list[str] = []
    if write_agents_md:
        written.append(str(upsert_agents_md(ws, instructions)))
    if write_mcp_config:
        plugin_dir = ws / ".agents" / "plugins" / "context-memory"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = plugin_dir / "plugin.json"
        cfg_path = plugin_dir / "mcp_config.json"
        manifest_path.write_text(json.dumps(build_antigravity_plugin_manifest(), indent=2) + "\n", encoding="utf-8")
        cfg_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")
        written.extend([str(manifest_path), str(cfg_path)])
    typer.echo(
        json.dumps(
            {
                "workspace": str(ws),
                "agent": agent,
                "written_files": written,
                "mcp_config": mcp_cfg,
                "instructions_preview": instructions,
            },
            indent=2,
        )
    )


@app.command("verify-integration")
def verify_integration_cmd(
    root_path: Path = typer.Argument(..., help="Path to workspace root directory"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Verify Antigravity MCP configuration, AGENTS.md rules, and project indexing readiness."""
    from context_memory.integrations.instructions import verify_workspace_integration

    cm = ContextMemoryApp.create(db_path=db_path)
    result = verify_workspace_integration(root_path, cm_app=cm)
    typer.echo(json.dumps(result, indent=2))


@app.command("verify-agent-connection")
def verify_agent_connection_cmd(
    project_path: Path = typer.Argument(..., help="Path to workspace root directory"),
    agent: str = typer.Option("antigravity", "--agent", "-a", help="Agent target (e.g. antigravity)"),
    no_global: bool = typer.Option(False, "--no-global", help="Check workspace configs only"),
) -> None:
    """Verify real MCP server startup, tool discovery, and tool callability for an agent."""
    from context_memory.integrations.instructions import verify_agent_connection

    result = verify_agent_connection(project_path, agent_type=agent, include_global=not no_global)
    typer.echo(json.dumps(result, indent=2))


@app.command("verify-memory")
def verify_memory_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    memory_id: str = typer.Argument(..., help="Memory UUID to inspect"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Verify content hash integrity and per-source provenance for a stored memory."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    mem = cm.memory_repo.get_by_id(memory_id)
    if not mem or mem.get("project_id") != pid:
        raise typer.BadParameter(f"Memory '{memory_id}' not found in project '{pid}'.")
    typer.echo(
        json.dumps(
            {
                "memory_id": mem["id"],
                "project_id": mem["project_id"],
                "title": mem["title"],
                "category": mem["category"],
                "content_integrity": mem.get("content_integrity", "missing"),
                "content_hash": mem.get("content_hash", ""),
                "provenance_status": mem.get("provenance_status", "unverified"),
                "provenance_summary": mem.get("provenance_summary", {}),
                "source_verification": mem.get("source_verification", []),
                "freshness": mem.get("freshness", "current"),
            },
            indent=2,
        )
    )


@app.command("adoption-report")
def adoption_report_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    session_id: Optional[str] = typer.Option(None, "--session-id", help="Optional session ID filter"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Print per-session context-first agent adoption metrics."""
    from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(SearchAnalyticsRepository(cm.db).get_adoption_report(pid, session_id=session_id), indent=2))


@app.command("token-report")
def token_report_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Print separated estimated vs. actual token measurement metrics."""
    from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(SearchAnalyticsRepository(cm.db).get_token_measurement_report(pid), indent=2))


@app.command("memory-history")
def memory_history_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    memory_id: str = typer.Argument(..., help="Memory UUID"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """List sequential version history for a memory."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    versions = cm.memory_repo.list_versions(pid, memory_id)
    typer.echo(json.dumps({"project_id": pid, "memory_id": memory_id, "versions": versions}, indent=2))


@app.command("revalidate-memory")
def revalidate_memory_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    memory_id: str = typer.Argument(..., help="Memory UUID"),
    outcome: str = typer.Option("unresolved", "--outcome", "-o", help="confirmed|updated|superseded|archived|unresolved"),
    rationale: str = typer.Option("", "--rationale", "-r", help="Revalidation rationale"),
    updated_content: Optional[str] = typer.Option(None, "--content", help="New content when outcome=updated"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Explicitly revalidate a stale or unverified memory."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    res = cm.memory_repo.revalidate_memory(
        pid,
        memory_id,
        outcome=outcome,
        rationale=rationale,
        updated_content=updated_content,
    )
    typer.echo(json.dumps(res, indent=2))


@app.command("memory-conflicts")
def memory_conflicts_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Detect duplicate, contradictory, or conflicting memories in a project."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.memory_repo.detect_conflicts(pid), indent=2))


@app.command("memory-utility-report")
def memory_utility_report_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Print memory usefulness analytics report for a project."""
    from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository

    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(SearchAnalyticsRepository(cm.db).get_memory_usefulness_report(pid), indent=2))


@app.command("context-diagnostics")
def context_diagnostics_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    query: str = typer.Option("architecture overview", "--query", "-q", help="Diagnostic task query"),
    budget: Optional[int] = typer.Option(None, "--budget", "-b", help="Token budget override"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Inspect context assembly, budget utilization, truncation, and sufficiency diagnostics."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    pkg = cm.context.retrieve(pid, task_description=query, context_budget=budget, record_telemetry=False)
    typer.echo(
        json.dumps(
            {
                "project_id": pid,
                "query": query,
                "context_sufficiency": pkg.get("context_sufficiency"),
                "assembly_diagnostics": pkg.get("assembly_diagnostics"),
                "excluded_evidence": pkg.get("excluded_evidence"),
                "active_conflicts": pkg.get("active_conflicts"),
            },
            indent=2,
        )
    )


@app.command("retrieval-explain")
def retrieval_explain_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    query: str = typer.Argument(..., help="Query to classify and explain"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Explain query-intent classification and retrieval ranking strategy."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    pkg = cm.context.retrieve(pid, task_description=query, record_telemetry=False)
    typer.echo(
        json.dumps(
            {
                "project_id": pid,
                "query_plan": pkg.get("query_plan"),
                "context_sufficiency": pkg.get("context_sufficiency"),
                "grouped_duplicates": pkg.get("grouped_duplicates"),
            },
            indent=2,
        )
    )


@app.command("knowledge-health")
def knowledge_health_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Generate non-destructive knowledge lifecycle maintenance recommendations."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.memory_repo.get_knowledge_health_report(pid), indent=2))


@app.command("migrate-memory-hashes")
def migrate_memory_hashes_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    dry_run: bool = typer.Option(True, "--dry-run/--execute", help="Preview or execute legacy hash migration"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Inspect or migrate legacy memory content_hash records."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.memory_repo.migrate_legacy_hashes(pid, dry_run=dry_run), indent=2))


@app.command("cache-report")
def cache_report_cmd(
    project: str = typer.Argument(..., help="Project ID or root path"),
    db_path: Optional[Path] = typer.Option(None, "--db", help="Optional SQLite DB path override"),
) -> None:
    """Inspect prepared context package cache status."""
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = _resolve_project_id(cm, project)
    typer.echo(json.dumps(cm.intel_repo.get_cache_status(pid), indent=2))


if __name__ == "__main__":
    app()
