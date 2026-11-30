"""Milestone 6.4 tests: real-project validation, DB backup/restore/integrity, watcher & security."""

from __future__ import annotations

import os
import time
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_real_world_three_repository_structures(tmp_path: Path) -> None:
    # 1. Python backend application (contextmemory itself)
    py_repo = Path(__file__).resolve().parents[2]
    cm = ContextMemoryApp.create(db_path=tmp_path / "m64.db")
    r_py = cm.projects.initialize(str(py_repo))
    pid_py = r_py["project_id"]
    assert r_py["project_metadata"]["project_type"] == "python"
    pkg_py = cm.context.retrieve(pid_py, "ContextEngine retrieve FTS5 SQLite")
    assert pkg_py["architecture_context"] or pkg_py["relevant_file_summaries"]

    # 2. TypeScript / React application (~/Projects/test if present, else synthetic TS app)
    ts_repo = Path.home() / "Projects" / "test"
    if not ts_repo.is_dir():
        ts_repo = tmp_path / "ts_app"
        ts_repo.mkdir()
        (ts_repo / "package.json").write_text('{"name":"ts-app","dependencies":{"next":"15.0.0"}}', encoding="utf-8")
        (ts_repo / "src").mkdir()
        (ts_repo / "src" / "app.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")
    r_ts = cm.projects.initialize(str(ts_repo))
    pid_ts = r_ts["project_id"]
    assert r_ts["project_metadata"]["project_type"] == "javascript/typescript"
    pkg_ts = cm.context.retrieve(pid_ts, "architecture typescript dependencies")
    assert pkg_ts["architecture_context"] or pkg_ts["relevant_file_summaries"]

    # 3. Mixed-language app with docs, YAML, SQL, Shell
    mixed = tmp_path / "mixed_repo"
    mixed.mkdir()
    (mixed / "README.md").write_text("# Mixed Platform\n\nAll API calls must use TLS.\n", encoding="utf-8")
    (mixed / "schema.sql").write_text("CREATE TABLE users (id TEXT PRIMARY KEY);\n", encoding="utf-8")
    (mixed / "config.yaml").write_text("port: 8080\nenv: local\n", encoding="utf-8")
    (mixed / "deploy.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
    r_mix = cm.projects.initialize(str(mixed))
    pid_mix = r_mix["project_id"]
    pkg_mix = cm.context.retrieve(pid_mix, "TLS API schema users")
    assert pkg_mix["constraints"]
    assert pkg_mix["relevant_file_summaries"]

    # Strict project isolation across all 3
    assert pid_py != pid_ts != pid_mix
    cm.shutdown()


def test_database_backup_restore_and_integrity_check(tmp_path: Path) -> None:
    proj = tmp_path / "bk_proj"
    proj.mkdir()
    (proj / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")
    db_path = tmp_path / "primary.db"
    backup_path = tmp_path / "backup" / "memory.bak.db"

    cm = ContextMemoryApp.create(db_path=db_path)
    pid = cm.projects.initialize(str(proj))["project_id"]
    mem = cm.memories.save_memory(pid, "Decisions", "Keep WAL", "Use WAL mode for durability.")

    ic = cm.db.integrity_check()
    assert ic["sqlite_integrity"] == "ok"
    assert ic["fts5_integrity"] is True

    cm.db.backup(backup_path)
    assert backup_path.is_file()

    # Mutate primary DB, then restore from backup
    cm.memories.update_memory(mem["id"], "Corrupted or unwanted edit", "test")
    cm.db.restore(backup_path)

    restored = cm.memory_repo.get_by_id(mem["id"])
    assert restored is not None
    assert restored["content"] == "Use WAL mode for durability."
    cm.shutdown()


def test_watcher_atomic_replace_and_reconciliation_recovery(tmp_path: Path) -> None:
    proj = tmp_path / "atom_proj"
    proj.mkdir()
    target = proj / "mod.py"
    target.write_text("def v1():\n    return 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "atom.db")
    cm.settings.debounce_seconds = 0.05
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Atomic replace via temp file + os.replace
    tmp_file = proj / ".mod.py.tmp"
    tmp_file.write_text("def v2_atomic():\n    return 2\n", encoding="utf-8")
    os.replace(tmp_file, target)

    # Periodic reconciliation recovers even if watcher missed an event
    cm.sync_worker._reconcile_all_projects()
    sums = {s["relative_path"]: s["summary"] for s in cm.file_repo.get_latest_summaries(pid)}
    assert "v2_atomic" in sums["mod.py"]
    cm.shutdown()


def test_security_path_traversal_and_permission_resilience(tmp_path: Path) -> None:
    proj = tmp_path / "sec_proj"
    proj.mkdir()
    (proj / "good.py").write_text("x = 1\n", encoding="utf-8")
    unreadable = proj / "locked.py"
    unreadable.write_text("secret = 1\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "sec.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Path traversal blocked
    assert cm.indexer.sync_single_file(pid, proj, "../../etc/passwd") == "excluded"

    # Unreadable file does not crash scanner/sync
    os.chmod(unreadable, 0o000)
    try:
        res = cm.projects.sync(pid)
        assert res["synchronization_status"] == "completed"
    finally:
        os.chmod(unreadable, 0o644)
        cm.shutdown()
