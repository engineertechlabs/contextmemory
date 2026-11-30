"""Integration tests for Milestone 7.4 Decisions Explorer & Decision History API."""

from __future__ import annotations

import concurrent.futures
import json
import socket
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
        with urllib.request.urlopen(req, timeout=8.0) as resp:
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
def dec_server(tmp_path: Path):
    db_path = tmp_path / "decisions_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "db.py").write_text('"""SQLite wrapper."""\n\ndef connect():\n    return None\n', encoding="utf-8")
    (proj_a / "api.py").write_text('"""API server."""\n\ndef serve():\n    return True\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    (proj_c / "m.py").write_text("x = 1\n", encoding="utf-8")
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]

    app = create_dashboard_app(cm_app=cm)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            c, _ = _http_req(f"{base}/api/dashboard/system/status")
            if c == 200:
                break
        except Exception:
            time.sleep(0.05)

    yield {"base": base, "pid_a": pid_a, "pid_b": pid_b, "pid_c": pid_c, "proj_a": proj_a, "cm": cm}

    srv.should_exit = True
    t.join(timeout=3.0)
    cm.db.close()


def test_decisions_crud_filtering_search_and_evidence(dec_server):
    base = dec_server["base"]
    pid = dec_server["pid_a"]

    c1, d1 = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions",
        method="POST",
        body={
            "title": "Use SQLite WAL mode",
            "statement": "Use SQLite with WAL mode for local persistence.",
            "decision_category": "Database Design",
            "status": "proposed",
            "problem_context": "Need concurrent reads during indexing.",
            "rationale": "Zero external infrastructure.",
            "alternatives": [{"title": "PostgreSQL", "rejection_reason": "External daemon required"}],
            "consequences": {"positive": "Single-file portability", "trade_offs": "Single-writer lock"},
            "source_paths": ["db.py"],
        },
    )
    assert c1 == 200
    assert d1["status"] == "proposed"
    assert d1["decision_category"] == "Database Design"
    assert d1["sources"][0]["relative_path"] == "db.py"
    assert d1["sources"][0]["hash_matches"] is True

    # Edit proposed decision
    c_upd, d1_u = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}",
        method="PATCH",
        body={"title": "Use SQLite WAL mode (v1)", "importance": 5},
    )
    assert c_upd == 200
    assert d1_u["title"] == "Use SQLite WAL mode (v1)"
    assert d1_u["importance"] == 5

    # Stats, listing, category/status filter, search
    c_st, stats = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions/statistics")
    assert c_st == 200
    assert stats["total_decisions"] == 1
    assert stats["proposed_count"] == 1

    c_lst, lst = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions?category=Database%20Design&status=proposed")
    assert c_lst == 200
    assert len(lst["items"]) == 1

    c_srch, srch = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions/search?q=SQLite%20WAL")
    assert c_srch == 200
    assert srch["items"][0]["id"] == d1["id"]


def test_decisions_lifecycle_supersession_conflict_and_freshness(dec_server):
    base = dec_server["base"]
    pid = dec_server["pid_a"]
    cm = dec_server["cm"]

    _, d1 = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions",
        method="POST",
        body={
            "title": "Decision A: Use SQLite",
            "statement": "Store everything in SQLite.",
            "decision_category": "Database Design",
            "status": "proposed",
            "source_paths": ["db.py"],
        },
    )
    _, d2 = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions",
        method="POST",
        body={
            "title": "Decision B: Hybrid Engine",
            "statement": "Support project-specific storage engines.",
            "decision_category": "Database Design",
            "status": "active",
            "source_paths": ["api.py"],
        },
    )

    # Valid transition: proposed -> active
    c_tr1, d1_act = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/transition",
        method="POST",
        body={"to_status": "active", "reason": "Approved"},
    )
    assert c_tr1 == 200
    assert d1_act["status"] == "active"

    # Link conflict -> conflicting, then resolve -> active
    c_conf, d1_conf = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/conflict",
        method="POST",
        body={"conflicting_decision_id": d2["id"], "reason": "Overlapping scope"},
    )
    assert c_conf == 200
    assert d1_conf["status"] == "conflicting"

    c_res, d1_res = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/resolve-conflict",
        method="POST",
        body={"resolution_status": "active", "reason": "Scoped to local mode"},
    )
    assert c_res == 200
    assert d1_res["status"] == "active"

    # Supersede d1 with d2
    c_sup, d1_sup = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/supersede",
        method="POST",
        body={"superseding_decision_id": d2["id"], "reason": "Replaced by hybrid architecture"},
    )
    assert c_sup == 200
    assert d1_sup["status"] == "superseded"
    assert d1_sup["superseded_by_id"] == d2["id"]

    # Invalid transition: superseded -> active (409) and editing superseded (409)
    c_inv, _ = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/transition",
        method="POST",
        body={"to_status": "active"},
    )
    assert c_inv == 409
    c_edit_sup, _ = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}",
        method="PATCH",
        body={"title": "Overwrite"},
    )
    assert c_edit_sup == 409

    # History & supersession chain preserved
    c_hist, hist = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/history")
    assert c_hist == 200
    assert len(hist["events"]) >= 4
    assert [n["id"] for n in hist["supersession_chain"]] == [d1["id"], d2["id"]]

    # Relationships
    c_rel, rels = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions/{d1['id']}/relationships")
    assert c_rel == 200
    assert rels["superseded_by"][0]["id"] == d2["id"]
    assert rels["affected_components"][0]["relative_path"] == "db.py"

    # Source freshness change on d2's file does NOT overwrite d2's active/historical status
    _, d3 = _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions",
        method="POST",
        body={
            "title": "Decision C: Historical API",
            "statement": "Initial API contract.",
            "decision_category": "API Design",
            "status": "active",
            "source_paths": ["api.py"],
        },
    )
    _http_req(
        f"{base}/api/dashboard/projects/{pid}/decisions/{d3['id']}/transition",
        method="POST",
        body={"to_status": "historical", "reason": "Archived"},
    )
    time.sleep(0.02)
    (dec_server["proj_a"] / "api.py").write_text('"""API v2."""\ndef serve():\n    return 2\n', encoding="utf-8")
    cm.projects.sync(pid, verification_mode="strict")

    _, d3_after = _http_req(f"{base}/api/dashboard/projects/{pid}/decisions/{d3['id']}")
    assert d3_after["status"] == "historical"
    assert d3_after["freshness"] == "stale"
    assert d3_after["sources"][0]["hash_matches"] is False


def test_decisions_isolation_empty_errors_concurrency_and_perf(dec_server):
    base = dec_server["base"]
    pid_a = dec_server["pid_a"]
    pid_b = dec_server["pid_b"]
    pid_c = dec_server["pid_c"]

    # Empty project
    c_emp, emp = _http_req(f"{base}/api/dashboard/projects/{pid_b}/decisions")
    assert c_emp == 200
    assert emp["total"] == 0

    # Isolation + 404
    _, d_a = _http_req(
        f"{base}/api/dashboard/projects/{pid_a}/decisions",
        method="POST",
        body={"title": "Iso", "statement": "Isolated decision", "status": "proposed"},
    )
    c_iso, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/decisions/{d_a['id']}")
    assert c_iso == 404
    c_404, _ = _http_req(f"{base}/api/dashboard/projects/unknown-pid/decisions")
    assert c_404 == 404

    # Concurrent lifecycle transitions on same decision: exactly 1 succeeds, others get 409
    def _activate():
        return _http_req(
            f"{base}/api/dashboard/projects/{pid_a}/decisions/{d_a['id']}/transition",
            method="POST",
            body={"to_status": "active"},
        )[0]

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        codes = list(ex.map(lambda _: _activate(), range(4)))
    assert codes.count(200) == 1
    assert codes.count(409) == 3

    # Large pagination & latency (250 decisions)
    cm = dec_server["cm"]
    from context_memory.storage.repositories.decisions import DecisionRepository
    drepo = DecisionRepository(cm.db)
    for i in range(250):
        drepo.create_decision(pid_c, title=f"Perf Decision {i}", statement=f"Statement {i} for scale testing.")

    t0 = time.perf_counter()
    c_p, pg = _http_req(f"{base}/api/dashboard/projects/{pid_c}/decisions?limit=25&offset=25")
    ms = (time.perf_counter() - t0) * 1000.0
    assert c_p == 200
    assert pg["total"] == 250
    assert len(pg["items"]) == 25
    assert pg["has_more"] is True
    print(f"\n[M7.4 PERF 250 decisions] list_ms={ms:.2f}")
    assert ms < 250.0


def test_decisions_frontend_assets_served(dec_server):
    base = dec_server["base"]
    c_h, html = _http_req(f"{base}/")
    assert c_h == 200
    assert "nav-decisions" in html
    assert "decisions-view" in html
    assert "/static/decisions.js?v=7.4.0" in html

    c_j, js = _http_req(f"{base}/static/decisions.js")
    assert c_j == 200
    assert "window.DecisionsExplorer" in js
