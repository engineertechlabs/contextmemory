"""Milestone 6.5 tests: retrieval quality (precision@5) and strict freshness edge cases."""

from __future__ import annotations

import os
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_retrieval_quality_precision_and_ranking(tmp_path: Path) -> None:
    proj = tmp_path / "qual_proj"
    proj.mkdir()
    (proj / "docs").mkdir()
    (proj / "src").mkdir()

    # Generic noisy markdown docs with repeated keywords
    for i in range(15):
        (proj / "docs" / f"noise_{i:02d}.md").write_text(
            f"# Note {i}\n\nGeneral note mentioning tokens and architecture in passing.\n",
            encoding="utf-8",
        )

    # High-signal source & docs
    (proj / "src" / "authService.ts").write_text(
        "export function authenticateJwt(token: string) { return token.length > 0; }\n"
        "export function refreshSessionToken(refreshToken: string) { return refreshToken; }\n",
        encoding="utf-8",
    )
    (proj / "docs" / "ARCHITECTURE.md").write_text(
        "# System Architecture\n\n"
        "Authentication uses JWT tokens verified in authService.ts.\n\n"
        "## Database Constraints\n"
        "All database queries must filter by project_id for tenant isolation.\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "qual.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    explicit_err = cm.memories.save_memory(
        project_id=pid,
        category="Errors",
        title="JWT clock skew error 401",
        content="Fixed 401 token validation failure by allowing 30s clock skew.",
        source_references=[{"relative_path": "src/authService.ts"}],
        importance=5,
    )
    explicit_dec = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Stateless JWT authentication",
        content="Selected stateless JWT tokens instead of server-side sessions.",
        source_references=[{"relative_path": "src/authService.ts"}],
        importance=5,
    )

    # 1. Authentication query -> authService.ts & JWT memories rank in top results
    pkg_auth = cm.context.retrieve(pid, "authenticateJwt refreshSessionToken JWT authentication")
    top_files = [f["relative_path"] for f in pkg_auth["relevant_file_summaries"][:5]]
    assert "src/authService.ts" in top_files

    # 2. Database constraints query -> ARCHITECTURE.md constraint returned
    pkg_db = cm.context.retrieve(pid, "database queries project_id tenant isolation")
    assert any("project_id" in c["content"] for c in pkg_db["constraints"])

    # 3. Error resolution query -> explicit error memory returned
    pkg_err = cm.context.retrieve(pid, "401 JWT clock skew error")
    assert any(m["id"] == explicit_err["id"] for m in pkg_err["relevant_memories"])

    # 4. Historical decision query -> explicit decision returned
    pkg_dec = cm.context.retrieve(pid, "stateless JWT sessions decision")
    assert any(d["id"] == explicit_dec["id"] for d in pkg_dec["related_decisions"])


def test_strict_freshness_unchanged_size_and_restored_mtime(tmp_path: Path) -> None:
    proj = tmp_path / "strict_proj"
    proj.mkdir()
    target = proj / "auth.py"
    target.write_text('"""Auth."""\ndef check_aaa():\n    return 1\n', encoding="utf-8")
    orig_stat = target.stat()

    cm = ContextMemoryApp.create(db_path=tmp_path / "strict.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Modify file with EXACT SAME byte size AND restored mtime!
    target.write_text('"""Auth."""\ndef check_bbb():\n    return 2\n', encoding="utf-8")
    os.utime(target, (orig_stat.st_atime, orig_stat.st_mtime))
    assert target.stat().st_size == orig_stat.st_size

    # Strict freshness_policy detects SHA-256 mismatch and regenerates summary!
    pkg = cm.context.retrieve(pid, "Auth check_aaa check_bbb")
    sums = {s["relative_path"]: s["summary"] for s in pkg["relevant_file_summaries"]}
    assert "check_bbb" in sums["auth.py"]
    assert pkg["cache_hit_rate"] < 1.0
    cm.shutdown()
