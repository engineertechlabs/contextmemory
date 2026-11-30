"""End-to-end Milestone 5 tests: cross-agent handoff, MCP tools, and terminal CLI."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from typer.testing import CliRunner

from context_memory.app import ContextMemoryApp
from context_memory.integrations.cli import app as cli_app


def test_cross_agent_14_step_e2e_handoff(tmp_path: Path) -> None:
    proj = tmp_path / "handoff_proj"
    proj.mkdir()
    auth_file = proj / "auth.py"
    auth_file.write_text('"""Auth v1."""\ndef login():\n    return True\n', encoding="utf-8")
    db_path = tmp_path / "handoff.db"

    cm = ContextMemoryApp.create(db_path=db_path)

    # 1-3: Register Agent A, initialize session, start task
    init_a = cm.sessions.initialize_session(
        root_path=str(proj),
        task_description="Implement authentication module",
        agent_name="claude-code-agent",
        client_id="agent-a-client",
        adapter_type="claude_code",
    )
    pid = init_a["project"]["id"]
    agent_a_id = init_a["agent"]["id"]
    sess_a_id = init_a["session"]["id"]

    task_a = cm.tasks.start(
        project_id=pid,
        description="Implement authentication module",
        session_id=sess_a_id,
        agent_id=agent_a_id,
        related_files=["auth.py"],
    )

    # 4: Save architectural decision
    dec = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Service layer auth",
        content="Authentication logic remains in auth.py service layer.",
        source_references=[{"relative_path": "auth.py"}],
        importance=5,
    )

    # 5-6: Modify source file, sync, and create checkpoint
    auth_file.write_text('"""Auth v2."""\ndef login(token: str):\n    return bool(token)\n', encoding="utf-8")
    cm.projects.sync(pid)
    cm.tasks.checkpoint(
        task_id=task_a["id"],
        summary="Implemented token login",
        completed_work=["Added token parameter to login()"],
        pending_work=["Add refresh-token validation"],
        modified_files=["auth.py"],
        next_actions=["Implement refresh-token validation"],
    )

    # 7: End Agent A's session
    cm.sessions.complete(sess_a_id)

    # 8-11: Register Agent B, handoff from Agent A, retrieve decision & checkpoint
    handoff = cm.sessions.handoff(
        project_id=pid,
        to_agent_name="antigravity-agent",
        to_client_id="agent-b-client",
        from_session_id=sess_a_id,
        adapter_type="antigravity",
    )
    assert handoff["agent_reported_progress"]["checkpoint"]["summary"] == "Implemented token login"
    assert handoff["agent_reported_progress"]["checkpoint_is_stale"] is False
    assert any(
        d["id"] == dec["id"] for d in handoff["verified_source_facts"]["related_decisions"]
    )

    # 12-14: Continue and complete task, verify both agents' histories intact
    resumed = cm.tasks.resume(task_a["id"])
    assert resumed["task"]["status"] == "active"
    completed = cm.tasks.complete(task_a["id"], summary="Completed refresh-token validation")
    assert completed["status"] == "completed"

    activity = cm.sessions.get_agent_activity(pid)
    assert len(activity["agents"]) == 2
    assert len(activity["sessions"]) == 2
    assert activity["tasks"][0]["status"] == "completed"


def test_mcp_stdio_milestone5_tools(tmp_path: Path) -> None:
    proj = tmp_path / "mcp_m5_proj"
    proj.mkdir()
    (proj / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    db_path = tmp_path / "mcp_m5.db"

    async def _run() -> None:
        env = dict(os.environ)
        env["CONTEXT_MEMORY_DB_PATH"] = str(db_path)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "context_memory.server.mcp_server"],
            env=env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                expected_m5 = {
                    "agent_register",
                    "agent_capabilities",
                    "session_initialize",
                    "session_restore",
                    "task_start",
                    "task_update",
                    "task_checkpoint",
                    "task_complete",
                    "task_cancel",
                    "task_resume",
                    "session_handoff",
                    "agent_activity",
                }
                assert expected_m5.issubset(tools)

                init_call = await session.call_tool(
                    "session_initialize",
                    {
                        "root_path": str(proj),
                        "task_description": "Bootstrap app",
                        "agent_name": "mcp-test-agent",
                    },
                )
                assert not init_call.is_error
                init_data = json.loads(init_call.content[0].text)
                pid = init_data["project"]["id"]
                sid = init_data["session"]["id"]
                aid = init_data["agent"]["id"]

                t_call = await session.call_tool(
                    "task_start",
                    {"project_id": pid, "description": "Add healthcheck", "session_id": sid, "agent_id": aid},
                )
                assert not t_call.is_error
                tid = json.loads(t_call.content[0].text)["id"]

                cp_call = await session.call_tool(
                    "task_checkpoint",
                    {"task_id": tid, "summary": "Added route", "modified_files": ["app.py"]},
                )
                assert not cp_call.is_error

                ho_call = await session.call_tool(
                    "session_handoff",
                    {
                        "project_id": pid,
                        "to_agent_name": "reviewer-agent",
                        "to_client_id": "reviewer-1",
                        "from_session_id": sid,
                    },
                )
                assert not ho_call.is_error
                ho_data = json.loads(ho_call.content[0].text)
                assert ho_data["agent_reported_progress"]["checkpoint"]["summary"] == "Added route"

    asyncio.run(_run())


def test_terminal_cli_lifecycle(tmp_path: Path) -> None:
    proj = tmp_path / "cli_m5"
    proj.mkdir()
    (proj / "main.py").write_text("print('hello')\n", encoding="utf-8")
    db_path = tmp_path / "cli_m5.db"

    runner = CliRunner()
    r1 = runner.invoke(cli_app, ["session-init", str(proj), "CLI task", "--db", str(db_path)])
    assert r1.exit_code == 0, r1.output
    data = json.loads(r1.output)
    pid = data["project"]["id"]
    sid = data["session"]["id"]

    r2 = runner.invoke(cli_app, ["task-start", pid, "CLI task", "--session", sid, "--db", str(db_path)])
    assert r2.exit_code == 0, r2.output
    tid = json.loads(r2.output)["id"]

    r3 = runner.invoke(
        cli_app,
        ["task-checkpoint", tid, "Paused CLI work", "--file", "main.py", "--db", str(db_path)],
    )
    assert r3.exit_code == 0, r3.output

    r4 = runner.invoke(
        cli_app,
        ["session-handoff", pid, "--to-agent", "term-2", "--to-client", "t2", "--db", str(db_path)],
    )
    assert r4.exit_code == 0, r4.output

    r5 = runner.invoke(cli_app, ["task-complete", tid, "--summary", "Done", "--db", str(db_path)])
    assert r5.exit_code == 0, r5.output

    r6 = runner.invoke(cli_app, ["agents", pid, "--db", str(db_path)])
    assert r6.exit_code == 0, r6.output
    assert len(json.loads(r6.output)["registered_agents"]) == 2
