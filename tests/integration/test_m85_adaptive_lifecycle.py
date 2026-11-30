"""Milestone 8.5 tests: Query Intent, Deduplication, Legacy Migration, Feedback, Lifecycle, & Cache."""

from __future__ import annotations

import hashlib
from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.retrieval.query_planner import analyze_query
from context_memory.storage.repositories.memories import compute_content_hash


def _setup_ws(tmp_path: Path) -> tuple[ContextMemoryApp, str, str, Path]:
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    p1.mkdir()
    p2.mkdir()
    (p1 / "server.py").write_text("def start_mcp_server():\n    return True\n", encoding="utf-8")
    (p1 / "other.py").write_text("def helper_fn():\n    return 42\n", encoding="utf-8")
    (p2 / "p2.py").write_text("def isolated_fn():\n    return 0\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "m85.db")
    pid1 = cm.projects.initialize(str(p1), project_name="p1")["project_id"]
    pid2 = cm.projects.initialize(str(p2), project_name="p2")["project_id"]
    return cm, pid1, pid2, p1


def test_query_intent_classification() -> None:
    assert analyze_query("How does the MCP server initialize and expose tools?").task_intent == "implementation"
    assert analyze_query("Why did we move to explicit context retrieval?").task_intent == "historical"
    assert analyze_query("Why did we move to explicit context retrieval?").include_historical is True
    assert analyze_query("Explain the system architecture and schema").task_intent == "architecture"
    assert analyze_query("Which library dependencies does module X import?").task_intent == "dependency"
    assert analyze_query("What security isolation constraints apply?").task_intent == "constraint"
    assert analyze_query("What decision was chosen for storage?").task_intent == "decision"
    assert analyze_query("Fix TokenExpiredError failure in auth").task_intent == "error_resolution"
    assert analyze_query("Resume session from last checkpoint").task_intent == "task_continuation"
    assert analyze_query("hello world").task_intent == "general"


def test_deduplication_and_legacy_hash_migration(tmp_path: Path) -> None:
    cm, pid1, pid2, p1 = _setup_ws(tmp_path)
    try:
        # Normalized duplicate memories
        m1 = cm.memories.save_memory(
            pid1, "Architecture", "Server Startup", "start_mcp_server initializes stdio transport.",
            source_references=[{"relative_path": "server.py"}], importance=5,
        )
        m2 = cm.memories.save_memory(
            pid1, "Architecture", "Server Startup", "  start_mcp_server   initializes   stdio transport. ",
            source_references=[{"relative_path": "server.py"}], importance=4,
        )
        pkg = cm.context.retrieve(pid1, "start_mcp_server architecture")
        assert pkg["duplicates_suppressed"] >= 1
        assert len(pkg["grouped_duplicates"]) >= 1
        # Original memories & IDs preserved in DB
        assert cm.memory_repo.get_by_id(m1["id"]) is not None
        assert cm.memory_repo.get_by_id(m2["id"]) is not None

        # Simulate legacy empty hash, legacy extracted hash, and actual content mismatch
        m_legacy_empty = cm.memories.save_memory(pid1, "Decisions", "Legacy Empty", "Old decision text.")
        m_legacy_ext = cm.memories.save_memory(pid1, "Implementation", "Legacy Ext", "Old extracted text.")
        m_tampered = cm.memories.save_memory(pid1, "Constraints", "Tampered", "Constraint text.")

        legacy_ext_hash = hashlib.sha256(b"Implementation|Old extracted text.").hexdigest()
        with cm.db.transaction() as conn:
            conn.execute("UPDATE memories SET content_hash = '' WHERE id = ?", (m_legacy_empty["id"],))
            conn.execute("UPDATE memories SET content_hash = ? WHERE id = ?", (legacy_ext_hash, m_legacy_ext["id"]))
            conn.execute("UPDATE memories SET content_hash = 'deadbeef1234' WHERE id = ?", (m_tampered["id"],))

        dry = cm.memory_repo.migrate_legacy_hashes(pid1, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["legacy_hashes_detected"] == 2
        assert dry["canonical_hashes_migrated"] == 0
        assert dry["content_mismatches"] == 1
        assert m_tampered["id"] in dry["mismatch_ids"]

        exec_res = cm.memory_repo.migrate_legacy_hashes(pid1, dry_run=False)
        assert exec_res["canonical_hashes_migrated"] == 2
        assert exec_res["content_mismatches"] == 1
        # Tampered hash was NOT silently repaired
        assert cm.memory_repo.get_by_id(m_tampered["id"])["content_integrity"] == "mismatch"
        assert cm.memory_repo.get_by_id(m_legacy_empty["id"])["content_integrity"] == "verified"
        assert cm.memory_repo.get_by_id(m_legacy_ext["id"])["content_hash"] == compute_content_hash(
            "Implementation", "Legacy Ext", "Old extracted text."
        )

        # Idempotent re-run
        idem = cm.memory_repo.migrate_legacy_hashes(pid1, dry_run=False)
        assert idem["legacy_hashes_detected"] == 0
        assert idem["canonical_hashes_migrated"] == 0
        # Project isolation
        assert cm.memory_repo.migrate_legacy_hashes(pid2, dry_run=True)["legacy_hashes_detected"] == 0
    finally:
        cm.shutdown()


def test_knowledge_health_feedback_and_cache_invalidation(tmp_path: Path) -> None:
    cm, pid1, pid2, p1 = _setup_ws(tmp_path)
    try:
        m = cm.memories.save_memory(
            pid1, "Implementation", "Server Impl", "start_mcp_server handles stdio",
            source_references=[{"relative_path": "server.py"}], importance=5,
        )
        fb = cm.memories.record_feedback(m["id"], "partially_relevant", "Missing auth detail")
        assert any(f["feedback_type"] == "partially_relevant" for f in fb["feedback"])

        # Cache miss -> hit -> file invalidation -> memory invalidation
        p_miss = cm.context.prepare_context(pid1, "start_mcp_server stdio", cm.intel_repo)
        assert p_miss["cache_status"] == "miss_prepared"
        p_hit = cm.context.prepare_context(pid1, "start_mcp_server stdio", cm.intel_repo)
        assert p_hit["cache_status"] == "hit"

        # Unrelated project package stays cached while affected file invalidates target package
        p_other = cm.context.prepare_context(pid2, "isolated_fn in p2.py", cm.intel_repo)
        assert p_other["cache_status"] == "miss_prepared"

        (p1 / "server.py").write_text("def start_mcp_server():\n    return 'v2'\n", encoding="utf-8")
        cm.projects.sync(pid1)
        p_after_file = cm.context.prepare_context(pid1, "start_mcp_server stdio", cm.intel_repo)
        assert p_after_file["cache_status"] == "miss_prepared"
        p_other_hit = cm.context.prepare_context(pid2, "isolated_fn in p2.py", cm.intel_repo)
        assert p_other_hit["cache_status"] == "hit"

        # Knowledge-health recommends revalidate for stale memory without mutating it
        health = cm.memory_repo.get_knowledge_health_report(pid1)
        assert health["non_destructive"] is True
        assert health["summary"]["revalidate"] >= 1
        assert any(r["memory_id"] == m["id"] and r["recommended_action"] == "revalidate" for r in health["recommendations"])

        # Memory update invalidates cache
        cm.memories.update_memory(m["id"], "start_mcp_server v2 handles stdio", project_id=pid1)
        p_after_mem = cm.context.prepare_context(pid1, "start_mcp_server stdio", cm.intel_repo)
        assert p_after_mem["cache_status"] == "miss_prepared"
    finally:
        cm.shutdown()
