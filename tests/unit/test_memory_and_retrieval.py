"""Unit tests for memory management, project isolation, and budgeted context retrieval."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_project_isolation_and_fts_search(tmp_path: Path) -> None:
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    (proj_a / "billing.py").write_text("def charge_card():\n    pass\n", encoding="utf-8")
    (proj_b / "search.py").write_text("def index_docs():\n    pass\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]
    pid_b = cm.projects.initialize(str(proj_b))["project_id"]

    cm.memories.save_memory(
        project_id=pid_a,
        category="Architecture",
        title="Stripe billing gateway",
        content="All card payments go through Stripe webhook handlers.",
        importance=5,
    )
    cm.memories.save_memory(
        project_id=pid_b,
        category="Architecture",
        title="Elasticsearch cluster",
        content="Document indexing uses Elasticsearch 8.",
        importance=5,
    )

    res_a = cm.memories.search_memories(pid_a, "Stripe")
    res_b = cm.memories.search_memories(pid_b, "Stripe")
    assert len(res_a) == 1
    assert res_a[0]["title"] == "Stripe billing gateway"
    assert res_b == []

    ctx_b = cm.context.retrieve(pid_b, "Stripe billing card payments")
    all_titles_b = [
        item["title"]
        for bucket in ("relevant_memories", "architecture_context", "constraints", "related_decisions")
        for item in ctx_b[bucket]
    ]
    assert "Stripe billing gateway" not in all_titles_b


def test_context_budget_explain_and_feedback(tmp_path: Path) -> None:
    proj = tmp_path / "budget_proj"
    proj.mkdir()
    (proj / "db.py").write_text('"""Database layer."""\nclass ConnectionPool:\n    pass\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    m1 = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Use SQLite WAL mode",
        content="SQLite WAL mode is enabled for concurrent read/write safety. " * 20,
        source_references=[{"relative_path": "db.py", "source_location": "L1-L3"}],
        importance=5,
    )
    cm.memories.save_memory(
        project_id=pid,
        category="Errors",
        title="Pool exhaustion error",
        content="Fixed connection pool exhaustion by closing idle handles. " * 20,
        importance=4,
    )

    pkg = cm.context.retrieve(pid, "SQLite database connection pool", context_budget=300)
    assert pkg["estimated_token_count"] <= 350
    assert pkg["source_references"]

    explanation = cm.context.explain(m1["id"])
    assert explanation["memory_id"] == m1["id"]
    assert explanation["freshness_status"] == "current"
    assert explanation["source_information"]["sources"][0]["relative_path"] == "db.py"

    fb = cm.memories.record_feedback(m1["id"], "outdated", "Switched to Postgres")
    assert fb["freshness"] == "stale"

    updated = cm.memories.update_memory(m1["id"], "Now using PostgreSQL 16.", "Migrated DB")
    assert updated["freshness"] == "current"
    assert "PostgreSQL 16" in updated["content"]
