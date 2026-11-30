"""Unit tests for dirty queue, watcher, symlink safety, freshness-aware retrieval, analytics, and lifecycle."""

from __future__ import annotations

import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_dirty_queue_coalescing_and_recovery(tmp_path: Path) -> None:
    proj = tmp_path / "dirty_proj"
    proj.mkdir()
    (proj / "a.py").write_text("x = 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    d1 = cm.dirty_repo.enqueue(pid, "a.py", "created")
    d2 = cm.dirty_repo.enqueue(pid, "a.py", "modified")
    assert d1["id"] == d2["id"]
    assert d2["event_type"] == "modified"
    assert cm.dirty_repo.count_pending(pid) == 1

    claimed = cm.dirty_repo.claim_pending(pid)
    assert len(claimed) == 1
    assert claimed[0]["status"] == "processing"

    # Simulate restart recovery
    recovered = cm.dirty_repo.reset_stale_processing()
    assert recovered == 1
    assert cm.dirty_repo.count_pending(pid) == 1


def test_scanner_blocks_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("top secret", encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "good.py").write_text("print('ok')\n", encoding="utf-8")
    escape_link = proj / "escape.txt"
    escape_link.symlink_to(outside)

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    scanned = cm.projects.scanner.scan(proj)
    rel_paths = {p.relative_to(proj).as_posix() for p in scanned}
    assert rel_paths == {"good.py"}


def test_watchdog_detects_changes_and_ignores_temp_and_env(tmp_path: Path) -> None:
    proj = tmp_path / "watch_proj"
    proj.mkdir()
    (proj / "mod.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    cm.settings.debounce_seconds = 0.08
    pid = cm.projects.initialize(str(proj))["project_id"]

    cm.watcher.start()
    try:
        cm.watcher.watch_project(pid, proj)

        # Write ignored files + a tracked file modification
        (proj / ".env").write_text("SECRET=123\n", encoding="utf-8")
        (proj / "scratch.tmp").write_text("temp\n", encoding="utf-8")
        (proj / "mod.py").write_text("def hello_v2():\n    return 'v2'\n", encoding="utf-8")

        deadline = time.monotonic() + 4.0
        found_v2 = False
        while time.monotonic() < deadline:
            summaries = cm.file_repo.get_latest_summaries(pid)
            if any("hello_v2" in s["summary"] for s in summaries):
                found_v2 = True
                break
            time.sleep(0.05)

        assert found_v2, "Watcher + worker did not index modified mod.py in time"
        indexed_paths = {f["relative_path"] for f in cm.file_repo.get_by_project(pid)}
        assert ".env" not in indexed_paths
        assert "scratch.tmp" not in indexed_paths
    finally:
        cm.shutdown()


def test_freshness_aware_retrieval_and_memory_isolation(tmp_path: Path) -> None:
    proj = tmp_path / "fresh_proj"
    proj.mkdir()
    auth_file = proj / "auth.py"
    auth_file.write_text('"""Auth v1."""\ndef authenticate():\n    return "v1"\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    linked_mem = cm.memories.save_memory(
        project_id=pid,
        category="Implementation",
        title="Auth authenticate function",
        content="authenticate() returns v1 string.",
        source_references=[{"relative_path": "auth.py"}],
        importance=4,
    )
    unlinked_mem = cm.memories.save_memory(
        project_id=pid,
        category="Constraints",
        title="No external auth APIs",
        content="Authentication must remain 100% local without external HTTP calls.",
        importance=5,
    )

    # Modify auth.py directly on disk without calling sync()
    auth_file.write_text('"""Auth v2."""\ndef verify_token():\n    return "v2"\n', encoding="utf-8")

    pkg = cm.context.retrieve(
        pid,
        "auth authenticate verify_token",
        actual_agent_input_tokens=450,
        source_tokens_read=120,
    )

    # Summary was regenerated on the fly
    summaries = {s["relative_path"]: s["summary"] for s in pkg["relevant_file_summaries"]}
    assert "auth.py" in summaries
    assert "verify_token" in summaries["auth.py"]

    # Linked memory marked stale, unlinked constraint remains current
    refreshed_linked = cm.memory_repo.get_by_id(linked_mem["id"])
    refreshed_unlinked = cm.memory_repo.get_by_id(unlinked_mem["id"])
    assert refreshed_linked is not None and refreshed_linked["freshness"] == "stale"
    assert refreshed_unlinked is not None and refreshed_unlinked["freshness"] == "current"

    metrics = cm.metrics.get_summary(pid)
    assert metrics["actual_agent_input_tokens"] == 450
    assert metrics["source_tokens_read_by_agent"] == 120
    assert metrics["cache_misses"] >= 1
    assert "measurement_note" in metrics


def test_lifecycle_hooks_quality_filter(tmp_path: Path) -> None:
    proj = tmp_path / "life_proj"
    proj.mkdir()
    (proj / "main.py").write_text("def main():\n    pass\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    start = cm.lifecycle.on_session_start(str(proj), "Lifecycle Task")
    sid = start["session"]["session_id"]

    res = cm.lifecycle.on_task_complete(
        session_id=sid,
        task_summary="Completed main setup",
        completed_work=["Initialized main.py"],
        modified_files=["main.py"],
        candidate_memories=[
            {
                "category": "Decisions",
                "title": "Use Typer for CLI",
                "content": "Selected Typer because it provides type-safe CLI parsing.",
                "verified": True,
                "importance": 4,
            },
            {
                "category": "RandomNoise",
                "title": "Too short",
                "content": "ok",
                "verified": False,
            },
        ],
    )
    assert len(res["persisted_memory_ids"]) == 1
    assert res["skipped_low_signal"] == 1
    saved = cm.memory_repo.get_by_id(res["persisted_memory_ids"][0])
    assert saved is not None
    assert saved["provenance_status"] == "verified"
