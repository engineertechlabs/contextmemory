"""Milestone 6.2 reliability tests: concurrency, DB lifecycle, rollback, cache precision, and FTS5 sync."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp


def test_database_shutdown_and_reconnection(tmp_path: Path) -> None:
    proj = tmp_path / "db_life"
    proj.mkdir()
    (proj / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    db_path = tmp_path / "life.db"

    cm1 = ContextMemoryApp.create(db_path=db_path)
    pid = cm1.projects.initialize(str(proj))["project_id"]
    cm1.shutdown()

    with pytest.raises(RuntimeError, match="closed"):
        cm1.projects.status(pid)

    cm2 = ContextMemoryApp.create(db_path=db_path)
    assert cm2.projects.status(pid)["indexed_files"] == 1
    cm2.shutdown()


def test_transaction_rollback_preserves_consistency(tmp_path: Path) -> None:
    proj = tmp_path / "rb_proj"
    proj.mkdir()
    (proj / "a.py").write_text("x = 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "rb.db")
    pid = cm.projects.initialize(str(proj))["project_id"]
    before_count = len(cm.memory_repo.list_by_project(pid))

    with pytest.raises(RuntimeError, match="simulated failure"):
        with cm.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, project_id, category, title, content, created_at, updated_at)
                VALUES ('temp-id', ?, 'Decisions', 'Temp', 'Should rollback', '2026-01-01', '2026-01-01')
                """,
                (pid,),
            )
            raise RuntimeError("simulated failure")

    assert len(cm.memory_repo.list_by_project(pid)) == before_count
    assert cm.memory_repo.get_by_id("temp-id") is None


def test_concurrent_retrieval_during_indexing_and_writes(tmp_path: Path) -> None:
    proj = tmp_path / "conc_proj"
    proj.mkdir()
    for i in range(40):
        (proj / f"mod_{i:02d}.py").write_text(f"def fn_{i}():\n    return {i}\n", encoding="utf-8")

    db_path = tmp_path / "conc.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = cm.projects.initialize(str(proj))["project_id"]

    errors: list[Exception] = []

    def _indexer() -> None:
        try:
            app_w = ContextMemoryApp.create(db_path=db_path)
            for i in range(5):
                (proj / f"mod_{i:02d}.py").write_text(f"def fn_{i}_v2():\n    return {i + 1}\n", encoding="utf-8")
            app_w.projects.sync(pid)
            app_w.shutdown()
        except Exception as exc:
            errors.append(exc)

    def _reader() -> None:
        try:
            app_r = ContextMemoryApp.create(db_path=db_path)
            for i in range(5):
                app_r.context.retrieve(pid, f"fn_{i}")
            app_r.shutdown()
        except Exception as exc:
            errors.append(exc)

    def _writer() -> None:
        try:
            app_m = ContextMemoryApp.create(db_path=db_path)
            for i in range(5):
                app_m.memories.save_memory(pid, "Conventions", f"Rule {i}", f"Concurrent rule {i} content.")
            app_m.shutdown()
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=_indexer),
        threading.Thread(target=_reader),
        threading.Thread(target=_reader),
        threading.Thread(target=_writer),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors


def test_cache_not_invalidated_by_unrelated_memory_and_fts_update(tmp_path: Path) -> None:
    proj = tmp_path / "cache_prec"
    proj.mkdir()
    (proj / "auth.py").write_text('"""Auth."""\ndef verify():\n    return True\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "cprec.db")
    pid = cm.projects.initialize(str(proj))["project_id"]
    m_rel = cm.memories.save_memory(pid, "Architecture", "Auth verify", "verify() checks JWT signature.")

    p1 = cm.context.prepare_context(pid, "verify JWT", intel_repo=cm.intel_repo)
    assert p1["cache_status"] == "miss_prepared"

    # Adding an unrelated memory does NOT invalidate the auth cache package
    cm.memories.save_memory(pid, "Decisions", "UI theme", "Use dark theme for dashboard.")
    p2 = cm.context.prepare_context(pid, "verify JWT", intel_repo=cm.intel_repo)
    assert p2["cache_status"] == "hit"

    # Updating the relevant memory DOES invalidate the auth cache package & updates FTS5
    cm.memories.update_memory(m_rel["id"], "verify() checks EdDSA token signature.", "Upgraded algo")
    p3 = cm.context.prepare_context(pid, "verify JWT", intel_repo=cm.intel_repo)
    assert p3["cache_status"] == "miss_prepared"

    fts_hits = cm.memories.search_memories(pid, "EdDSA")
    assert any(h["id"] == m_rel["id"] for h in fts_hits)
