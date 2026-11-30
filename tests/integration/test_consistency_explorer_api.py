"""Integration tests for Milestone 7.7 Consistency & Project Health Explorer API."""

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
def con_server(tmp_path: Path):
    db_path = tmp_path / "consistency_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # Project A: broken relative import, external unresolved import, outdated checkpoint, doc-code drift, conflicting decisions
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "helper.py").write_text('"""Helper."""\ndef old_helper_fn():\n    return 1\n', encoding="utf-8")
    (proj_a / "main.py").write_text(
        '"""Main."""\nimport requests\nfrom .missing_mod import something\nfrom .helper import old_helper_fn\n',
        encoding="utf-8",
    )
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    # Create checkpoint on helper.py, then modify helper.py to trigger outdated_checkpoint + doc_code_drift
    sess = cm.sessions.start_session(project_id=pid_a, task_title="Refactor helper", agent_name="AgentA", client_id="a1")
    task = cm.tasks.start(pid_a, "Update helper", session_id=sess["session_id"], agent_id=sess["agent_id"], related_files=["helper.py"])
    cm.tasks.checkpoint(task["id"], "Captured helper baseline", modified_files=["helper.py"])

    cm.memory_repo.create(
        project_id=pid_a,
        category="Documentation",
        title="Helper docs",
        content="Call old_helper_fn for legacy behavior.",
        source_type="explicit",
    )
    cm.memory_repo.create(
        project_id=pid_a,
        category="Decisions",
        title="Cache policy A",
        content="Always enable aggressive memory caching across database layers.",
        source_type="explicit",
    )
    cm.memory_repo.create(
        project_id=pid_a,
        category="Decisions",
        title="Cache policy B",
        content="Never enable aggressive memory caching across database layers.",
        source_type="explicit",
    )

    time.sleep(0.02)
    (proj_a / "helper.py").write_text('"""Helper v2."""\ndef new_helper_fn():\n    return 2\n', encoding="utf-8")
    cm.projects.sync(pid_a, verification_mode="strict")

    # Project B: empty healthy project
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    # Project C: 500 warnings for performance benchmark
    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]
    with cm.db.transaction() as conn:
        for i in range(500):
            conn.execute(
                """
                INSERT INTO consistency_warnings (
                    id, project_id, warning_key, warning_type, severity, description,
                    affected_sources, evidence, confidence, suggested_investigation, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, '["src/a.py"]', 'ev', 0.85, 'fix', 'open', ?)
                """,
                (
                    f"perf-w-{i}",
                    pid_c,
                    f"key-{i}",
                    "broken_dependency" if i % 3 == 0 else "documentation_code_drift",
                    "high" if i % 4 == 0 else "medium",
                    f"Perf warning {i}",
                    f"2026-11-22T12:{i % 60:02d}:00+00:00",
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

    yield {"base": base, "pid_a": pid_a, "pid_b": pid_b, "pid_c": pid_c, "proj_a": proj_a, "cm": cm}
    server.should_exit = True
    thread.join(timeout=3)
    cm.shutdown()


def test_health_assessment_warnings_and_lifecycle(con_server):
    base = con_server["base"]
    pid_a = con_server["pid_a"]
    pid_b = con_server["pid_b"]

    # Empty project -> healthy
    code, hb = _http_req(f"{base}/api/dashboard/projects/{pid_b}/consistency/health")
    assert code == 200
    assert hb["health_status"] == "healthy"
    assert hb["statistics"]["total_warnings"] == 0

    # Trigger health assessment on Project A
    code, ha = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/assess", method="POST")
    assert code == 200
    assert ha["health_status"] == "degraded"
    assert ha["statistics"]["broken_dependencies"] >= 1
    assert ha["statistics"]["outdated_checkpoints"] >= 1
    assert ha["statistics"]["conflicting_decisions"] >= 1
    assert ha["statistics"]["documentation_code_drift"] >= 1
    assert ha["statistics"]["external_unresolved_imports"] >= 1  # External 'requests' tracked separately

    # Re-run assessment -> no duplicate warnings created
    total_before = ha["statistics"]["total_warnings"]
    code, ha2 = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/assess", method="POST")
    assert code == 200
    assert ha2["statistics"]["total_warnings"] == total_before

    # History has 2 snapshots
    code, hist = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/health/history")
    assert code == 200
    assert hist["total"] == 2

    # Filtering, sorting, detail, and related entities
    code, lst = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency?severity=high&warning_type=broken_dependency")
    assert code == 200
    assert lst["total"] >= 1
    wid = lst["items"][0]["id"]

    code, wdet = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}")
    assert code == 200
    assert wdet["id"] == wid

    code, wrel = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}/related")
    assert code == 200
    assert "files" in wrel and "dependencies" in wrel

    # Lifecycle: acknowledge -> resolve -> reopen on next assessment (since broken dep still exists!)
    code, ack = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}/acknowledge", method="POST", body={"note": "Investigating"})
    assert code == 200 and ack["status"] == "acknowledged"

    code, res = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}/resolve", method="POST", body={"note": "Claimed fixed"})
    assert code == 200 and res["status"] == "resolved"

    # Re-run assessment: broken dep still exists -> automatically reopened!
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/assess", method="POST")
    assert code == 200
    code, wdet2 = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}")
    assert code == 200 and wdet2["status"] == "reopened"

    # Dismiss -> preserved across future assessments
    code, dis = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}/dismiss", method="POST", body={"reason": "Intentional test"})
    assert code == 200 and dis["status"] == "dismissed"
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/assess", method="POST")
    assert code == 200
    code, wdet3 = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}")
    assert code == 200 and wdet3["status"] == "dismissed"

    # Invalid transition (dismissed -> acknowledged) returns 400
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/warnings/{wid}/acknowledge", method="POST")
    assert code == 400

    # Isolation: Project B cannot see Project A warning
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/consistency/warnings/{wid}")
    assert code == 404

    # Knowledge consistency & recent changes
    code, kc = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/knowledge")
    assert code == 200 and "items" in kc
    code, ch = _http_req(f"{base}/api/dashboard/projects/{pid_a}/consistency/changes")
    assert code == 200 and len(ch["consistency_events"]) >= 1


def test_consistency_concurrency_perf_and_assets(con_server):
    base = con_server["base"]
    pid_c = con_server["pid_c"]

    urls = [
        f"{base}/api/dashboard/projects/{pid_c}/consistency?limit=50&offset=0",
        f"{base}/api/dashboard/projects/{pid_c}/consistency/statistics",
        f"{base}/api/dashboard/projects/{pid_c}/consistency/health",
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_http_req, urls * 3))
    assert all(c == 200 for c, _ in results)

    lat: list[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        c, p = _http_req(f"{base}/api/dashboard/projects/{pid_c}/consistency?limit=50&offset=0")
        assert c == 200 and p["total"] == 500 and p["has_more"] is True
        lat.append((time.perf_counter() - t0) * 1000)
    print(f"\n[M7.7 PERF 500 warnings] list_median={statistics.median(lat):.2f}ms")
    assert statistics.median(lat) < 200.0

    code, html = _http_req(f"{base}/")
    assert code == 200 and "nav-consistency" in html and "consistency-view" in html and "/static/consistency.js?v=7.7.0" in html
    code, js = _http_req(f"{base}/static/consistency.js?v=7.7.0")
    assert code == 200 and "ConsistencyExplorer" in js
