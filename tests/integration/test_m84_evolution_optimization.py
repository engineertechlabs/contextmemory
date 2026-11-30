"""Milestone 8.4 tests: Version History, Revalidation, Conflicts, Benchmark, Optimization, Consistency, & Usefulness."""

from __future__ import annotations

from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp
from context_memory.retrieval.benchmark import evaluate_retrieval_suite
from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository


def _setup_project(tmp_path: Path) -> tuple[ContextMemoryApp, str, str, Path]:
    p1 = tmp_path / "proj_a"
    p2 = tmp_path / "proj_b"
    p1.mkdir()
    p2.mkdir()
    (p1 / "db.py").write_text("def connect_sqlite():\n    return 'sqlite'\n", encoding="utf-8")
    (p1 / "api.py").write_text("def handle_rest():\n    return {'ok': True}\n", encoding="utf-8")
    (p1 / "auth.py").write_text("def check_jwt(tok):\n    return tok.startswith('jwt_')\n", encoding="utf-8")
    (p2 / "other.py").write_text("def other_fn():\n    return 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "m84.db")
    pid_a = cm.projects.initialize(str(p1), project_name="proj-a")["project_id"]
    pid_b = cm.projects.initialize(str(p2), project_name="proj-b")["project_id"]
    return cm, pid_a, pid_b, p1


def test_memory_version_history_and_comparison(tmp_path: Path) -> None:
    cm, pid_a, pid_b, _ = _setup_project(tmp_path)
    try:
        m = cm.memories.save_memory(
            project_id=pid_a,
            category="Architecture",
            title="Storage v1",
            content="Use SQLite for local storage.",
            source_references=[{"relative_path": "db.py"}],
        )
        t1 = m["updated_at"]
        v1_list = cm.memory_repo.list_versions(pid_a, m["id"])
        assert len(v1_list) == 1
        assert v1_list[0]["version_number"] == 1
        assert v1_list[0]["status"] == "current"

        u2 = cm.memories.update_memory(
            memory_id=m["id"],
            updated_content="Use SQLite WAL mode with FTS5.",
            project_id=pid_a,
            title="Storage v2",
            update_reason="Enable WAL + FTS5",
        )
        assert u2["id"] == m["id"]
        u3 = cm.memories.update_memory(
            memory_id=m["id"],
            updated_content="Use SQLite WAL + FTS5 + foreign_keys=ON.",
            project_id=pid_a,
            title="Storage v3",
            update_reason="Enforce FK",
        )
        assert u3["id"] == m["id"]

        versions = cm.memory_repo.list_versions(pid_a, m["id"])
        assert [v["version_number"] for v in versions] == [1, 2, 3]
        assert [v["status"] for v in versions] == ["superseded", "superseded", "current"]
        assert versions[1]["previous_title"] == "Storage v1"
        assert versions[2]["previous_title"] == "Storage v2"

        cmp_res = cm.memory_repo.compare_versions(pid_a, m["id"], 1, 3)
        assert cmp_res["changes"]["title_changed"] is True
        assert cmp_res["changes"]["content_changed"] is True

        at_t1 = cm.memory_repo.get_version_at_time(pid_a, m["id"], t1)
        assert at_t1 is not None and at_t1["version_number"] == 1

        # Normal search returns only 1 current memory, not historical versions as independent entries
        hits = cm.memories.search_memories(pid_a, "Storage")
        assert len([h for h in hits if h["id"] == m["id"]]) == 1
        # Project isolation on versions
        assert cm.memory_repo.list_versions(pid_b, m["id"]) == []
    finally:
        cm.shutdown()


def test_stale_memory_revalidation_outcomes(tmp_path: Path) -> None:
    cm, pid_a, _, p1 = _setup_project(tmp_path)
    try:
        m = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="DB connection",
            content="connect_sqlite uses sqlite.",
            source_references=[{"relative_path": "db.py"}],
        )
        (p1 / "db.py").write_text("def connect_sqlite():\n    return 'sqlite_wal'\n", encoding="utf-8")
        cm.projects.sync(pid_a)
        stale_view = cm.memory_repo.get_by_id(m["id"])
        assert stale_view["provenance_status"] in ("stale", "historical_decision")
        assert stale_view["source_verification"][0]["status"] == "stale"

        r_unres = cm.memory_repo.revalidate_memory(pid_a, m["id"], outcome="unresolved", rationale="Needs review")
        assert r_unres["outcome"] == "unresolved"
        assert cm.memory_repo.get_by_id(m["id"])["provenance_status"] in ("stale", "historical_decision")

        r_conf = cm.memory_repo.revalidate_memory(pid_a, m["id"], outcome="confirmed", rationale="Still valid")
        assert r_conf["outcome"] == "confirmed"
        assert cm.memory_repo.get_by_id(m["id"])["provenance_status"] == "verified"

        r_arch = cm.memory_repo.revalidate_memory(pid_a, m["id"], outcome="archived", rationale="Retired")
        assert r_arch["outcome"] == "archived"
        assert cm.memory_repo.get_by_id(m["id"])["freshness"] == "archived"
    finally:
        cm.shutdown()


def test_conflicts_supersession_and_cross_session_consistency(tmp_path: Path) -> None:
    cm, pid_a, pid_b, _ = _setup_project(tmp_path)
    try:
        # Scenario A & D: Conflicting decisions
        d1 = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="Primary database engine",
            content="Select sqlite as the primary database engine for project storage.",
            importance=5,
        )
        d2 = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="Primary database engine choice",
            content="Select postgresql as the primary database engine for project storage.",
            importance=5,
        )
        det = cm.memory_repo.detect_conflicts(pid_a)
        assert any(c["conflict_type"] == "direct_contradiction" for c in det["conflicts"])

        # Retrieval surfaces active_conflicts
        pkg = cm.context.retrieve(pid_a, "primary database engine")
        assert len(pkg["active_conflicts"]) >= 1

        # Cross-project supersession rejected
        other = cm.memories.save_memory(project_id=pid_b, category="Decisions", title="Other", content="Other")
        with pytest.raises(ValueError):
            cm.memory_repo.supersede_memory(pid_a, d1["id"], other["id"])

        # Scenario C: Supersede d1 with d2 -> d2 prioritized, d1 historical
        res = cm.memory_repo.resolve_memory_conflict(
            pid_a, d1["id"], d2["id"], resolution="supersede", winning_memory_id=d2["id"], rationale="Postgres chosen"
        )
        assert res["resolution"] == "supersede"
        pkg_after = cm.context.retrieve(pid_a, "primary database engine")
        dec_ids = [d["id"] for d in pkg_after["related_decisions"]]
        assert d2["id"] in dec_ids
        if d1["id"] in dec_ids:
            assert dec_ids.index(d2["id"]) < dec_ids.index(d1["id"])
        assert pkg_after["active_conflicts"] == []

        # Scenario E: Project isolation
        pkg_b = cm.context.retrieve(pid_b, "primary database engine")
        assert d2["id"] not in [d["id"] for d in pkg_b["related_decisions"]]
    finally:
        cm.shutdown()


def test_retrieval_benchmark_budget_optimization_and_usefulness(tmp_path: Path) -> None:
    cm, pid_a, _, _ = _setup_project(tmp_path)
    arepo = SearchAnalyticsRepository(cm.db)
    try:
        m_arch = cm.memories.save_memory(
            project_id=pid_a,
            category="Architecture",
            title="API Gateway Architecture",
            content="handle_rest serves JSON endpoints via api.py.",
            source_references=[{"relative_path": "api.py"}],
            importance=5,
        )
        m_dec = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="JWT Auth Decision",
            content="check_jwt validates tokens in auth.py.",
            source_references=[{"relative_path": "auth.py"}],
            importance=5,
        )
        # Add extra implementation memories to test diversity & budget truncation
        for i in range(6):
            cm.memories.save_memory(
                project_id=pid_a,
                category="Implementation",
                title=f"Implementation detail {i}",
                content="Detailed implementation notes " * 25,
                importance=3,
            )

        dataset = [
            {"category": "architecture", "query": "handle_rest api.py", "expected_ids": [m_arch["id"]], "expected_paths": ["api.py"]},
            {"category": "decision", "query": "check_jwt auth.py", "expected_ids": [m_dec["id"]], "expected_paths": ["auth.py"]},
            {"category": "implementation", "query": "connect_sqlite db.py", "expected_paths": ["db.py"]},
        ]
        bench = evaluate_retrieval_suite(cm, pid_a, dataset, k=5, context_budget=800)
        assert bench["query_count"] == 3
        assert bench["metrics"]["recall_at_k"] > 0.5
        assert bench["metrics"]["mrr"] > 0.5
        assert bench["metrics"]["relevant_evidence_coverage"] == 1.0

        # Budget diagnostics
        s_opt = cm.sessions.start_session(pid_a, "Budget opt", agent_name="A", client_id="c1")["session_id"]
        pkg = cm.context.retrieve(pid_a, "Implementation detail handle_rest", context_budget=600, session_id=s_opt)
        assert pkg["estimated_token_count"] <= 600
        assert "assembly_diagnostics" in pkg
        assert pkg["assembly_diagnostics"]["token_measurement_status"] == "estimated_only"

        # Usefulness analytics across sessions
        s_u1 = cm.sessions.start_session(pid_a, "Use 1", agent_name="A", client_id="c1")["session_id"]
        s_u2 = cm.sessions.start_session(pid_a, "Use 2", agent_name="B", client_id="c2")["session_id"]
        cm.context.retrieve(pid_a, "API Gateway Architecture", session_id=s_u1)
        cm.context.retrieve(pid_a, "API Gateway Architecture", session_id=s_u2)
        util = arepo.get_memory_usefulness_report(pid_a)
        by_id = {x["memory_id"]: x for x in util["memories"]}
        assert by_id[m_arch["id"]]["utility_class"] == "high_utility"
        assert by_id[m_arch["id"]]["cross_session_reuse"] >= 2
    finally:
        cm.shutdown()
