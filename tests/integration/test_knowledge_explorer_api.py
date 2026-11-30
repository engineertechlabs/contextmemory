"""Integration tests for Milestone 7.3 Knowledge Explorer & Explicit Memory Management API."""

from __future__ import annotations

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
def know_server(tmp_path: Path):
    db_path = tmp_path / "know_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # Project A: extracted knowledge + explicit memories + stale evidence + historical decision
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "arch.md").write_text("# Architecture\n\n## Decisions\nUse SQLite WAL mode for concurrent reads.\n", encoding="utf-8")
    (proj_a / "engine.py").write_text('"""Core ranking engine."""\ndef rank_items(items):\n    return items\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]

    # Explicit memories linked to engine.py
    m_dec = cm.memories.save_memory(
        pid_a,
        "Decisions",
        "Keep SQLite FTS5",
        "All full-text search must use SQLite FTS5 without external vector DB.",
        source_references=[{"relative_path": "engine.py", "source_location": "L1-L3"}],
        importance=5,
    )
    m_impl = cm.memories.save_memory(
        pid_a,
        "Implementation",
        "Ranking pipeline",
        "rank_items preserves deterministic ordering.",
        source_references=[{"relative_path": "engine.py", "source_location": "L2"}],
        importance=4,
    )

    # Modify engine.py and incremental sync to produce historical_decision & stale_evidence
    time.sleep(0.02)
    (proj_a / "engine.py").write_text('"""Core ranking engine v2."""\ndef rank_items(items):\n    return sorted(items)\n', encoding="utf-8")
    cm.projects.sync(pid_a, verification_mode="strict")

    # Project B: empty project
    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    # Project C: large knowledge set (500 entries) for pagination & latency
    proj_c = tmp_path / "proj_c"
    proj_c.mkdir()
    (proj_c / "mod.py").write_text("x = 1\n", encoding="utf-8")
    pid_c = cm.projects.initialize(str(proj_c))["project_id"]
    for i in range(500):
        cm.memories.save_memory(
            pid_c,
            "Implementation" if i % 2 == 0 else "Architecture",
            f"Knowledge entry {i}",
            f"Detailed specification for module component {i} with SQLite indexing.",
            importance=(i % 5) + 1,
        )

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

    yield {
        "base": base,
        "pid_a": pid_a,
        "pid_b": pid_b,
        "pid_c": pid_c,
        "m_dec_id": m_dec["id"],
        "m_impl_id": m_impl["id"],
        "cm": cm,
    }

    srv.should_exit = True
    t.join(timeout=3.0)
    cm.db.close()


def test_knowledge_listing_stats_filters_and_search(know_server):
    base = know_server["base"]
    pid = know_server["pid_a"]

    code, stats = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/statistics")
    assert code == 200
    assert stats["total_entries"] >= 2
    assert stats["explicit_count"] == 2
    assert stats["stale_count"] >= 2
    assert stats["by_category"]["Decisions"] >= 1

    # Combined filters
    c_filt, filt = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge?origin=explicit&category=Decisions")
    assert c_filt == 200
    assert len(filt["items"]) == 1
    assert filt["items"][0]["status_badge"] == "historical_decision"

    # Search relevance
    c_srch, srch = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/search?q=SQLite%20FTS5")
    assert c_srch == 200
    assert any(item["id"] == know_server["m_dec_id"] for item in srch["items"])


def test_knowledge_detail_provenance_relationships_and_source_lookup(know_server):
    base = know_server["base"]
    pid = know_server["pid_a"]
    dec_id = know_server["m_dec_id"]
    impl_id = know_server["m_impl_id"]

    # Historical decision vs stale evidence
    c_dec, d_dec = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/{dec_id}")
    assert c_dec == 200
    assert d_dec["status_badge"] == "historical_decision"
    assert d_dec["sources"][0]["relative_path"] == "engine.py"
    assert d_dec["sources"][0]["hash_matches"] is False

    c_impl, d_impl = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/{impl_id}")
    assert c_impl == 200
    assert d_impl["status_badge"] == "stale_evidence"

    # Relationships (shared source file)
    c_rel, rels = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/{dec_id}/relationships")
    assert c_rel == 200
    assert len(rels["source_files"]) == 1
    file_id = rels["source_files"][0]["file_id"]
    assert any(rm["id"] == impl_id for rm in rels["related_memories"])

    # Source-file lookup
    c_src, src_res = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/sources/{file_id}")
    assert c_src == 200
    assert src_res["relative_path"] == "engine.py"
    assert {i["id"] for i in src_res["items"]} >= {dec_id, impl_id}


def test_explicit_memory_crud_and_extracted_protection(know_server):
    base = know_server["base"]
    pid = know_server["pid_a"]

    # Create explicit memory
    c_create, created = _http_req(
        f"{base}/api/dashboard/projects/{pid}/knowledge/memories",
        method="POST",
        body={
            "category": "Constraints",
            "title": "No external vector DB",
            "content": "Context Memory must remain local-only using SQLite.",
            "importance": 5,
            "confidence": 0.95,
            "source_paths": ["arch.md"],
        },
    )
    assert c_create == 200
    mem_id = created["id"]
    assert created["record_kind"] == "explicit"
    assert created["category"] == "Constraints"

    # Update explicit memory
    c_upd, updated = _http_req(
        f"{base}/api/dashboard/projects/{pid}/knowledge/memories/{mem_id}",
        method="PATCH",
        body={
            "title": "Strict local SQLite constraint",
            "content": "Updated content: SQLite + FTS5 only.",
            "update_reason": "Clarified wording",
        },
    )
    assert c_upd == 200
    assert updated["title"] == "Strict local SQLite constraint"
    assert any(f["feedback_type"] == "updated" for f in updated["feedback"])

    # Delete explicit memory
    c_del, deleted = _http_req(
        f"{base}/api/dashboard/projects/{pid}/knowledge/memories/{mem_id}",
        method="DELETE",
    )
    assert c_del == 200
    assert deleted["deleted"] is True

    c_gone, _ = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge/{mem_id}")
    assert c_gone == 404

    # Extracted knowledge cannot be mutated via explicit memory endpoints
    _, all_ext = _http_req(f"{base}/api/dashboard/projects/{pid}/knowledge?origin=extracted")
    if all_ext["items"]:
        ext_id = all_ext["items"][0]["id"]
        c_forb_patch, _ = _http_req(
            f"{base}/api/dashboard/projects/{pid}/knowledge/memories/{ext_id}",
            method="PATCH",
            body={"content": "Overwrite attempt"},
        )
        assert c_forb_patch == 403
        c_forb_del, _ = _http_req(
            f"{base}/api/dashboard/projects/{pid}/knowledge/memories/{ext_id}",
            method="DELETE",
        )
        assert c_forb_del == 403


def test_knowledge_isolation_empty_errors_and_invalid_input(know_server):
    base = know_server["base"]
    pid_a = know_server["pid_a"]
    pid_b = know_server["pid_b"]

    # Empty project
    c_empty, empty_res = _http_req(f"{base}/api/dashboard/projects/{pid_b}/knowledge")
    assert c_empty == 200
    assert empty_res["total"] == 0
    assert empty_res["items"] == []

    # Cross-project isolation
    c_iso, _ = _http_req(f"{base}/api/dashboard/projects/{pid_b}/knowledge/{know_server['m_dec_id']}")
    assert c_iso == 404

    # Missing project / record
    c_404_p, _ = _http_req(f"{base}/api/dashboard/projects/missing-pid/knowledge")
    assert c_404_p == 404
    c_404_f, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/knowledge/sources/missing-fid")
    assert c_404_f == 404

    # Invalid inputs
    c_bad_cat, _ = _http_req(
        f"{base}/api/dashboard/projects/{pid_a}/knowledge/memories",
        method="POST",
        body={"category": "InvalidCat", "title": "T", "content": "C"},
    )
    assert c_bad_cat == 400
    c_bad_orig, _ = _http_req(f"{base}/api/dashboard/projects/{pid_a}/knowledge?origin=bogus")
    assert c_bad_orig == 400


def test_knowledge_large_pagination_and_latency(know_server):
    base = know_server["base"]
    pid_c = know_server["pid_c"]

    t0 = time.perf_counter()
    c1, p1 = _http_req(f"{base}/api/dashboard/projects/{pid_c}/knowledge?limit=25&offset=0")
    t_list_ms = (time.perf_counter() - t0) * 1000.0
    assert c1 == 200
    assert p1["total"] >= 500
    assert len(p1["items"]) == 25
    assert p1["has_more"] is True

    t1 = time.perf_counter()
    c2, srch = _http_req(f"{base}/api/dashboard/projects/{pid_c}/knowledge/search?q=component%2042&limit=20")
    t_search_ms = (time.perf_counter() - t1) * 1000.0
    assert c2 == 200
    assert len(srch["items"]) >= 1
    print(f"\n[M7.3 PERF 500 entries] list_ms={t_list_ms:.2f}, search_ms={t_search_ms:.2f}")
    assert t_list_ms < 250.0
    assert t_search_ms < 250.0


def test_knowledge_frontend_assets_served(know_server):
    base = know_server["base"]
    c_html, html = _http_req(f"{base}/")
    assert c_html == 200
    assert "nav-knowledge" in html
    assert "knowledge-view" in html
    assert "/static/knowledge.js?v=8.1.1" in html

    c_js, js = _http_req(f"{base}/static/knowledge.js")
    assert c_js == 200
    assert "window.KnowledgeExplorer" in js
    assert "know-canvas" in html


def test_knowledge_graph_endpoint_and_filters(know_server):
    base = know_server["base"]
    pid_a = know_server["pid_a"]
    pid_b = know_server["pid_b"]
    pid_c = know_server["pid_c"]

    c_g, g = _http_req(f"{base}/api/dashboard/projects/{pid_a}/knowledge/graph")
    assert c_g == 200
    assert g["node_count"] >= 2
    assert len(g["nodes"]) == g["node_count"]
    assert len(g["edges"]) == g["edge_count"]
    assert any(n["record_kind"] == "explicit" for n in g["nodes"])
    # Edges only come from real database evidence
    for e in g["edges"]:
        assert e["origin"] in ("explicit_relation", "shared_source")

    # Origin filter
    c_exp, g_exp = _http_req(f"{base}/api/dashboard/projects/{pid_a}/knowledge/graph?origin=explicit")
    assert c_exp == 200
    assert all(n["record_kind"] == "explicit" for n in g_exp["nodes"])

    # Empty / isolated project
    c_b, g_b = _http_req(f"{base}/api/dashboard/projects/{pid_b}/knowledge/graph")
    assert c_b == 200
    assert g_b["node_count"] == 0
    assert g_b["edge_count"] == 0

    # Large graph batch load (500+ nodes)
    t0 = time.perf_counter()
    c_c, g_c = _http_req(f"{base}/api/dashboard/projects/{pid_c}/knowledge/graph")
    ms = (time.perf_counter() - t0) * 1000.0
    assert c_c == 200
    assert g_c["node_count"] >= 500
    print(f"\n[M8.1 GRAPH PERF 500+ nodes] batch_load_ms={ms:.2f}")
    assert ms < 500.0
