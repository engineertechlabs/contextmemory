"""End-to-end tests for Milestone 8.0 Agent-Native Context Orchestration & Repeated Analysis Elimination."""

from __future__ import annotations

import json
from pathlib import Path

from starlette.testclient import TestClient

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.app import create_dashboard_app
from context_memory.integrations.instructions import (
    END_MARKER,
    REQUIRED_BOOTSTRAP_TOOLS,
    START_MARKER,
    build_antigravity_mcp_config,
    build_antigravity_plugin_manifest,
    generate_agent_instructions,
    upsert_agents_md,
    verify_agent_connection,
    verify_workspace_integration,
)
from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository


def _build_sample_project(root: Path) -> None:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "src" / "auth.py").write_text(
        '"""Authentication service using JWT tokens."""\n\n'
        "def verify_token(token: str) -> bool:\n"
        "    return token.startswith('jwt_')\n",
        encoding="utf-8",
    )
    (root / "src" / "billing.py").write_text(
        '"""Billing ledger and invoice calculation."""\n\n'
        "def compute_invoice(amount: int) -> int:\n"
        "    return amount * 100\n",
        encoding="utf-8",
    )
    (root / "src" / "app.py").write_text(
        '"""Main application entrypoint wiring auth and billing."""\n'
        "from src.auth import verify_token\n"
        "from src.billing import compute_invoice\n",
        encoding="utf-8",
    )
    (root / "docs" / "architecture.md").write_text(
        "# Architecture\nThe service separates authentication (src/auth.py) from billing (src/billing.py).\n",
        encoding="utf-8",
    )


def test_antigravity_integration_and_non_destructive_agents_md(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    _build_sample_project(ws)

    agents_file = ws / "AGENTS.md"
    agents_file.write_text("# Custom Team Rules\n- Always preserve public APIs.\n", encoding="utf-8")

    for target in ("antigravity", "claude_code", "generic_mcp", "terminal"):
        txt = generate_agent_instructions(target)
        assert len(txt) > 50

    section = generate_agent_instructions("antigravity")
    upsert_agents_md(ws, section)
    upsert_agents_md(ws, section)  # idempotent update
    content = agents_file.read_text(encoding="utf-8")
    assert "# Custom Team Rules" in content
    assert "Always preserve public APIs." in content
    assert content.count(START_MARKER) == 1
    assert content.count(END_MARKER) == 1

    cfg_dir = ws / ".agents" / "plugins" / "context-memory"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "plugin.json").write_text(json.dumps(build_antigravity_plugin_manifest(), indent=2), encoding="utf-8")
    mcp_cfg = build_antigravity_mcp_config(project_root=ws)
    (cfg_dir / "mcp_config.json").write_text(json.dumps(mcp_cfg, indent=2), encoding="utf-8")

    db_path = tmp_path / "cm.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    try:
        cm.projects.initialize(str(ws), project_name="sample-app")
        status = verify_workspace_integration(ws, cm_app=cm)
        assert status["mcp_configured"] is True
        assert status["agents_md_present"] is True
        assert status["context_first_instructions_present"] is True
        assert status["project_registered"] is True
        assert status["indexed_files"] == 7
        assert status["ready"] is True
    finally:
        cm.shutdown()


def test_scenarios_a_b_c_d_and_exploration_telemetry(tmp_path: Path) -> None:
    ws = tmp_path / "project"
    ws.mkdir()
    _build_sample_project(ws)
    db_path = tmp_path / "cm.db"

    cm = ContextMemoryApp.create(db_path=db_path)
    analytics_repo = SearchAnalyticsRepository(cm.db)
    try:
        init_res = cm.projects.initialize(str(ws), project_name="orchestration-demo")
        pid = init_res["project_id"]

        # Scenario A: Agent A registers, starts session, retrieves context, implements, records decision & checkpoint
        sess_a = cm.sessions.start_session(
            project_id=pid,
            task_title="Implement JWT refresh token check in auth",
            agent_name="Agent-A",
            client_id="client-a",
            adapter_type="antigravity",
        )
        sid_a = sess_a["session_id"]
        aid_a = sess_a["agent_id"]
        pkg_a = cm.context.prepare_context(
            project_id=pid,
            task_description="JWT token verification in src/auth.py",
            intel_repo=cm.intel_repo,
            session_id=sid_a,
            agent_id=aid_a,
        )
        assert pkg_a["context_sufficiency"]["status"] in ("sufficient", "partially_sufficient")
        assert pkg_a["context_sufficiency"]["source_hash_validity"]["invalid"] == 0

        # Agent A inspects only auth.py (avoiding billing.py, app.py, architecture.md)
        analytics_repo.record_exploration_event(
            pid,
            event_kind="file_inspection",
            source_kind="agent_reported",
            session_id=sid_a,
            agent_id=aid_a,
            target_path="src/auth.py",
        )
        dec = cm.memories.save_memory(
            project_id=pid,
            category="Decisions",
            title="Use stateless JWT verification in auth.py",
            content="verify_token checks jwt_ prefix and delegates session expiry to middleware.",
            source_references=[{"relative_path": "src/auth.py"}],
            importance=5,
            source_type="agent",
        )
        cm.sessions.checkpoint(
            session_id=sid_a,
            task_summary="Completed auth token verification and recorded JWT decision.",
            modified_files=["src/auth.py"],
            next_actions=["Add rate limiting in auth middleware"],
        )
        analytics_repo.record_exploration_event(
            pid,
            event_kind="implementation_complete",
            source_kind="agent_reported",
            session_id=sid_a,
            agent_id=aid_a,
        )
        cm.sessions.complete(sid_a)

        # Scenario B: Agent B starts a new session, restores handoff, retrieves context without full scan
        restored = cm.sessions.resume(project_id=pid)
        assert restored["latest_checkpoint"] is not None
        assert "JWT" in json.dumps(restored["latest_checkpoint"])

        sess_b = cm.sessions.start_session(
            project_id=pid,
            task_title="Extend JWT verification with audience check",
            agent_name="Agent-B",
            client_id="client-b",
            adapter_type="claude_code",
        )
        sid_b = sess_b["session_id"]
        aid_b = sess_b["agent_id"]
        pkg_b = cm.context.prepare_context(
            project_id=pid,
            task_description="JWT verification in src/auth.py",
            intel_repo=cm.intel_repo,
            session_id=sid_b,
            agent_id=aid_b,
        )
        retrieved_titles = [d["title"] for d in pkg_b.get("related_decisions", [])] + [
            m["title"] for m in pkg_b.get("relevant_memories", [])
        ]
        assert any("stateless JWT verification" in t for t in retrieved_titles)

        # Scenario C: Indexed source file changes on disk -> stale_evidence detected -> selective sync
        (ws / "src" / "auth.py").write_text(
            '"""Authentication service using JWT + audience check."""\n\n'
            "def verify_token(token: str, aud: str = 'api') -> bool:\n"
            "    return token.startswith('jwt_') and bool(aud)\n",
            encoding="utf-8",
        )
        stale_pkg = cm.context.retrieve(
            project_id=pid,
            task_description="verify_token JWT src/auth.py",
            session_id=sid_b,
        )
        assert stale_pkg["context_sufficiency"]["status"] == "stale_evidence"
        ef = stale_pkg["context_sufficiency"]["evidence_freshness"]
        assert ("src/auth.py" in ef["stale_files"]) or len(ef["stale_memories"]) >= 1

        sync_res = cm.projects.sync(pid)
        assert "src/billing.py" in sync_res["unchanged_files"]

        # Update decision to reference current src/auth.py -> evidence is now fresh
        cm.memories.update_memory(
            memory_id=dec["id"],
            updated_content="verify_token checks jwt_ prefix and audience.",
            update_reason="Updated after auth.py audience check",
        )
        fresh_pkg = cm.context.retrieve(
            project_id=pid,
            task_description="verify_token JWT src/auth.py",
            session_id=sid_b,
        )
        assert fresh_pkg["context_sufficiency"]["status"] != "stale_evidence"

        # Scenario D: Unrelated billing task reuses project knowledge and excludes auth decision
        billing_pkg = cm.context.retrieve(
            project_id=pid,
            task_description="compute_invoice in src/billing.py",
            session_id=sid_b,
        )
        billing_files = [f["relative_path"] for f in billing_pkg.get("relevant_file_summaries", [])]
        assert "src/billing.py" in billing_files

        # Check exploration analytics & dashboard endpoint (never fabricates ide_observed)
        client = TestClient(create_dashboard_app(db_path=db_path))
        exp_resp = client.get(f"/api/dashboard/projects/{pid}/analytics/exploration")
        assert exp_resp.status_code == 200
        exp_data = exp_resp.json()
        assert exp_data["telemetry_sources"]["mcp_reported"] >= 3
        assert exp_data["telemetry_sources"]["agent_reported"] >= 2
        assert exp_data["telemetry_sources"]["ide_observed"] == 0
        assert exp_data["retrieval_before_task_count"] >= 3
        assert exp_data["context_prepared_count"] >= 2
        assert exp_data["files_already_represented_by_valid_knowledge"] >= 1
        assert exp_data["retrieval_to_implementation_correlation"]["completed_sessions"] == 1
        assert exp_data["retrieval_to_implementation_correlation"]["correlation_rate"] == 1.0
        assert dec["id"]
    finally:
        cm.shutdown()


def test_verify_agent_connection_states_and_mcp_stdio_bootstrap(tmp_path: Path) -> None:
    import subprocess
    import sys

    ws = tmp_path / "ws"
    ws.mkdir()
    _build_sample_project(ws)

    # 1. configuration_missing
    res_missing = verify_agent_connection(ws, agent_type="antigravity", include_global=False)
    assert res_missing["status"] == "configuration_missing"

    # 2. configuration_invalid
    pdir = ws / ".agents" / "plugins" / "context-memory"
    pdir.mkdir(parents=True)
    (pdir / "mcp_config.json").write_text("{bad json", encoding="utf-8")
    res_invalid = verify_agent_connection(ws, agent_type="antigravity", include_global=False)
    assert res_invalid["status"] == "configuration_invalid"

    # 3. server_start_failed
    (pdir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"context-memory": {"command": "nonexistent_cm_binary_xyz", "args": []}}}),
        encoding="utf-8",
    )
    res_fail = verify_agent_connection(ws, agent_type="antigravity", include_global=False)
    assert res_fail["status"] == "server_start_failed"

    # 4. Real stdio MCP transport -> tools_callable + context_bootstrap over JSON-RPC
    db_path = tmp_path / "mcp_e2e.db"
    (pdir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "context-memory": {
                        "command": sys.executable,
                        "args": ["-m", "context_memory.integrations.cli", "serve", "--db", str(db_path)],
                        "env": {},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    res_ok = verify_agent_connection(ws, agent_type="antigravity", include_global=False, timeout_seconds=15.0)
    assert res_ok["status"] == "tools_callable"
    assert res_ok["callable_verified"] is True
    assert res_ok["missing_required_tools"] == []
    for tool_name in REQUIRED_BOOTSTRAP_TOOLS:
        assert tool_name in res_ok["discovered_tools"]
    assert "context_bootstrap" in res_ok["discovered_tools"]

    # Call context_bootstrap directly over stdio MCP
    proc = subprocess.Popen(
        [sys.executable, "-m", "context_memory.integrations.cli", "serve", "--db", str(db_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1.0"}}}) + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        assert json.loads(init_line)["id"] == 1
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "context_bootstrap",
                "arguments": {
                    "root_path_or_project_id": str(ws),
                    "task_description": "JWT token verification in src/auth.py",
                    "agent_name": "Antigravity-E2E",
                    "client_id": "agy-e2e",
                    "adapter_type": "antigravity",
                },
            },
        }) + "\n")
        proc.stdin.flush()
        boot_msg = json.loads(proc.stdout.readline())
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=3)
    assert "result" in boot_msg and "error" not in boot_msg
    text_blob = boot_msg["result"]["content"][0]["text"]
    boot_payload = json.loads(text_blob)
    assert boot_payload["project_id"]
    assert boot_payload["session_id"]
    assert "src/auth.py" in boot_payload["relevant_source_references"]
    assert boot_payload["context_sufficiency"]["status"] in ("sufficient", "partially_sufficient")


def test_antigravity_workspace_plugin_conflict_and_invalid_precedence(tmp_path: Path) -> None:
    import sys
    from context_memory.integrations.instructions import detect_antigravity_mcp_config

    ws = tmp_path / "ws"
    ws.mkdir()
    _build_sample_project(ws)

    # 1. Plugin config only -> workspace_plugin
    pdir = ws / ".agents" / "plugins" / "context-memory"
    pdir.mkdir(parents=True)
    plugin_cfg = pdir / "mcp_config.json"
    plugin_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "context-memory": {
                        "command": sys.executable,
                        "args": ["-m", "context_memory.integrations.cli", "serve", "--db", str(tmp_path / "p.db")],
                        "env": {},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    det_plugin = detect_antigravity_mcp_config(ws, include_global=False)
    assert det_plugin["configured"] is True
    assert det_plugin["scope"] == "workspace_plugin"
    assert det_plugin["config_path"] == str(plugin_cfg)
    assert det_plugin["conflicts"] == []

    # 2. Invalid workspace .agents/mcp_config.json + valid plugin -> invalid_files recorded while plugin still usable
    ws_cfg = ws / ".agents" / "mcp_config.json"
    ws_cfg.write_text("{malformed json", encoding="utf-8")
    det_invalid_ws = detect_antigravity_mcp_config(ws, include_global=False)
    assert len(det_invalid_ws["invalid_files"]) == 1
    assert det_invalid_ws["invalid_files"][0]["path"] == str(ws_cfg)

    # 3. Valid .agents/mcp_config.json overrides plugin AND reports conflict
    ws_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "context-memory": {
                        "command": sys.executable,
                        "args": ["-m", "context_memory.integrations.cli", "serve", "--db", str(tmp_path / "w.db")],
                        "env": {},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    det_conflict = detect_antigravity_mcp_config(ws, include_global=False)
    assert det_conflict["configured"] is True
    assert det_conflict["scope"] == "workspace_antigravity"
    assert det_conflict["config_path"] == str(ws_cfg)
    assert len(det_conflict["conflicts"]) == 1
    assert det_conflict["conflicts"][0]["config_path"] == str(plugin_cfg)
    assert det_conflict["conflicts"][0]["shadowed_by"] == str(ws_cfg)

    # 4. verify_agent_connection reports exact workspace path, conflict, and NEVER confirms IDE solely from stdio
    res = verify_agent_connection(ws, agent_type="antigravity", include_global=False, timeout_seconds=15.0)
    assert res["status"] == "tools_callable"
    assert res["config_scope"] == "workspace_antigravity"
    assert res["config_path"] == str(ws_cfg)
    assert len(res["conflicts"]) == 1
    assert res["checks"]["configuration_exists"] is True
    assert res["checks"]["configuration_valid"] is True
    assert res["checks"]["server_starts"] is True
    assert res["checks"]["tools_discovered"] is True
    assert res["checks"]["tools_executed"] is True
    assert res["checks"]["ide_integration_confirmed"] is False
