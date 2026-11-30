"""Milestone 8.3 tests: Content Integrity, Source Provenance, Lifecycle, Adoption, and Token Measurement."""

from __future__ import annotations

from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp
from context_memory.storage.repositories.memories import compute_content_hash
from context_memory.storage.repositories.search_analytics import SearchAnalyticsRepository


def _setup_two_projects(tmp_path: Path) -> tuple[ContextMemoryApp, str, str, Path, Path]:
    p1 = tmp_path / "proj_a"
    p2 = tmp_path / "proj_b"
    p1.mkdir()
    p2.mkdir()
    (p1 / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (p1 / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    (p2 / "other.py").write_text("def other():\n    return 3\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "m83.db")
    pid_a = cm.projects.initialize(str(p1), project_name="proj-a")["project_id"]
    pid_b = cm.projects.initialize(str(p2), project_name="proj-b")["project_id"]
    return cm, pid_a, pid_b, p1, p2


def test_content_integrity_hashing_and_tamper_detection(tmp_path: Path) -> None:
    cm, pid_a, _, _, _ = _setup_two_projects(tmp_path)
    try:
        mem = cm.memories.save_memory(
            project_id=pid_a,
            category="Architecture",
            title="Alpha architecture",
            content="Alpha returns 1.",
            source_references=[{"relative_path": "a.py"}],
        )
        expected = compute_content_hash("Architecture", "Alpha architecture", "Alpha returns 1.")
        assert mem["content_hash"] == expected
        assert mem["content_integrity"] == "verified"

        # Tampering content in DB directly produces mismatch without silent repair
        with cm.db.transaction() as conn:
            conn.execute("UPDATE memories SET content = 'Tampered!' WHERE id = ?", (mem["id"],))
        tampered = cm.memory_repo.get_by_id(mem["id"])
        assert tampered is not None
        assert tampered["content_integrity"] == "mismatch"
        assert tampered["content_hash"] == expected

        # Legacy memory without hash reports missing
        with cm.db.transaction() as conn:
            conn.execute("UPDATE memories SET content_hash = '' WHERE id = ?", (mem["id"],))
        legacy = cm.memory_repo.get_by_id(mem["id"])
        assert legacy is not None
        assert legacy["content_integrity"] == "missing"

        # Update recalculates hash and restores verified
        updated = cm.memories.update_memory(
            memory_id=mem["id"],
            updated_content="Alpha returns 1 (verified).",
            project_id=pid_a,
            update_reason="Fix content",
        )
        assert updated["content_integrity"] == "verified"
        assert updated["content_hash"] == compute_content_hash("Architecture", "Alpha architecture", "Alpha returns 1 (verified).")
    finally:
        cm.shutdown()


def test_source_provenance_verification_and_cross_project_rejection(tmp_path: Path) -> None:
    cm, pid_a, pid_b, p1, _ = _setup_two_projects(tmp_path)
    try:
        # 1. All sources match -> verified
        mem = cm.memories.save_memory(
            project_id=pid_a,
            category="Implementation",
            title="Alpha and Beta",
            content="Uses a.py and b.py.",
            source_references=[{"relative_path": "a.py"}, {"relative_path": "b.py"}],
        )
        assert mem["provenance_status"] == "verified"
        assert len(mem["source_verification"]) == 2
        assert all(sv["status"] == "verified" for sv in mem["source_verification"])

        # 2. One source changes on disk + sync -> recorded hash differs -> stale
        (p1 / "a.py").write_text("def alpha():\n    return 42\n", encoding="utf-8")
        cm.projects.sync(pid_a)
        stale_mem = cm.memory_repo.get_by_id(mem["id"])
        assert stale_mem is not None
        statuses = {sv["relative_path"]: sv["status"] for sv in stale_mem["source_verification"]}
        assert statuses["a.py"] == "stale"
        assert statuses["b.py"] == "verified"
        assert stale_mem["provenance_summary"]["stale"] == 1
        assert stale_mem["provenance_summary"]["verified"] == 1

        # 3. Deleted source -> missing
        (p1 / "b.py").unlink()
        cm.projects.sync(pid_a)
        after_del = cm.memory_repo.get_by_id(mem["id"])
        assert after_del is not None
        assert any(sv["status"] == "missing" for sv in after_del["source_verification"])

        # 4. Unlinked / no sources -> unverified
        no_src = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="Standalone decision",
            content="No file refs.",
        )
        assert no_src["provenance_status"] == "unverified"

        # 5. Cross-project source file_id rejected
        other_file = cm.file_repo.get_by_relative_path(pid_b, "other.py")
        assert other_file is not None
        with pytest.raises(ValueError, match="does not belong to project"):
            cm.memories.save_memory(
                project_id=pid_a,
                category="Constraints",
                title="Bad cross-project ref",
                content="Should fail.",
                source_references=[{"file_id": other_file["id"]}],
            )
    finally:
        cm.shutdown()


def test_memory_lifecycle_fts_cascade_and_isolation(tmp_path: Path) -> None:
    cm, pid_a, pid_b, _, _ = _setup_two_projects(tmp_path)
    try:
        m1 = cm.memories.save_memory(
            project_id=pid_a,
            category="Architecture",
            title="Lifecycle Target",
            content="UniqueTokenAlpha",
            source_references=[{"relative_path": "a.py"}],
        )
        m2 = cm.memories.save_memory(
            project_id=pid_a,
            category="Decisions",
            title="Related Decision",
            content="Links to m1",
        )
        with cm.db.transaction() as conn:
            conn.execute(
                "INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type) VALUES ('rel1', ?, ?, 'supports')",
                (m1["id"], m2["id"]),
            )

        # Search finds m1 in pid_a, never in pid_b
        assert len(cm.memories.search_memories(pid_a, "UniqueTokenAlpha")) == 1
        assert len(cm.memories.search_memories(pid_b, "UniqueTokenAlpha")) == 0

        # Update category, title, content, and source_references; ID stays stable
        upd = cm.memories.update_memory(
            memory_id=m1["id"],
            updated_content="UniqueTokenBeta",
            project_id=pid_a,
            title="Lifecycle Updated",
            category="Decisions",
            source_references=[{"relative_path": "b.py"}],
        )
        assert upd["id"] == m1["id"]
        assert upd["category"] == "Decisions"
        assert upd["title"] == "Lifecycle Updated"
        assert len(cm.memories.search_memories(pid_a, "UniqueTokenAlpha")) == 0
        assert len(cm.memories.search_memories(pid_a, "UniqueTokenBeta")) == 1

        # Delete cleans FTS5 and cascades memory_relations
        assert cm.memories.delete_memory(pid_a, m1["id"]) is True
        assert cm.memory_repo.get_by_id(m1["id"]) is None
        assert len(cm.memories.search_memories(pid_a, "UniqueTokenBeta")) == 0
        with cm.db.read_only() as conn:
            rel_cnt = conn.execute("SELECT COUNT(*) AS c FROM memory_relations WHERE id = 'rel1'").fetchone()["c"]
            assert rel_cnt == 0
    finally:
        cm.shutdown()


def test_agent_adoption_and_token_measurement_reports(tmp_path: Path) -> None:
    cm, pid_a, _, _, _ = _setup_two_projects(tmp_path)
    arepo = SearchAnalyticsRepository(cm.db)
    try:
        # 1. Adopted session: prepare_context -> inspect 1 file -> complete
        s1 = cm.sessions.start_session(pid_a, "Adopted task", agent_name="A1", client_id="c1", adapter_type="antigravity")
        sid1 = s1["session_id"]
        cm.context.prepare_context(pid_a, "alpha function in a.py", cm.intel_repo, session_id=sid1)
        arepo.record_exploration_event(pid_a, event_kind="file_inspection", source_kind="agent_reported", session_id=sid1, target_path="a.py")
        arepo.record_exploration_event(pid_a, event_kind="implementation_complete", source_kind="agent_reported", session_id=sid1)

        # 2. Partially adopted session: retrieval + directory scan + repeated inspection
        s2 = cm.sessions.start_session(pid_a, "Partial task", agent_name="A2", client_id="c2", adapter_type="antigravity")
        sid2 = s2["session_id"]
        cm.context.retrieve(pid_a, "beta", session_id=sid2)
        arepo.record_exploration_event(pid_a, event_kind="directory_scan", source_kind="agent_reported", session_id=sid2)
        arepo.record_exploration_event(pid_a, event_kind="file_inspection", source_kind="agent_reported", session_id=sid2, target_path="b.py")
        arepo.record_exploration_event(pid_a, event_kind="file_inspection", source_kind="agent_reported", session_id=sid2, target_path="b.py")

        # 3. Not adopted session: inspection without retrieval
        s3 = cm.sessions.start_session(pid_a, "Not adopted task", agent_name="A3", client_id="c3", adapter_type="terminal")
        sid3 = s3["session_id"]
        arepo.record_exploration_event(pid_a, event_kind="file_inspection", source_kind="agent_reported", session_id=sid3, target_path="a.py")

        # 4. Insufficient evidence session
        s4 = cm.sessions.start_session(pid_a, "Empty task", agent_name="A4", client_id="c4", adapter_type="generic_mcp")
        sid4 = s4["session_id"]

        report = arepo.get_adoption_report(pid_a)
        assert report["ide_file_read_telemetry"] == "unavailable"
        assert report["evidence_sources"]["ide_observed"] == 0
        by_sid = {x["session_id"]: x["adoption_status"] for x in report["sessions"]}
        assert by_sid[sid1] == "adopted"
        assert by_sid[sid2] == "partially_adopted"
        assert by_sid[sid3] == "not_adopted"
        assert by_sid[sid4] == "insufficient_evidence"

        # Token measurement: estimated-only initially
        tok_est = arepo.get_token_measurement_report(pid_a)
        assert tok_est["measurement_status"] == "unavailable"
        assert tok_est["actual_agent_input_tokens"] is None
        assert tok_est["actual_token_reduction"] is None
        assert tok_est["estimated_token_reduction"] >= 0

        # Actual tokens + baseline -> measured
        cm.context.retrieve(
            pid_a,
            "alpha",
            session_id=sid1,
            actual_agent_input_tokens=450,
            source_tokens_read=1800,
        )
        tok_meas = arepo.get_token_measurement_report(pid_a)
        assert tok_meas["measurement_status"] == "measured"
        assert tok_meas["actual_agent_input_tokens"] == 450
        assert tok_meas["baseline_input_tokens_measured"] == 1800
        assert tok_meas["actual_token_reduction"] == 1350
    finally:
        cm.shutdown()
