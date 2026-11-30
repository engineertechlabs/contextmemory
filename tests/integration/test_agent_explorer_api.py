"""Integration tests for Milestone 7.6 Agent & Session Explorer API."""

from __future__ import annotations

import concurrent.futures
import json
import socket
import statistics
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.app import create_dashboard_app
from context_memory.storage.repositories.tasks import TaskRepository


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


@pytest.fixture
def ag_server(tmp_path: Path):
    db_path = tmp_path / "agents_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # Project A: multi-agent workflow with sessions, tasks, checkpoints, handoff, secret metadata
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "app.py").write_text('"""App module."""\ndef main():\n    return 1\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    init_a = cm.sessions.initialize_session(
        root_path=str(proj_a),
        task_description="Build auth layer",
        agent_name="PlannerAgent",
        client_id="planner-1",
    )
    agent1_id = init_a["agent"]["id"]
    sess1_id = init_a["session"]["id"]

    # Inject sensitive metadata to verify redaction
    cm.session_repo.upsert_agent(
        name="PlannerAgent",
        client_id="planner-1",
        project_id=pid_a,
        capabilities=init_a["agent"]["capabilities"],
        metadata={"api_key": "sk-secret1234567890abcdef", "env": "dev"},
    )

    task1 = cm.tasks.start(
        project_id=pid_a,
        description="Implement JWT verification",
        session_id=sess1_id,
        agent_id=agent1_id,
        related_files=["app.py"],
    )
    task1_id = task1["id"]

    cp1 = cm.tasks.checkpoint(
        task_id=task1_id,
        summary="Completed initial token parser",
        completed_work=["Parsed header"],
        pending_work=["Verify signature"],
        modified_files=["app.py"],
        implementation_state="token=Bearer abcdef1234567890",
        checkpoint_status="paused",
    )
    cp1_id = cp1["checkpoint"]["id"]

    # Second task (completed)
    task2 = cm.tasks.start(
        project_id=pid_a,
        description="Setup config",
        session_id=sess1_id,
        agent_id=agent1_id,
    )
    cm.tasks.complete(task2["id"], summary="Config done")

    # Cross-agent handoff from PlannerAgent -> ImplementerAgent
    ho_res = cm.sessions.handoff(
        project_id=pid_a,
        to_agent_name="ImplementerAgent",
        to_client_id="impl-1",
        from_session_id=sess1_id,
        task_description="Finish JWT verification",
    )
    agent2_id = ho_res["target_agent"]["id"]
    sess2_id = ho_res["new_session"]["id"]

    # Completed session on Project A
    sess3 = cm.sessions.start_session(
        project_id=pid_a,
        task_title="Completed review",
        agent_name="ImplementerAgent",
        client_id="impl-1",
    )
    cm.sessions.complete(sess3["session_id"])

    # Project B: empty project
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    # Project C: large dataset (200 sessions, 500 tasks, 500 checkpoints)
    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]
    reg_c = cm.sessions.register_agent(project_id=pid_c, agent_name="PerfAgent", client_id="perf-1")
    perf_agent_id = reg_c["id"]
    trepo = TaskRepository(cm.db)
    with cm.db.transaction() as conn:
        for i in range(200):
            conn.execute(
                "INSERT INTO sessions (id, project_id, agent_id, task_title, status, started_at) VALUES (?, ?, ?, ?, 'active', ?)",
                (f"perf-sess-{i}", pid_c, perf_agent_id, f"Perf session {i}", f"2026-11-22T10:{i % 60:02d}:00+00:00"),
            )
        for i in range(500):
            conn.execute(
                """
                INSERT INTO tasks (id, project_id, agent_id, session_id, description, status, started_at, updated_at, related_files, decisions_made, checkpoint_ids)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', '[]')
                """,
                (
                    f"perf-task-{i}",
                    pid_c,
                    perf_agent_id,
                    f"perf-sess-{i % 200}",
                    f"Perf task {i}",
                    "completed" if i % 2 == 0 else "active",
                    "2026-11-22T10:00:00+00:00",
                    f"2026-11-22T11:{i % 60:02d}:00+00:00",
                ),
            )
            conn.execute(
                "INSERT INTO task_checkpoints (id, session_id, task_id, agent_id, summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    f"perf-cp-{i}",
                    f"perf-sess-{i % 200}",
                    f"perf-task-{i}",
                    perf_agent_id,
                    f"Perf checkpoint {i}",
                    f"2026-11-22T11:{i % 60:02d}:00+00:00",
                ),
            )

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

    yield {
        "base": base,
        "pid_a": pid_a,
        "pid_b": pid_b,
        "pid_c": pid_c,
        "agent1_id": agent1_id,
        "agent2_id": agent2_id,
        "sess1_id": sess1_id,
        "sess2_id": sess2_id,
        "sess3_id": sess3["session_id"],
        "task1_id": task1_id,
        "cp1_id": cp1_id,
    }
    server.should_exit = True
    thread.join(timeout=3)
    cm.shutdown()


def test_agent_listing_capabilities_connectivity_and_secrets(ag_server):
    base = ag_server["base"]
    pid = ag_server["pid_a"]

    code, stats = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/statistics")
    assert code == 200
    assert stats["total_agents"] == 2
    assert stats["active_agents"] == 2
    assert stats["total_sessions"] == 3
    assert stats["total_handoffs"] >= 1

    code, lst = _http_req(f"{base}/api/dashboard/projects/{pid}/agents")
    assert code == 200
    assert lst["total"] == 2
    planner = next(a for a in lst["items"] if a["id"] == ag_server["agent1_id"])
    assert planner["connectivity"] == "unverified"  # Never falsely marked online
    assert planner["status"] == "active"
    assert planner["capabilities"]
    assert planner["metadata"]["api_key"] == "[REDACTED]"
    assert planner["metadata"]["env"] == "dev"

    code, det = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/{ag_server['agent1_id']}")
    assert code == 200
    assert det["agent"]["id"] == ag_server["agent1_id"]
    assert det["performance"]["tasks_completed"] >= 1
    assert det["performance"]["measured_tokens_total"] is None  # Never fabricated
    assert any(cp["implementation_state"] == "[REDACTED]" for cp in det["recent_checkpoints"])

    code, act = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/{ag_server['agent1_id']}/activity")
    assert code == 200
    assert "items" in act


def test_sessions_tasks_checkpoints_and_operational_actions(ag_server):
    base = ag_server["base"]
    pid = ag_server["pid_a"]
    sess1_id = ag_server["sess1_id"]
    sess3_id = ag_server["sess3_id"]
    task1_id = ag_server["task1_id"]

    code, sess_list = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/sessions")
    assert code == 200
    by_id = {s["id"]: s for s in sess_list["items"]}
    assert by_id[sess3_id]["status"] == "completed"
    assert by_id[sess1_id]["status"] == "active"

    # Restore session -> updates effective status + records timeline event
    code, rest = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/sessions/{sess1_id}/restore", method="POST")
    assert code == 200
    assert rest["restoration_status"] == "restored"

    code, sdet = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/sessions/{sess1_id}")
    assert code == 200
    assert sdet["session"]["status"] == "restored"
    assert sdet["context_state"]["restoration_status"] == "restored"
    assert sdet["context_state"]["latest_fingerprint"]

    # Checkpoints preserved & redacted
    code, cps = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/sessions/{sess1_id}/checkpoints")
    assert code == 200
    assert cps["total"] >= 1
    assert cps["items"][0]["checkpoint_type"] == "handoff"  # Linked to handoff

    # Task filtering & lifecycle (resume + cancel)
    code, t_int = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/tasks?status=interrupted")
    assert code == 200
    assert any(t["id"] == task1_id for t in t_int["items"])

    code, res_t = _http_req(f"{base}/api/dashboard/projects/{pid}/agents/tasks/{task1_id}/resume", method="POST")
    assert code == 200
    assert res_t["task"]["status"] == "active"

    code, can_t = _http_req(
        f"{base}/api/dashboard/projects/{pid}/agents/tasks/{task1_id}/cancel",
        method="POST",
        body={"reason": "Superseded in test"},
    )
    assert code == 200
    assert can_t["status"] == "cancelled"

    # Timeline integration check
    code, tl = _http_req(f"{base}/api/dashboard/projects/{pid}/timeline?limit=50")
    assert code == 200
    ev_types = {e["event_type"] for e in tl["items"]}
    assert {"session_restored", "task_resumed", "task_cancelled"}.issubset(ev_types)


def test_handoffs_isolation_errors_and_perf(ag_server):
    base = ag_server["base"]
    pid_a = ag_server["pid_a"]
    pid_b = ag_server["pid_b"]
    pid_c = ag_server["pid_c"]

    # Handoff listing & detail
    code, hos = _http_req(f"{base}/api/dashboard/projects/{pid_a}/agents/handoffs")
    assert code == 200
    assert hos["total"] >= 1
    hid = hos["items"][0]["id"]
    assert hos["items"][0]["from_agent_id"] == ag_server["agent1_id"]
    assert hos["items"][0]["to_agent_id"] == ag_server["agent2_id"]

    code, hdet = _http_req(f"{base}/api/dashboard/projects/{pid_a}/agents/handoffs/{hid}")
    assert code == 200
    assert hdet["checkpoint"] is not None
    assert hdet["checkpoint"]["id"] in {ag_server["cp1_id"], hdet["checkpoint_id"]}
    assert hdet["context_package"] is not None

    # Empty project & strict isolation
    code, b_agents = _http_req(f"{base}/api/dashboard/projects/{pid_b}/agents")
    assert code == 200
    assert b_agents["total"] == 0

    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/agents/{ag_server['agent1_id']}")
    assert code == 404
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/agents/sessions/{ag_server['sess1_id']}")
    assert code == 404
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/agents/sessions/missing-session")
    assert code == 404

    # Concurrency
    urls = [
        f"{base}/api/dashboard/projects/{pid_a}/agents",
        f"{base}/api/dashboard/projects/{pid_a}/agents/sessions",
        f"{base}/api/dashboard/projects/{pid_a}/agents/tasks",
        f"{base}/api/dashboard/projects/{pid_a}/agents/handoffs",
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_http_req, urls * 3))
    assert all(c == 200 for c, _ in results)

    # Large dataset perf (500 tasks, 200 sessions, 500 checkpoints)
    lat_tasks: list[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        c, p = _http_req(f"{base}/api/dashboard/projects/{pid_c}/agents/tasks?limit=50&offset=0")
        assert c == 200 and p["total"] == 500 and p["has_more"] is True
        lat_tasks.append((time.perf_counter() - t0) * 1000)
    t0 = time.perf_counter()
    c, ps = _http_req(f"{base}/api/dashboard/projects/{pid_c}/agents/sessions?limit=50&offset=0")
    sess_ms = (time.perf_counter() - t0) * 1000
    assert c == 200 and ps["total"] == 200
    print(f"\n[M7.6 PERF 500 tasks/200 sessions] task_median={statistics.median(lat_tasks):.2f}ms, session_list={sess_ms:.2f}ms")
    assert statistics.median(lat_tasks) < 250.0


def test_agent_explorer_frontend_assets_served(ag_server):
    base = ag_server["base"]
    code, html = _http_req(f"{base}/")
    assert code == 200
    assert "nav-agents" in html
    assert "agents-view" in html
    assert "/static/agents.js?v=7.6.0" in html

    code, js = _http_req(f"{base}/static/agents.js?v=7.6.0")
    assert code == 200
    assert "AgentsExplorer" in js
