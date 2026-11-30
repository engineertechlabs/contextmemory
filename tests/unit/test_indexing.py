"""Unit tests for project scanning, exclusions, and incremental indexing."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_scanner_excludes_sensitive_and_ignored_files(tmp_path: Path) -> None:
    proj = tmp_path / "sample_proj"
    proj.mkdir()
    (proj / "pyproject.toml").write_text('[project]\nname = "sample"\n', encoding="utf-8")
    (proj / "app.py").write_text('"""Main app."""\ndef run():\n    return 1\n', encoding="utf-8")
    (proj / ".env").write_text("SECRET_KEY=supersecret\n", encoding="utf-8")
    (proj / ".env.production").write_text("API_TOKEN=secret\n", encoding="utf-8")
    (proj / "private.key").write_text("PRIVATE KEY\n", encoding="utf-8")
    (proj / "id_rsa").write_text("SSH KEY\n", encoding="utf-8")
    (proj / "node_modules").mkdir()
    (proj / "node_modules" / "pkg.js").write_text("module.exports = {};\n", encoding="utf-8")
    (proj / ".git").mkdir()
    (proj / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (proj / "binary.dat").write_bytes(b"\x00\x01\x02\x03")

    db_path = tmp_path / "memory.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    init_res = cm.projects.initialize(str(proj))

    assert init_res["registration_status"] == "registered"
    assert init_res["project_metadata"]["project_type"] == "python"

    indexed = cm.file_repo.get_by_project(init_res["project_id"])
    rel_paths = {f["relative_path"] for f in indexed}
    assert rel_paths == {"app.py", "pyproject.toml"}


def test_incremental_indexing_skips_unchanged_and_marks_stale_on_edit(tmp_path: Path) -> None:
    proj = tmp_path / "inc_proj"
    proj.mkdir()
    src = proj / "auth.py"
    src.write_text('"""Auth module."""\ndef login(user: str) -> bool:\n    return True\n', encoding="utf-8")
    readme = proj / "README.md"
    readme.write_text("# Project Title\n\nDetails here.\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    init_res = cm.projects.initialize(str(proj))
    pid = init_res["project_id"]

    # Save a memory linked to auth.py
    mem = cm.memories.save_memory(
        project_id=pid,
        category="Implementation",
        title="Auth login behavior",
        content="login() currently returns True for all users.",
        source_references=[{"relative_path": "auth.py", "source_location": "L2-L3"}],
        importance=4,
    )
    assert mem["freshness"] == "current"

    # Second sync with no changes -> 0 changed, 2 unchanged
    sync1 = cm.projects.sync(pid)
    assert sync1["changed_files"] == []
    assert set(sync1["unchanged_files"]) == {"README.md", "auth.py"}
    assert sync1["updated_summaries"] == 0

    # Modify auth.py and delete README.md
    src.write_text('"""Auth module."""\ndef login(user: str, password: str) -> bool:\n    return bool(password)\n', encoding="utf-8")
    readme.unlink()

    sync2 = cm.projects.sync(pid)
    assert sync2["changed_files"] == ["auth.py"]
    assert sync2["unchanged_files"] == []
    assert sync2["removed_files"] == ["README.md"]
    assert sync2["updated_summaries"] == 1
    assert sync2["stale_memories_marked"] == 1

    # Historical memory is preserved, but marked stale
    updated_mem = cm.memory_repo.get_by_id(mem["id"])
    assert updated_mem is not None
    assert updated_mem["freshness"] == "stale"
