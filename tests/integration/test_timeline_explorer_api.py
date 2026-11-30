"""Integration tests for Milestone 7.5 Timeline Explorer & Project Activity History API."""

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
from context_memory.storage.repositories.decisions import DecisionRepository
from context_memory.storage.repositories.tasks import TaskRepository


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_get(url: str) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(url, timeout=8.0) as resp:
            raw = resp.read().decode("utf-8")
            ct = resp.headers.get("Content-Type", "")
            return resp.status, json.loads(raw) if "application/json" in ct else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


@pytest.fixture
def tl_server(tmp_path: Path):
    db_path = tmp_path / "timeline_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # Project A with rich multi-subsystem events
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "core.py").write_text('"""Core module."""\ndef run():\n    return 1\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    # File modification -> change_events
    time.sleep(0.02)
    (proj_a / "core.py").write_text('"""Core module v2."""\ndef run():\n    return 2\n', encoding="utf-8")
    cm.projects.sync(pid_a, verification_mode="strict")

    # Agent, session, task, decision, warning
    sess = cm.sessions.start_session(
        project_id=pid_a,
        task_title="Refactor core.py",
        agent_name="TestAgent",
        client_id="tl-agent-1",
    )
    agent_id = sess["agent_id"]
    session_id = sess["session_id"]
    task = TaskRepository(cm.db).create_task(
        project_id=pid_a,
        description="Update core logic",
        agent_id=agent_id,
        session_id=session_id,
        related_files=["core.py"],
    )
    task_id = task["id"]

    drepo = DecisionRepository(cm.db)
    dec = drepo.create_decision(
        pid_a,
        title="Use strict verification",
        statement="Use strict hash verification on sync.",
        source_paths=["core.py"],
    )
    dec_id = dec["id"]

    with cm.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO consistency_warnings (id, project_id, warning_type, severity, description, created_at)
            VALUES ('warn-1', ?, 'broken_dep', 'high', 'Missing module warning', '2026-11-23T01:00:00+00:00')
            """,
            (pid_a,),
        )

    # Project B: empty project
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    # Project C: large event dataset (1,500 events)
    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]
    with cm.db.transaction() as conn:
        for i in range(1500):
            ts = f"2026-11-{(i % 20) + 1:02d}T{(i % 24):02d}:00:00+00:00"
            conn.execute(
                """
                INSERT INTO timeline_events (id, project_id, event_type, entity_id, relative_path, title, details, created_at)
                VALUES (?, ?, ?, ?, ?, ?, '{}', ?)
                """,
                (f"ev-{i}", pid_c, "file_modified" if i % 2 == 0 else "sync_complete", f"ent-{i % 50}", f"src/mod_{i % 50}.py", f"Event {i}", ts),
            )

    app = create_dashboard_app(cm_app=cm)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            c, _ = _http_get(f"{base}/api/dashboard/system/status")
            if c == 200:
                break
        except Exception:
            time.sleep(0.05)

    yield {
        "base": base,
        "pid_a": pid_a,
        "pid_b": pid_b,
        "pid_c": pid_c,
        "agent_id": agent_id,
        "session_id": session_id,
        "task_id": task_id,
        "dec_id": dec_id,
        "cm": cm,
    }

    srv.should_exit = True
    t.join(timeout=3.0)
    cm.db.close()


def test_timeline_unified_listing_stats_filters_and_search(tl_server):
    base = tl_server["base"]
    pid = tl_server["pid_a"]

    c_st, stats = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/statistics")
    assert c_st == 200
    assert stats["total_events"] >= 6
    assert stats["file_changes"] >= 1
    assert stats["decision_events"] >= 1
    assert stats["agent_activities"] >= 2
    assert stats["warnings_count"] >= 1
    assert stats["earliest_timestamp"] is not None
    assert stats["latest_timestamp"] is not None

    c_flt, flt_opts = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/filters")
    assert c_flt == 200
    assert "files" in flt_opts["categories"]
    assert "filesystem_observed" in flt_opts["origins"]

    # Chronological listing (newest first)
    c_ls, lst = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline?limit=30")
    assert c_ls == 200
    timestamps = [e["timestamp"] for e in lst["items"]]
    assert timestamps == sorted(timestamps, reverse=True)

    # Provenance distinction: filesystem_observed vs agent_reported
    c_fs, fs_res = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline?origin=filesystem_observed")
    assert c_fs == 200
    assert all(e["provenance_origin"] == "filesystem_observed" for e in fs_res["items"])

    c_ag, ag_res = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline?origin=agent_reported")
    assert c_ag == 200
    assert all(e["provenance_origin"] == "agent_reported" for e in ag_res["items"])

    # Search
    c_sr, sr_res = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/search?q=core.py")
    assert c_sr == 200
    assert len(sr_res["items"]) >= 1


def test_timeline_detail_related_and_entity_histories(tl_server):
    base = tl_server["base"]
    pid = tl_server["pid_a"]

    _, lst = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline?category=files&limit=10")
    assert len(lst["items"]) >= 1
    ev_id = lst["items"][0]["event_id"]

    c_det, det = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/{ev_id}")
    assert c_det == 200
    assert det["event_id"] == ev_id

    c_rel, rel = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/{ev_id}/related")
    assert c_rel == 200
    assert rel["event_id"] == ev_id

    # File-centric, decision-centric, agent-centric, task-centric, session-centric histories
    c_f, f_hist = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/entities/file/core.py")
    assert c_f == 200
    assert f_hist["total"] >= 1

    c_d, d_hist = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/entities/decision/{tl_server['dec_id']}")
    assert c_d == 200
    assert d_hist["total"] >= 1

    c_a, a_hist = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/entities/agent/{tl_server['agent_id']}")
    assert c_a == 200
    assert a_hist["total"] >= 1

    c_t, t_hist = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/entities/task/{tl_server['task_id']}")
    assert c_t == 200
    assert t_hist["total"] >= 1

    c_s, s_hist = _http_get(f"{base}/api/dashboard/projects/{pid}/timeline/entities/session/{tl_server['session_id']}")
    assert c_s == 200
    assert s_hist["total"] >= 1


def test_timeline_isolation_empty_errors_concurrency_and_perf(tl_server):
    base = tl_server["base"]
    pid_a = tl_server["pid_a"]
    pid_b = tl_server["pid_b"]
    pid_c = tl_server["pid_c"]
    cm = tl_server["cm"]

    # Empty project
    c_emp, emp = _http_get(f"{base}/api/dashboard/projects/{pid_b}/timeline")
    assert c_emp == 200
    assert emp["total"] == 0

    # Isolation + 404
    _, lst_a = _http_get(f"{base}/api/dashboard/projects/{pid_a}/timeline?limit=5")
    ev_a = lst_a["items"][0]["event_id"]
    c_iso, _ = _http_get(f"{base}/api/dashboard/projects/{pid_b}/timeline/{ev_a}")
    assert c_iso == 404
    c_404, _ = _http_get(f"{base}/api/dashboard/projects/missing-pid/timeline")
    assert c_404 == 404

    # Concurrent event creation
    def _rec(i: int):
        return cm.intel_repo.record_timeline_event(pid_a, "concurrent_test", f"Concurrent event {i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(_rec, range(8)))

    # 1,500-event latency benchmark (first page, filtered, search, entity history)
    lat_page = []
    for _ in range(5):
        t0 = time.perf_counter()
        c_p, pg = _http_get(f"{base}/api/dashboard/projects/{pid_c}/timeline?limit=30&offset=0")
        lat_page.append((time.perf_counter() - t0) * 1000.0)
        assert c_p == 200
        assert len(pg["items"]) == 30

    t1 = time.perf_counter()
    c_flt, _ = _http_get(f"{base}/api/dashboard/projects/{pid_c}/timeline?category=files&limit=30")
    flt_ms = (time.perf_counter() - t1) * 1000.0
    assert c_flt == 200

    t2 = time.perf_counter()
    c_sr, sr = _http_get(f"{base}/api/dashboard/projects/{pid_c}/timeline/search?q=mod_12")
    sr_ms = (time.perf_counter() - t2) * 1000.0
    assert c_sr == 200
    assert len(sr["items"]) >= 1

    med_ms = statistics.median(lat_page)
    p95_ms = sorted(lat_page)[-1]
    print(f"\n[M7.5 PERF 1500 events] page_median={med_ms:.2f}ms, page_p95={p95_ms:.2f}ms, filter={flt_ms:.2f}ms, search={sr_ms:.2f}ms")
    assert p95_ms < 250.0


def test_timeline_frontend_assets_served(tl_server):
    base = tl_server["base"]
    c_h, html = _http_get(f"{base}/")
    assert c_h == 200
    assert "nav-timeline" in html
    assert "timeline-view" in html
    assert "/static/timeline.js?v=7.5.0" in html

    c_j, js = _http_get(f"{base}/static/timeline.js")
    assert c_j == 200
    assert "window.TimelineExplorer" in js
