"""Milestone 6.7 tests: project-indexed FTS5 isolation, migration 006, and shared-DB latency."""

from __future__ import annotations

import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_multi_project_shared_db_zero_leakage_and_fast_small_project(tmp_path: Path) -> None:
    db_path = tmp_path / "shared_m67.db"
    p_large = tmp_path / "large_proj"
    p_small = tmp_path / "small_proj"
    p_large.mkdir()
    p_small.mkdir()

    for i in range(500):
        (p_large / f"doc_{i:03d}.md").write_text(
            f"# Doc {i}\n\nAuthentication and tokens handling guide {i}.\n",
            encoding="utf-8",
        )
    (p_small / "service.py").write_text(
        '"""Small auth service."""\ndef verify_auth_tokens(tok: str) -> bool:\n    return bool(tok)\n',
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=db_path)
    pid_large = cm.projects.initialize(str(p_large))["project_id"]
    pid_small = cm.projects.initialize(str(p_small))["project_id"]

    # Retrieve from small project in shared DB -> zero leakage from large_proj & fast
    t0 = time.perf_counter()
    pkg_small = cm.context.retrieve(pid_small, "auth tokens")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    small_paths = {f["relative_path"] for f in pkg_small["relevant_file_summaries"]}
    assert small_paths == {"service.py"}
    assert all(
        "Doc " not in m["title"]
        for b in ("architecture_context", "constraints", "related_decisions", "relevant_memories")
        for m in pkg_small[b]
    )
    assert elapsed_ms < 50.0

    # Verify FTS5 integrity after indexed project_id migration
    ic = cm.db.integrity_check()
    assert ic["sqlite_integrity"] == "ok"
    assert ic["fts5_integrity"] is True
    assert pid_large != pid_small
    cm.shutdown()
