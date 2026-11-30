"""End-to-end Milestone 6 tests: 11-step autonomous intelligence scenario & MCP tools."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from context_memory.app import ContextMemoryApp


def test_milestone6_11_step_e2e_scenario(tmp_path: Path) -> None:
    proj = tmp_path / "m6_e2e"
    proj.mkdir()
    (proj / "src").mkdir()
    (proj / "package.json").write_text(
        json.dumps({"name": "m6-app", "dependencies": {"react": "^19.0.0"}}),
        encoding="utf-8",
    )
    svc = proj / "src" / "bbService.ts"
    svc.write_text(
        "export function legacyLogin(email: string) { return email; }\n",
        encoding="utf-8",
    )
    app_tsx = proj / "src" / "App.tsx"
    app_tsx.write_text(
        "import { legacyLogin } from './bbService';\nexport function App() { return legacyLogin('x'); }\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "m6.db")

    # 1-3: Initialize project, extract architecture, build dependency graph
    init_res = cm.projects.initialize(str(proj))
    pid = init_res["project_id"]
    graph = cm.intel_repo.get_dependency_graph(pid)
    assert any(e["source_path"] == "src/App.tsx" and e["resolved_target_path"] == "src/bbService.ts" for e in graph["edges"])

    # 4: Start agent task, save doc/memory referencing legacyLogin, create checkpoint
    sess = cm.sessions.start_session(pid, "Refactor login", agent_name="agent-1", client_id="c1")
    task = cm.tasks.start(pid, "Refactor login", session_id=sess["session_id"], agent_id=sess["agent_id"], related_files=["src/bbService.ts"])
    cm.memories.save_memory(
        project_id=pid,
        category="Conventions",
        title="Login helper usage",
        content="UI components call legacyLogin for authentication.",
        importance=4,
    )
    cm.tasks.checkpoint(task["id"], summary="Baseline before refactor", modified_files=["src/bbService.ts"])

    # 5-8: Modify central service module, detect affected components, invalidate, re-extract
    svc.write_text(
        "export function tokenLogin(token: string) { return token; }\n",
        encoding="utf-8",
    )
    cm.projects.sync(pid)

    inv_status = cm.invalidation.get_invalidation_status(pid)
    assert inv_status["recent_change_events"][0]["relative_path"] == "src/bbService.ts"
    assert "legacyLogin" in inv_status["recent_change_events"][0]["removed_symbols"]
    assert "tokenLogin" in inv_status["recent_change_events"][0]["added_symbols"]

    # 9: Detect inconsistency with old documentation referencing legacyLogin + stale checkpoint
    cons = cm.consistency.run_consistency_check(pid)
    warning_types = {w["warning_type"] for w in cons["warnings"]}
    assert "documentation_code_drift" in warning_types
    assert "outdated_checkpoint" in warning_types

    # 10-11: Prepare updated context for another agent & verify historical checkpoints/timeline preserved
    prep = cm.context.prepare_context(pid, "tokenLogin bbService App.tsx", intel_repo=cm.intel_repo)
    assert any("tokenLogin" in s["summary"] for s in prep["relevant_file_summaries"])
    assert cm.session_repo.count_checkpoints(pid) >= 1
    assert len(cm.intel_repo.list_timeline(pid)) >= 3


def test_mcp_stdio_milestone6_tools(tmp_path: Path) -> None:
    proj = tmp_path / "m6_mcp"
    proj.mkdir()
    (proj / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    db_path = tmp_path / "m6_mcp.db"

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
                expected_m6 = {
                    "project_timeline",
                    "project_changes",
                    "dependency_graph",
                    "knowledge_invalidation_status",
                    "project_consistency_check",
                    "project_health",
                    "file_history",
                    "decision_history",
                    "context_prepare",
                    "context_cache_status",
                }
                assert expected_m6.issubset(tools)

                init_call = await session.call_tool("project_initialize", {"root_path": str(proj)})
                pid = json.loads(init_call.content[0].text)["project_id"]

                health_call = await session.call_tool("project_health", {"project_id": pid})
                assert not health_call.is_error
                assert json.loads(health_call.content[0].text)["health_status"] == "healthy"

                prep_call = await session.call_tool("context_prepare", {"project_id": pid, "task_description": "hello"})
                assert not prep_call.is_error
                assert json.loads(prep_call.content[0].text)["cache_status"] == "miss_prepared"

    asyncio.run(_run())
