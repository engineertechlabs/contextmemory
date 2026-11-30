"""Audit tests for Markdown section-body extraction, knowledge persistence, explicit-memory protection, and query quality."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp


def test_markdown_section_body_and_empty_sections(tmp_path: Path) -> None:
    proj = tmp_path / "md_proj"
    proj.mkdir()
    (proj / "empty_sections.md").write_text("# Title\n\n## Empty One\n\n## Empty Two\n", encoding="utf-8")
    (proj / "guide.md").write_text(
        "---\nname: guide\ndescription: Service integration guide.\n---\n"
        "# Service Guide\n\n"
        "1. Always initialize the SDK before querying.\n"
        "2. Never expose admin tokens in browser code.\n\n"
        "## Data Flow\n"
        "- Requests pass through apiClient.ts.\n"
        "- Responses are validated with Zod.\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "md.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    sums = {s["relative_path"]: s["summary"] for s in cm.file_repo.get_latest_summaries(pid)}
    assert "Headings: Title; Empty One; Empty Two" in sums["empty_sections.md"]
    assert "Service integration guide." in sums["guide.md"]
    assert "Always initialize the SDK" in sums["guide.md"]
    assert "Requests pass through apiClient.ts" in sums["guide.md"]


def test_explicit_memory_protected_across_reindexing(tmp_path: Path) -> None:
    proj = tmp_path / "protect_proj"
    proj.mkdir()
    (proj / "src").mkdir()
    svc = proj / "src" / "services" / "authService.ts"
    svc.parent.mkdir(parents=True)
    svc.write_text(
        "import { client } from '../lib/client';\n"
        "export async function loginUser(email: string) { return client.login(email); }\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "protect.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    explicit = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Custom session timeout",
        content="Session tokens expire after 15 minutes of inactivity.",
        source_references=[{"relative_path": "src/services/authService.ts"}],
        importance=5,
    )

    # Modify source file and re-sync
    svc.write_text(
        "import { client } from '../lib/client';\n"
        "export async function loginUserV2(email: string) { return client.login(email); }\n",
        encoding="utf-8",
    )
    cm.projects.sync(pid)

    # Explicit memory is preserved (marked stale), never overwritten or deleted
    preserved = cm.memory_repo.get_by_id(explicit["id"])
    assert preserved is not None
    assert preserved["content"] == "Session tokens expire after 15 minutes of inactivity."
    assert preserved["freshness"] == "stale"

    # Extracted Implementation memory for authService.ts is updated to loginUserV2
    extracted = [
        m
        for m in cm.memory_repo.list_by_project(pid, category="Implementation")
        if m["source_type"] == "extracted"
    ]
    assert any("loginUserV2" in m["content"] for m in extracted)

    diag = cm.metrics.get_diagnostics(pid)
    assert "by_source_type" in diag["memories"]
    assert "by_category" in diag["memories"]
    assert diag["memories"]["by_source_type"].get("agent", 0) == 1
    assert diag["memories"]["by_source_type"].get("extracted", 0) >= 1


def test_real_world_six_queries_and_diagnostics(tmp_path: Path) -> None:
    real_proj = Path.home() / "Projects" / "test"
    if not real_proj.is_dir():
        pytest.skip("~/Projects/test not present")

    cm = ContextMemoryApp.create(db_path=tmp_path / "real_audit.db")
    pid = cm.projects.initialize(str(real_proj))["project_id"]

    diag = cm.metrics.get_diagnostics(pid)
    assert diag["memories"]["by_source_type"].get("extracted", 0) > 0
    assert diag["memories"]["by_category"].get("Architecture", 0) > 0
    assert diag["memories"]["by_category"].get("Constraints", 0) > 0

    queries = [
        "How does authentication work?",
        "How does authorization work?",
        "How does the application communicate with BB-Studio?",
        "What is the project architecture?",
        "How are datasets and permissions structured?",
        "What are the application's technical constraints?",
    ]
    for q in queries:
        pkg = cm.context.retrieve(pid, q)
        total_items = (
            len(pkg["architecture_context"])
            + len(pkg["constraints"])
            + len(pkg["related_decisions"])
            + len(pkg["relevant_memories"])
        )
        assert total_items > 0, f"No structured memories returned for query: {q}"
        assert pkg["relevant_file_summaries"], f"No file summaries returned for query: {q}"
        assert pkg["source_references"], f"No source references returned for query: {q}"
