"""Milestone 6.3 tests: verification modes, targeted path lookup, and 10k-file single-file sync."""

from __future__ import annotations

import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_verification_modes_and_targeted_lookup(tmp_path: Path) -> None:
    proj = tmp_path / "modes"
    proj.mkdir()
    (proj / "a.py").write_text("import b\n", encoding="utf-8")
    (proj / "b.py").write_text("x = 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "modes.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    meta_res = cm.projects.sync(pid, verification_mode="metadata_only")
    assert meta_res["verification_mode"] == "metadata_only"
    assert meta_res["changed_files"] == []

    inc_res = cm.projects.sync(pid, verification_mode="incremental")
    assert inc_res["verification_mode"] == "incremental"

    full_res = cm.projects.sync(pid, verification_mode="full")
    assert full_res["verification_mode"] == "full"

    lookup = cm.file_repo.get_ids_by_relative_paths(pid, ["a.py", "missing.py"])
    assert set(lookup.keys()) == {"a.py"}


def test_single_file_update_in_10000_file_project(tmp_path: Path) -> None:
    proj = tmp_path / "ten_k"
    proj.mkdir()
    for i in range(10000):
        (proj / f"m_{i:05d}.py").write_text(f"def f_{i}():\n    return {i}\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "ten_k.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Add a new file importing an existing file, and measure single-file sync
    (proj / "new_caller.py").write_text("import m_00042\ndef call():\n    return m_00042.f_42()\n", encoding="utf-8")
    t0 = time.perf_counter()
    status = cm.indexer.sync_single_file(pid, proj, "new_caller.py")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert status == "updated"
    assert elapsed_ms < 50.0, f"Single-file sync on 10k files took {elapsed_ms:.1f}ms"

    graph = cm.intel_repo.get_dependency_graph(pid, relative_path="new_caller.py")
    assert any(e["resolved_target_path"] == "m_00042.py" for e in graph["edges"])
    cm.shutdown()
