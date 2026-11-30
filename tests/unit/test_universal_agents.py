"""Unit tests for universal agent adapters, registration, task lifecycle, and context fingerprints."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_adapter_registry_and_capabilities(tmp_path: Path) -> None:
    cm = ContextMemoryApp.create(db_path=tmp_path / "m5.db")
    caps = {c["adapter_type"]: c for c in cm.adapter_registry.list_capabilities()}
    assert set(caps.keys()) == {"generic_mcp", "claude_code", "antigravity", "terminal"}
    assert caps["claude_code"]["lifecycle_hooks"] is True
    assert "SessionStart" in caps["claude_code"]["supported_hook_events"]
    assert caps["generic_mcp"]["lifecycle_hooks"] is False
    assert caps["antigravity"]["lifecycle_hooks"] is False


def test_agent_registration_idempotency_and_isolation(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("def main():\n    pass\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "agents.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    a1 = cm.sessions.register_agent(pid, "Agent One", "client-1", adapter_type="claude_code")
    a1_again = cm.sessions.register_agent(pid, "Agent One", "client-1", adapter_type="claude_code")
    a2 = cm.sessions.register_agent(pid, "Agent Two", "client-2", adapter_type="antigravity")

    assert a1["id"] == a1_again["id"]
    assert a1["id"] != a2["id"]
    assert len(cm.session_repo.list_agents(pid)) == 2


def test_session_initialize_and_context_fingerprint_reuse(tmp_path: Path) -> None:
    proj = tmp_path / "init_proj"
    proj.mkdir()
    (proj / "README.md").write_text("# Auth Service\n\nUses JWT tokens.\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "init.db")
    r1 = cm.sessions.initialize_session(str(proj), "Implement JWT refresh", agent_name="a1", client_id="c1")
    assert r1["context_package_reused"] is False
    assert r1["architecture_context"]
    assert "estimated_token_count" in r1

    r2 = cm.sessions.initialize_session(str(proj), "Implement JWT refresh", agent_name="a2", client_id="c2")
    assert r2["context_fingerprint"] == r1["context_fingerprint"]
    assert r2["context_package_reused"] is True


def test_task_lifecycle_and_stale_checkpoint_detection(tmp_path: Path) -> None:
    proj = tmp_path / "task_proj"
    proj.mkdir()
    svc = proj / "service.py"
    svc.write_text("def auth():\n    return True\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "tasks.db")
    init = cm.sessions.initialize_session(str(proj), "Auth task", agent_name="a1", client_id="c1")
    pid = init["project"]["id"]
    sid = init["session"]["id"]
    aid = init["agent"]["id"]

    t = cm.tasks.start(pid, "Implement auth", session_id=sid, agent_id=aid, related_files=["service.py"])
    assert t["status"] == "active"

    cp_res = cm.tasks.checkpoint(
        task_id=t["id"],
        summary="Initial auth function",
        completed_work=["Created auth()"],
        pending_work=["Add token validation"],
        modified_files=["service.py"],
        important_decisions=["Keep auth in service.py"],
    )
    assert cp_res["checkpoint"]["checkpoint_status"] == "paused"

    # Modify service.py and sync -> resuming task detects stale checkpoint
    svc.write_text("def auth(token: str):\n    return bool(token)\n", encoding="utf-8")
    cm.projects.sync(pid)

    resumed = cm.tasks.resume(t["id"])
    assert resumed["task"]["status"] == "active"
    assert resumed["checkpoint_staleness"]["is_stale"] is True
    assert "service.py" in resumed["checkpoint_staleness"]["stale_files"]

    completed = cm.tasks.complete(t["id"], summary="Finished auth")
    assert completed["status"] == "completed"

    t2 = cm.tasks.start(pid, "Cancelled task", session_id=sid, agent_id=aid)
    cancelled = cm.tasks.cancel(t2["id"], reason="No longer needed")
    assert cancelled["status"] == "cancelled"

    diag = cm.metrics.get_diagnostics(pid)
    assert diag["tasks"]["completed"] == 1
    assert diag["tasks"]["cancelled"] == 1
    assert diag["agents_and_sessions"]["checkpoint_count"] >= 2
