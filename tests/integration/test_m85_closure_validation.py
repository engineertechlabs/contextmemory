"""M8.5 Closure Validation Tests: 12-step Legacy Hash Migration + 500+ Item Benchmark."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp
from context_memory.retrieval.benchmark import evaluate_retrieval_suite
from context_memory.storage.repositories.memories import compute_content_hash


def test_legacy_hash_migration_12_step_safety_and_rollback(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws_other = tmp_path / "ws_other"
    ws.mkdir()
    ws_other.mkdir()
    (ws / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (ws / "b.py").write_text("def beta():\n    return 2\n", encoding="utf-8")
    (ws / "c.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")
    (ws / "deleted.py").write_text("def deleted_fn():\n    return 4\n", encoding="utf-8")
    (ws_other / "z.py").write_text("def zeta():\n    return 0\n", encoding="utf-8")

    db_path = tmp_path / "mig.db"
    backup_path = tmp_path / "mig.db.bak"
    cm = ContextMemoryApp.create(db_path=db_path)
    try:
        pid = cm.projects.initialize(str(ws), project_name="mig-proj")["project_id"]
        pid_other = cm.projects.initialize(str(ws_other), project_name="other-proj")["project_id"]

        # Create fixture memories:
        # 1. Eligible legacy extracted memory
        m_leg_ext = cm.memories.save_memory(
            pid, "Implementation", "Legacy Extracted", "alpha implementation details",
            source_references=[{"relative_path": "a.py"}], source_type="extracted",
        )
        # 2. Eligible legacy empty-hash memory with stale provenance
        m_leg_stale = cm.memories.save_memory(
            pid, "Implementation", "Legacy Stale", "beta stale details",
            source_references=[{"relative_path": "b.py"}],
        )
        # 3. Real content mismatch (tampered/corrupt hash)
        m_mismatch = cm.memories.save_memory(
            pid, "Constraints", "Real Mismatch", "gamma constraint",
            source_references=[{"relative_path": "c.py"}],
        )
        # 4. Missing source evidence (indexed file later deleted)
        m_missing = cm.memories.save_memory(
            pid, "Implementation", "Missing Source", "deleted file decision",
            source_references=[{"relative_path": "deleted.py"}],
        )
        # 5. Already canonical
        m_canon = cm.memories.save_memory(
            pid, "Architecture", "Already Canonical", "canonical arch",
            source_references=[{"relative_path": "a.py"}],
        )
        # Other project legacy memory (must remain untouched)
        m_other = cm.memories.save_memory(pid_other, "Decisions", "Other Proj", "isolated")

        # Make b.py stale and deleted.py missing
        (ws / "b.py").write_text("def beta():\n    return 99\n", encoding="utf-8")
        (ws / "deleted.py").unlink()
        cm.projects.sync(pid)

        legacy_ext_hash = hashlib.sha256(b"Implementation|alpha implementation details").hexdigest()
        with cm.db.transaction() as conn:
            conn.execute("UPDATE memories SET content_hash = ? WHERE id = ?", (legacy_ext_hash, m_leg_ext["id"]))
            conn.execute("UPDATE memories SET content_hash = '' WHERE id = ?", (m_leg_stale["id"],))
            conn.execute("UPDATE memories SET content_hash = 'corrupt_hash_999' WHERE id = ?", (m_mismatch["id"],))
            conn.execute("UPDATE memories SET content_hash = '' WHERE id = ?", (m_missing["id"],))
            conn.execute("UPDATE memories SET content_hash = '' WHERE id = ?", (m_other["id"],))

        # 1-2. Dry-run & inspect eligibility
        dry = cm.memory_repo.migrate_legacy_hashes(pid, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["legacy_hashes_detected"] == 3  # m_leg_ext, m_leg_stale, m_missing
        assert dry["content_mismatches"] == 1
        assert dry["already_canonical"] == 1
        assert dry["stale_provenance"] >= 1
        assert dry["missing_evidence"] >= 1
        assert m_mismatch["id"] in dry["mismatch_ids"]

        # 3. Backup isolated DB
        shutil.copy2(db_path, backup_path)
        assert backup_path.is_file()

        # 4. Execute migration on eligible records only
        res = cm.memory_repo.migrate_legacy_hashes(pid, dry_run=False)
        assert res["canonical_hashes_migrated"] == 3
        assert res["content_mismatches"] == 1

        # 5-10. Verify post-migration invariants
        v_ext = cm.memory_repo.get_by_id(m_leg_ext["id"])
        assert v_ext["id"] == m_leg_ext["id"]
        assert v_ext["content_hash"] == compute_content_hash("Implementation", "Legacy Extracted", "alpha implementation details")
        assert v_ext["content_integrity"] == "verified"
        assert v_ext["sources"][0]["relative_path"] == "a.py"

        v_stale = cm.memory_repo.get_by_id(m_leg_stale["id"])
        assert v_stale["content_integrity"] == "verified"
        assert v_stale["provenance_status"] in ("stale", "stale_evidence")

        v_mis = cm.memory_repo.get_by_id(m_mismatch["id"])
        assert v_mis["content_hash"] == "corrupt_hash_999"
        assert v_mis["content_integrity"] == "mismatch"

        v_miss = cm.memory_repo.get_by_id(m_missing["id"])
        assert v_miss["content_integrity"] == "verified"
        assert v_miss["provenance_status"] == "missing"

        # Project isolation: m_other untouched
        assert cm.memory_repo.get_by_id(m_other["id"])["content_hash"] == ""

        # Audit table recorded 3 rows
        with cm.db.read_only() as conn:
            aud_rows = conn.execute("SELECT * FROM memory_hash_migrations WHERE project_id = ?", (pid,)).fetchall()
            assert len(aud_rows) == 3

        # 11. Idempotency
        res_idem = cm.memory_repo.migrate_legacy_hashes(pid, dry_run=False)
        assert res_idem["legacy_hashes_detected"] == 0
        assert res_idem["canonical_hashes_migrated"] == 0

        # 12. Transaction rollback verification
        with pytest.raises(RuntimeError, match="forced_rollback"):
            with cm.db.transaction() as conn:
                conn.execute("UPDATE memories SET content_hash = 'rolled_back' WHERE id = ?", (m_canon["id"],))
                raise RuntimeError("forced_rollback")
        assert cm.memory_repo.get_by_id(m_canon["id"])["content_hash"] == m_canon["content_hash"]
    finally:
        cm.shutdown()


def test_500_item_54_query_m84_vs_m85_improvement(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    for i in range(120):
        sub = ws / f"pkg_{i % 6}"
        sub.mkdir(exist_ok=True)
        (sub / f"mod_{i}.py").write_text(f'"""Module {i}."""\ndef fn_{i}(): return {i}\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "bench.db")
    try:
        pid = cm.projects.initialize(str(ws))["project_id"]
        cats = ["Architecture", "Implementation", "Dependencies", "Constraints", "Decisions", "Errors", "Tasks", "Conventions"]
        for i in range(420):
            cat = cats[i % len(cats)]
            cm.memories.save_memory(
                pid, cat,
                f"Service {cat} note {i} on authentication router database timeout",
                f"Background {cat} note {i} discussing authentication router database timeout migration.",
                importance=3,
            )

        targets = {}
        topics = ["authentication", "router", "database", "timeout", "caching", "migration"]
        for idx, topic in enumerate(topics):
            targets[f"arch_{idx}"] = cm.memories.save_memory(pid, "Architecture", f"{topic.title()} System Architecture", f"{topic} architecture layers ingress service and persistence.", importance=5)["id"]
            targets[f"impl_{idx}"] = cm.memories.save_memory(pid, "Implementation", f"{topic.title()} Handler Implementation", f"{topic} implementation method handles request validation.", importance=5)["id"]
            targets[f"dep_{idx}"] = cm.memories.save_memory(pid, "Dependencies", f"{topic.title()} Package Dependency", f"{topic} module imports stdlib sqlite3 and pydantic.", importance=5)["id"]
            targets[f"con_{idx}"] = cm.memories.save_memory(pid, "Constraints", f"{topic.title()} Security Constraint", f"{topic} policy forbids cross-project leakage.", importance=5)["id"]
            old_d = cm.memories.save_memory(pid, "Decisions", f"Previous {topic} decision", f"Earlier {topic} choice used legacy file store.", importance=4)["id"]
            new_d = cm.memories.save_memory(pid, "Decisions", f"Current {topic} decision", f"Current {topic} choice uses indexed SQLite WAL.", importance=5)["id"]
            cm.memory_repo.supersede_memory(pid, old_d, new_d, rationale="Modernize")
            targets[f"dec_old_{idx}"] = old_d
            targets[f"dec_new_{idx}"] = new_d
            targets[f"err_{idx}"] = cm.memories.save_memory(pid, "Errors", f"{topic.title()} Failure Resolution", f"Fix {topic} error and timeout with exponential backoff.", importance=5)["id"]
            targets[f"task_{idx}"] = cm.memories.save_memory(pid, "Tasks", f"{topic.title()} Session Checkpoint", f"Resume {topic} pending checkpoint work.", importance=5)["id"]
            targets[f"gen_{idx}"] = cm.memories.save_memory(pid, "Conventions", f"{topic.title()} Workspace Guide", f"Standard {topic} naming conventions.", importance=5)["id"]

        dataset = []
        for idx, topic in enumerate(topics):
            dataset.append({"category": "architecture", "query": f"explain {topic} architecture layers", "expected_ids": [targets[f"arch_{idx}"]]})
            dataset.append({"category": "implementation", "query": f"how does {topic} implementation method work", "expected_ids": [targets[f"impl_{idx}"]]})
            dataset.append({"category": "dependency", "query": f"which package dependency does {topic} import", "expected_ids": [targets[f"dep_{idx}"]]})
            dataset.append({"category": "constraint", "query": f"what security constraint applies to {topic}", "expected_ids": [targets[f"con_{idx}"]]})
            dataset.append({"category": "decision", "query": f"what is the current {topic} decision", "expected_ids": [targets[f"dec_new_{idx}"]]})
            dataset.append({"category": "historical", "query": f"why did we previously change {topic} history", "expected_ids": [targets[f"dec_old_{idx}"]]})
            dataset.append({"category": "error_resolution", "query": f"how to fix {topic} error failure", "expected_ids": [targets[f"err_{idx}"]]})
            dataset.append({"category": "task_continuation", "query": f"resume {topic} pending checkpoint", "expected_ids": [targets[f"task_{idx}"]]})
            dataset.append({"category": "general", "query": f"{topic} standard naming", "expected_ids": [targets[f"gen_{idx}"]]})

        base = evaluate_retrieval_suite(cm, pid, dataset, k=5, context_budget=1800, ranking_mode="m84_baseline")
        opt = evaluate_retrieval_suite(cm, pid, dataset, k=5, context_budget=1800, ranking_mode="m85_optimized")
        assert opt["metrics"]["precision_at_5"] > base["metrics"]["precision_at_5"]
        assert opt["metrics"]["recall_at_5"] > base["metrics"]["recall_at_5"]
        assert opt["metrics"]["mrr"] > base["metrics"]["mrr"]
        assert opt["metrics"]["ndcg_at_5"] > base["metrics"]["ndcg_at_5"]
    finally:
        cm.shutdown()
