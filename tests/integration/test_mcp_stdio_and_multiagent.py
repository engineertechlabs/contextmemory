"""Integration tests for MCP stdio protocol and multi-agent consistency."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from context_memory.app import ContextMemoryApp


def test_mcp_stdio_protocol_end_to_end(tmp_path: Path) -> None:
    proj = tmp_path / "mcp_stdio_proj"
    proj.mkdir()
    (proj / "app.py").write_text('"""Sample app."""\ndef start_server():\n    return True\n', encoding="utf-8")
    db_path = tmp_path / "stdio_memory.db"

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
                init_result = await session.initialize()
                assert init_result.server_info.name == "context-memory-mcp"

                tools_resp = await session.list_tools()
                tool_map = {t.name: t for t in tools_resp.tools}
                expected = {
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
                assert expected.issubset(tool_map.keys())
                for name in expected:
                    assert isinstance(tool_map[name].input_schema, dict)
                    assert "properties" in tool_map[name].input_schema

                # Initialize project via MCP
                init_call = await session.call_tool("project_initialize", {"root_path": str(proj)})
                assert not init_call.is_error
                init_data = json.loads(init_call.content[0].text)
                pid = init_data["project_id"]

                # Save memory via MCP
                save_call = await session.call_tool(
                    "memory_save",
                    {
                        "project_id": pid,
                        "category": "Architecture",
                        "title": "Server entrypoint",
                        "content": "start_server() in app.py boots the application.",
                        "importance": 5,
                    },
                )
                assert not save_call.is_error

                # Retrieve context via MCP
                ret_call = await session.call_tool(
                    "context_retrieve",
                    {"project_id": pid, "task_description": "start_server app.py"},
                )
                assert not ret_call.is_error
                ret_data = json.loads(ret_call.content[0].text)
                assert ret_data["architecture_context"]
                assert ret_data["relevant_file_summaries"]

                # Resources discovery & read
                resources_resp = await session.list_resources()
                uris = {str(r.uri) for r in resources_resp.resources}
                assert "context://projects" in uris

                proj_res = await session.read_resource("context://projects")
                projects_list = json.loads(proj_res.contents[0].text)
                assert any(p["id"] == pid for p in projects_list)

                # Invalid input produces tool error
                err_call = await session.call_tool("project_status", {"project_id": "non-existent-id"})
                assert err_call.is_error

    asyncio.run(_run())


def test_multi_agent_consistency_and_restart_recovery(tmp_path: Path) -> None:
    proj = tmp_path / "shared_proj"
    proj.mkdir()
    mod = proj / "gateway.py"
    mod.write_text('"""Gateway v1."""\ndef handle_request():\n    return 200\n', encoding="utf-8")
    db_path = tmp_path / "shared_memory.db"

    # Agent A connects
    agent_a = ContextMemoryApp.create(db_path=db_path)
    pid = agent_a.projects.initialize(str(proj))["project_id"]
    sess_a = agent_a.sessions.start_session(pid, "Update gateway", agent_name="agent-a", client_id="a1")
    dec = agent_a.memories.save_memory(
        project_id=pid,
        category="Architecture",
        title="Gateway handler",
        content="Requests enter through gateway.py:handle_request.",
        source_references=[{"relative_path": "gateway.py"}],
        importance=5,
    )
    agent_a.sessions.checkpoint(
        sess_a["session_id"],
        task_summary="Initial gateway check",
        completed_work=["Reviewed handle_request"],
        pending_work=["Add rate limiting"],
        modified_files=["gateway.py"],
    )

    # Agent A modifies source file
    mod.write_text('"""Gateway v2."""\ndef handle_request_with_ratelimit():\n    return 200\n', encoding="utf-8")

    # Simulate server restart: new ContextMemoryApp instance (Agent B)
    agent_b = ContextMemoryApp.create(db_path=db_path)
    resumed = agent_b.sessions.resume(pid)
    assert resumed["latest_checkpoint"]["pending_work"] == ["Add rate limiting"]

    ctx_b = agent_b.context.retrieve(pid, "gateway handle_request_with_ratelimit")
    summaries = {s["relative_path"]: s["summary"] for s in ctx_b["relevant_file_summaries"]}
    assert "handle_request_with_ratelimit" in summaries["gateway.py"]

    # Stale memory is flagged, not hidden or silently deleted
    stale_check = agent_b.memory_repo.get_by_id(dec["id"])
    assert stale_check is not None
    assert stale_check["freshness"] == "stale"

    # Concurrent memory writes from 4 threads
    errors: list[Exception] = []

    def _writer(idx: int) -> None:
        try:
            app_i = ContextMemoryApp.create(db_path=db_path)
            app_i.memories.save_memory(
                project_id=pid,
                category="Conventions",
                title=f"Concurrent convention {idx}",
                content=f"Rule {idx} verified concurrently.",
            )
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(agent_b.memory_repo.list_by_project(pid, category="Conventions")) == 4
