"""Milestone 7.10 End-to-End Integration, Reliability, Security & Production Readiness Tests."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.app import create_dashboard_app
from context_memory.storage.repositories.decisions import DecisionRepository


EXPECTED_MCP_TOOLS = {
    "project_initialize",
    "project_status",
    "project_sync",
    "project_diagnostics",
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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_req(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict | str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("content-type", "")
            return resp.status, json.loads(raw) if "application/json" in ctype else raw
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except Exception:
            return err.code, raw


def test_phase3_mcp_all_36_tools_registered_and_error_safe(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_audit.db"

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
                tools_resp = await session.list_tools()
                tool_map = {t.name: t for t in tools_resp.tools}
                assert EXPECTED_MCP_TOOLS.issubset(tool_map.keys())
                for name in EXPECTED_MCP_TOOLS:
                    assert isinstance(tool_map[name].input_schema, dict)

                # Malformed / unknown project calls must return is_error=True without crashing server
                for tool_name, args in (
                    ("project_status", {"project_id": "non-existent"}),
                    ("context_retrieve", {"project_id": "non-existent", "task_description": "test"}),
                    ("task_resume", {"task_id": "non-existent"}),
                    ("session_complete", {"session_id": "non-existent"}),
                    ("project_health", {"project_id": "non-existent"}),
                ):
                    res = await session.call_tool(tool_name, args)
                    assert res.is_error is True

                # Server still responsive after errors
                caps = await session.call_tool("agent_capabilities", {})
                assert caps.is_error is False

    asyncio.run(_run())


def test_phase4_5_agent_adapters_and_cross_agent_handoff(tmp_path: Path) -> None:
    proj = tmp_path / "handoff_proj"
    proj.mkdir()
    src_file = proj / "service.py"
    src_file.write_text('"""Service v1."""\ndef process_order():\n    return "ok"\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "handoff.db")
    try:
        # Verify all 4 adapters
        adapters = {a.get_capabilities().adapter_type: a.get_capabilities() for a in cm.adapter_registry.all_adapters()}
        assert {"generic_mcp", "claude_code", "antigravity", "terminal"}.issubset(adapters.keys())
        assert adapters["claude_code"].lifecycle_hooks is True
        assert adapters["antigravity"].lifecycle_hooks is False

        # Agent A workflow
        init_a = cm.sessions.initialize_session(str(proj), "Refactor process_order", agent_name="AgentA", client_id="agent-a")
        pid = init_a["project"]["id"]
        sess_a = init_a["session"]["id"]
        agent_a_id = init_a["agent"]["id"]

        task = cm.tasks.start(pid, "Add validation to process_order", session_id=sess_a, agent_id=agent_a_id, related_files=["service.py"])
        src_file.write_text('"""Service v2."""\ndef process_order(order_id: str):\n    return order_id\n', encoding="utf-8")
        cm.projects.sync(pid, verification_mode="strict")
        cp = cm.tasks.checkpoint(
            task_id=task["id"],
            summary="Added order_id parameter",
            completed_work=["Updated signature"],
            pending_work=["Add unit test"],
            modified_files=["service.py"],
            important_decisions=["Require non-empty order_id"],
        )

        # Modify file AFTER checkpoint so Agent B detects staleness
        time.sleep(0.02)
        src_file.write_text('"""Service v3."""\ndef process_order(order_id: str):\n    assert order_id\n    return order_id\n', encoding="utf-8")
        cm.projects.sync(pid, verification_mode="strict")

        # Handoff to Agent B
        ho = cm.sessions.handoff(
            project_id=pid,
            to_agent_name="AgentB",
            to_client_id="agent-b",
            from_session_id=sess_a,
            task_description="Continue validation",
            adapter_type="claude_code",
        )
        assert ho["source_session_id"] == sess_a
        assert ho["target_agent"]["id"] != agent_a_id
        assert ho["agent_reported_progress"]["checkpoint"]["id"] == cp["checkpoint"]["id"]
        assert ho["agent_reported_progress"]["checkpoint_is_stale"] is True
        assert "service.py" in ho["agent_reported_progress"]["stale_files"]

        # Agent B completes task
        completed = cm.tasks.complete(task["id"], summary="Validation finished")
        assert completed["status"] == "completed"
    finally:
        cm.shutdown()


def test_phase6_7_8_memory_ranking_quality_db_and_fs_reliability(tmp_path: Path) -> None:
    proj = tmp_path / "quality_proj"
    proj.mkdir()
    (proj / "jwt_auth.py").write_text('"""JWT auth."""\ndef verify_jwt_signature(tok):\n    return True\n', encoding="utf-8")
    (proj / "billing.py").write_text('"""Billing."""\ndef charge_card(amt):\n    return amt\n', encoding="utf-8")
    (proj / "binary.bin").write_bytes(b"\x00\x01\x02\xff\xfe")
    outside = tmp_path / "secret_outside.py"
    outside.write_text("SECRET = '123'", encoding="utf-8")
    try:
        (proj / "escape.py").symlink_to(outside)
    except OSError:
        pass

    cm = ContextMemoryApp.create(db_path=tmp_path / "quality.db")
    try:
        pid = cm.projects.initialize(str(proj))["project_id"]
        # Symlink escape & binary file must not be indexed
        indexed_paths = {f["relative_path"] for f in cm.file_repo.get_by_project(pid)}
        assert "jwt_auth.py" in indexed_paths
        assert "escape.py" not in indexed_paths
        assert "binary.bin" not in indexed_paths

        # Controlled retrieval corpus
        m_jwt = cm.memories.save_memory(pid, "Architecture", "JWT Verification Flow", "verify_jwt_signature validates RS256 tokens.", importance=5)
        cm.memories.save_memory(pid, "Implementation", "Billing Flow", "charge_card submits payment intent.", importance=4)

        # Ranking correctness: current > stale
        cur_score = cm.context.ranking.score_memory({"bm25_score": -2.0, "importance": 5, "confidence": 0.9, "freshness": "current", "source_type": "agent"})
        stale_score = cm.context.ranking.score_memory({"bm25_score": -2.0, "importance": 5, "confidence": 0.9, "freshness": "stale", "source_type": "agent"})
        assert cur_score > stale_score

        # Precision / MRR check on targeted query
        pkg = cm.context.retrieve(pid, "verify_jwt_signature RS256")
        arch_ids = [m["id"] for m in pkg["architecture_context"]]
        assert m_jwt["id"] in arch_ids
        assert arch_ids[0] == m_jwt["id"]  # MRR = 1.0

        # Unchanged sync skips files
        sync2 = cm.projects.sync(pid, verification_mode="incremental")
        assert len(sync2["changed_files"]) == 0
        assert len(sync2["unchanged_files"]) >= 2

        # Concurrent retrievals
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(cm.context.retrieve, pid, f"verify_jwt_signature {i}") for i in range(8)]
            results = [f.result() for f in futs]
        assert all(r["estimated_token_count"] > 0 for r in results)
    finally:
        cm.shutdown()


def test_phase2_10_14_e2e_acceptance_and_m79_gaps(tmp_path: Path) -> None:
    proj = tmp_path / "e2e_proj"
    proj.mkdir()
    mod = proj / "engine.py"
    mod.write_text('"""Engine."""\ndef run_engine():\n    return 1\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "e2e.db")
    dash = create_dashboard_app(cm_app=cm)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(dash, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            code, _ = _http_req(f"{base}/api/dashboard/system/status")
            if code == 200:
                break
        except Exception:
            time.sleep(0.05)

    try:
        # 1-6. Register, index, arch graph, knowledge, explicit memory, decision
        pid = cm.projects.initialize(str(proj))["project_id"]
        cm.memories.save_memory(pid, "Constraints", "No external DB", "Use SQLite only <script>alert(1)</script>.")
        DecisionRepository(cm.db).create_decision(pid, title="SQLite WAL", statement="Use WAL mode", source_paths=["engine.py"])

        # 7-11. Agent, session, retrieve, task, checkpoint
        init = cm.sessions.initialize_session(str(proj), "Extend engine", agent_name="E2EAgent", client_id="e2e-1")
        tk = cm.tasks.start(pid, "Update run_engine", session_id=init["session"]["id"], agent_id=init["agent"]["id"], related_files=["engine.py"])
        cm.tasks.checkpoint(tk["id"], "Baseline", modified_files=["engine.py"])

        # 12-18. Modify, sync, invalidation, consistency, timeline, analytics
        time.sleep(0.02)
        mod.write_text('"""Engine v2."""\ndef run_engine(x: int):\n    return x\n', encoding="utf-8")
        cm.projects.sync(pid, verification_mode="strict")
        code, ha = _http_req(f"{base}/api/dashboard/projects/{pid}/consistency/assess", method="POST")
        assert code == 200 and ha["statistics"]["outdated_checkpoints"] >= 1

        # 19-21. Handoff, restore, complete
        ho = cm.sessions.handoff(pid, "E2EAgent2", "e2e-2", from_session_id=init["session"]["id"])
        code, rest = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/sessions/{ho['new_session']['id']}/restore", method="POST")
        assert code == 200 and rest["restoration_status"] == "restored"
        cm.tasks.complete(tk["id"], summary="Done")

        # 22-24. M7.9 Phase 2 endpoints + backup + verify + integrity
        for ep in (
            f"/api/dashboard/system/projects/{pid}",
            f"/api/dashboard/system/projects/{pid}/export",
            "/api/dashboard/system/indexing/queue",
            "/api/dashboard/system/indexing/jobs",
            "/api/dashboard/system/integrations/generic_mcp",
            "/api/dashboard/system/storage/tables",
            "/api/dashboard/system/storage/integrity",
        ):
            c, _ = _http_req(f"{base}{ep}")
            assert c == 200

        c, val = _http_req(f"{base}/api/dashboard/system/integrations/generic_mcp/validate", method="POST")
        assert c == 200 and val["valid"] is True

        c, bk = _http_req(f"{base}/api/dashboard/system/backups", method="POST", body={"label": "e2e"})
        assert c == 200
        bid = bk["id"]
        c, bdet = _http_req(f"{base}/api/dashboard/system/backups/{bid}")
        assert c == 200 and bdet["id"] == bid
        c, bver = _http_req(f"{base}/api/dashboard/system/backups/{bid}/verify", method="POST")
        assert c == 200 and bver["valid"] is True

        c, mres = _http_req(f"{base}/api/dashboard/system/maintenance/verify_integrity/run", method="POST")
        assert c == 200 and mres["details"]["sqlite_integrity"] == "ok"
        c, mhist = _http_req(f"{base}/api/dashboard/system/maintenance/verify_integrity/history")
        assert c == 200 and len(mhist["items"]) >= 1
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        cm.shutdown()
