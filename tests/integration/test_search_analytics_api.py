"""Integration tests for Milestone 7.8 Search Analytics & Context Retrieval Observatory."""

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
from context_memory.storage.repositories.intelligence import IntelligenceRepository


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
def sa_server(tmp_path: Path):
    db_path = tmp_path / "analytics_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    irepo = IntelligenceRepository(cm.db)

    # Project A: indexed code, memories, retrievals, cache miss + hit, zero-result query, secret query redaction
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "auth.py").write_text('"""Auth module."""\ndef verify_jwt(token):\n    return True\n', encoding="utf-8")
    (proj_a / "unrelated.py").write_text('"""Unrelated."""\ndef noop():\n    return 0\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    cm.memory_repo.create(
        project_id=pid_a,
        category="Architecture",
        title="JWT auth architecture",
        content="Use verify_jwt in auth.py for stateless authentication.",
        source_type="agent",
    )

    sess = cm.sessions.start_session(pid_a, "Verify auth", agent_name="SearchAgent", client_id="sa-1")
    # 1. Normal retrieval
    cm.context.retrieve(
        pid_a,
        "verify_jwt authentication",
        session_id=sess["session_id"],
        agent_id=sess["agent_id"],
    )
    # 2. Prepare context -> miss_prepared, then hit
    cm.context.prepare_context(pid_a, "JWT auth architecture", irepo, session_id=sess["session_id"], agent_id=sess["agent_id"])
    cm.context.prepare_context(pid_a, "JWT auth architecture", irepo, session_id=sess["session_id"], agent_id=sess["agent_id"])
    # 3. Query with secret -> must be redacted in query_preview
    cm.context.retrieve(pid_a, "check auth with api_key=sk-secret1234567890abcdef")

    # Project B: empty project
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    # Project C: 500 retrieval events for performance & P95 test
    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]
    with cm.db.transaction() as conn:
        for i in range(500):
            conn.execute(
                """
                INSERT INTO retrieval_events (
                    id, project_id, query_fingerprint, query_preview, normalized_query,
                    intent, outcome, cache_status, duration_ms, fts_ms, ranking_ms, assembly_ms,
                    candidate_count, selected_count, excluded_count, memory_count, file_count,
                    duplicates_suppressed, context_budget, estimated_tokens, started_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, 'general', ?, ?, ?, 2.0, 1.0, 1.0, 10, ?, 2, 3, 2, 0, 4000, 350, ?, ?)
                """,
                (
                    f"perf-ret-{i}",
                    pid_c,
                    f"fp-{i % 50}",
                    f"perf query {i}",
                    f"perf query {i}",
                    "empty" if i % 10 == 0 else "success",
                    "hit" if i % 3 == 0 else "miss",
                    float((i % 100) + 1),
                    0 if i % 10 == 0 else 5,
                    f"2026-11-22T12:{i % 60:02d}:00+00:00",
                    f"2026-11-22T12:{i % 60:02d}:01+00:00",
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


def test_analytics_overview_retrievals_ranking_and_privacy(sa_server):
    base = sa_server["base"]
    pid_a = sa_server["pid_a"]
    pid_b = sa_server["pid_b"]

    # Empty project
    code, ov_b = _http_req(f"{base}/api/dashboard/projects/{pid_b}/analytics/overview")
    assert code == 200
    assert ov_b["retrieval_activity"]["total_requests"] == 0
    assert ov_b["token_analytics"]["measured_tokens_injected"] is None

    # Project A overview
    code, ov_a = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/overview")
    assert code == 200
    assert ov_a["retrieval_activity"]["total_requests"] >= 4
    assert ov_a["context_preparation"]["cache_hits"] >= 1
    assert ov_a["token_analytics"]["estimated_tokens_prepared"] > 0
    assert ov_a["token_analytics"]["measured_tokens_injected"] is None  # Never fabricated

    # Retrievals listing & secret redaction
    code, rets = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals")
    assert code == 200
    assert rets["total"] >= 4
    previews = " ".join(r["query_preview"] for r in rets["items"])
    assert "sk-secret1234567890abcdef" not in previews
    assert "[REDACTED]" in previews

    rid = next(r["id"] for r in rets["items"] if "verify_jwt" in r["query_preview"])
    code, det = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals/{rid}")
    assert code == 200 and det["id"] == rid

    code, rank = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals/{rid}/ranking")
    assert code == 200
    assert len(rank["pipeline_stages"]) >= 4
    assert "freshness_weight" in rank["ranking_formula"]

    # Feedback
    code, fb = _http_req(
        f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals/{rid}/feedback",
        method="POST",
        body={"rating": "relevant", "note": "Found auth.py"},
    )
    assert code == 200 and fb["feedback_rating"] == "relevant"

    # Isolation
    code, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/analytics/retrievals/{rid}")
    assert code == 404


def test_diagnostics_packages_cache_perf_and_assets(sa_server):
    base = sa_server["base"]
    pid_a = sa_server["pid_a"]
    pid_c = sa_server["pid_c"]

    # Unrecorded diagnostic query with secret redaction
    code, before = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals")
    count_before = before["total"]
    code, diag = _http_req(
        f"{base}/api/dashboard/projects/{pid_a}/analytics/diagnostics/run",
        method="POST",
        body={"query": "verify_jwt api_key=sk-diagsecret999999999", "record": False},
    )
    assert code == 200
    assert diag["recorded"] is False
    assert "sk-diagsecret999999999" not in diag["query_preview"]
    assert len(diag["pipeline_stages"]) >= 4

    code, after = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/retrievals")
    assert after["total"] == count_before  # Unrecorded diagnostic did not pollute history

    # Context packages & cache analytics
    code, pkgs = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/context-packages")
    assert code == 200 and pkgs["total"] >= 1
    pkg_id = pkgs["items"][0]["id"]
    code, pkg_det = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/context-packages/{pkg_id}")
    assert code == 200 and pkg_det["id"] == pkg_id

    code, cache = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/cache")
    assert code == 200 and cache["cache_hits"] >= 1

    # Explicit benchmark
    code, bench = _http_req(f"{base}/api/dashboard/projects/{pid_a}/analytics/benchmarks/run", method="POST", body={"query": "verify_jwt"})
    assert code == 200 and bench["iterations"] == 5

    # P95, quality, concurrency, and perf on 500 events
    code, ov_c = _http_req(f"{base}/api/dashboard/projects/{pid_c}/analytics/overview")
    assert code == 200 and ov_c["retrieval_activity"]["p95_latency_ms"] >= 90.0
    code, qual_c = _http_req(f"{base}/api/dashboard/projects/{pid_c}/analytics/quality")
    assert code == 200 and qual_c["zero_result_count"] == 50

    urls = [
        f"{base}/api/dashboard/projects/{pid_c}/analytics/overview",
        f"{base}/api/dashboard/projects/{pid_c}/analytics/retrievals?limit=50&offset=0",
        f"{base}/api/dashboard/projects/{pid_c}/analytics/performance",
        f"{base}/api/dashboard/projects/{pid_c}/analytics/tokens",
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_http_req, urls * 3))
    assert all(c == 200 for c, _ in results)

    lat: list[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        c, p = _http_req(f"{base}/api/dashboard/projects/{pid_c}/analytics/retrievals?limit=50&offset=0")
        assert c == 200 and p["total"] == 500 and p["has_more"] is True
        lat.append((time.perf_counter() - t0) * 1000)
    print(f"\n[M7.8 PERF 500 retrievals] list_median={statistics.median(lat):.2f}ms")
    assert statistics.median(lat) < 200.0

    # Frontend assets
    code, html = _http_req(f"{base}/")
    assert code == 200 and "nav-analytics" in html and "analytics-view" in html and "/static/analytics.js?v=7.8.0" in html
    code, js = _http_req(f"{base}/static/analytics.js?v=7.8.0")
    assert code == 200 and "SearchAnalyticsObservatory" in js
