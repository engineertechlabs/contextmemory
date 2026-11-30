"""Integration tests for cross-session workflow, MCP server tools, and CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from typer.testing import CliRunner

from context_memory.integrations.cli import app as cli_app
from context_memory.server.mcp_server import create_mcp_server


def test_cross_session_mvp_workflow_and_mcp_tools(tmp_path: Path) -> None:
    proj = tmp_path / "mvp_repo"
    proj.mkdir()
    (proj / "pyproject.toml").write_text('[project]\nname = "mvp"\n', encoding="utf-8")
    (proj / "service.py").write_text(
        '"""Core service."""\nclass OrderService:\n    def create_order(self):\n        return "ok"\n',
        encoding="utf-8",
    )

    db_path = tmp_path / "memory.db"
    mcp, cm = create_mcp_server(db_path=db_path)

    # Verify all 13 spec tools are registered on FastMCP
    tools = asyncio.run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    expected_tools = {
        "project_initialize",
        "project_status",
        "project_sync",
        "context_retrieve",
        "context_explain",
        "memory_save",
        "memory_search",
        "memory_update",
        "memory_feedback",
        "session_start",
        "session_checkpoint",
        "session_resume",
        "session_complete",
    }
    assert expected_tools.issubset(tool_names)

    # Session 1 (Agent A): initialize, save architecture, checkpoint, complete
    init_res = cm.projects.initialize(str(proj), project_name="MVP Repo")
    pid = init_res["project_id"]
    assert init_res["project_metadata"]["newly_indexed"] == 2

    s1 = cm.sessions.start_session(pid, "Implement OrderService", agent_name="agent-a", client_id="client-a")
    cm.memories.save_memory(
        project_id=pid,
        category="Architecture",
        title="Service Layer Pattern",
        content="Business logic resides in service.py OrderService.",
        source_references=[{"relative_path": "service.py"}],
        importance=5,
    )
    cp1 = cm.sessions.checkpoint(
        session_id=s1["session_id"],
        task_summary="Implemented OrderService.create_order",
        completed_work=["Created OrderService"],
        pending_work=["Add payment validation"],
        modified_files=["service.py"],
        important_decisions=["Use synchronous order creation for MVP"],
    )
    assert len(cp1["saved_decision_memory_ids"]) == 1
    cm.sessions.complete(s1["session_id"])

    # Session 2 (Agent B): resume, sync (0 unchanged files re-indexed), retrieve context
    resumed = cm.sessions.resume(pid)
    assert resumed["latest_checkpoint"]["summary"] == "Implemented OrderService.create_order"
    assert resumed["latest_checkpoint"]["pending_work"] == ["Add payment validation"]

    sync_res = cm.projects.sync(pid)
    assert sync_res["changed_files"] == []
    assert len(sync_res["unchanged_files"]) == 2

    ctx = cm.context.retrieve(pid, "OrderService payment validation")
    assert ctx["architecture_context"]
    assert ctx["related_decisions"]
    assert ctx["relevant_file_summaries"]

    metrics = cm.metrics.get_summary(pid)
    assert metrics["retrieval_count"] == 1


def test_cli_end_to_end(tmp_path: Path) -> None:
    proj = tmp_path / "cli_proj"
    proj.mkdir()
    (proj / "main.py").write_text("def main():\n    print('hi')\n", encoding="utf-8")
    db_path = tmp_path / "cli_memory.db"

    runner = CliRunner()

    r_init = runner.invoke(cli_app, ["init", str(proj), "--db", str(db_path)])
    assert r_init.exit_code == 0, r_init.output
    init_data = json.loads(r_init.output)
    pid = init_data["project_id"]

    r_status = runner.invoke(cli_app, ["status", pid, "--db", str(db_path)])
    assert r_status.exit_code == 0
    assert json.loads(r_status.output)["indexed_files"] == 1

    r_save = runner.invoke(
        cli_app,
        [
            "save-memory",
            pid,
            "--category",
            "Conventions",
            "--title",
            "CLI entrypoint",
            "--content",
            "Entrypoint is main.py:main.",
            "--db",
            str(db_path),
        ],
    )
    assert r_save.exit_code == 0

    r_search = runner.invoke(cli_app, ["search", pid, "entrypoint", "--db", str(db_path)])
    assert r_search.exit_code == 0
    assert len(json.loads(r_search.output)) == 1

    r_retrieve = runner.invoke(cli_app, ["retrieve", pid, "CLI entrypoint", "--db", str(db_path)])
    assert r_retrieve.exit_code == 0
    assert json.loads(r_retrieve.output)["relevant_memories"]
