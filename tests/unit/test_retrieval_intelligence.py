"""Tests for architecture extraction, SHA-256 deduplication, unified search, and exclusions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from context_memory.app import ContextMemoryApp


def test_exclusions_and_project_override(tmp_path: Path) -> None:
    proj = tmp_path / "ts_proj"
    proj.mkdir()
    (proj / "package.json").write_text(
        json.dumps(
            {
                "name": "demo-app",
                "version": "1.0.0",
                "scripts": {"dev": "vite", "build": "tsc && vite build"},
                "dependencies": {"react": "^19.0.0"},
                "devDependencies": {"typescript": "^5.8.0"},
            }
        ),
        encoding="utf-8",
    )
    (proj / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"strict": True, "target": "ES2022", "jsx": "react-jsx"}}),
        encoding="utf-8",
    )
    (proj / "tsconfig.tsbuildinfo").write_text('{"program":{}}', encoding="utf-8")
    (proj / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    (proj / "bundle.min.js").write_text("var a=1;", encoding="utf-8")
    (proj / ".cache").mkdir()
    (proj / ".cache" / "cached.json").write_text("{}", encoding="utf-8")
    (proj / ".contextmemory.toml").write_text(
        '[indexing]\nexcluded_files = ["ignore_me.txt"]\n',
        encoding="utf-8",
    )
    (proj / "ignore_me.txt").write_text("ignored by project override", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    indexed = {f["relative_path"] for f in cm.file_repo.get_by_project(pid)}
    assert "package.json" in indexed
    assert "tsconfig.json" in indexed
    assert "tsconfig.tsbuildinfo" not in indexed
    assert "package-lock.json" not in indexed
    assert "bundle.min.js" not in indexed
    assert ".cache/cached.json" not in indexed
    assert "ignore_me.txt" not in indexed


def test_content_aware_summarization_and_architecture_extraction(tmp_path: Path) -> None:
    proj = tmp_path / "arch_proj"
    proj.mkdir()
    (proj / "src").mkdir()
    (proj / "package.json").write_text(
        json.dumps(
            {
                "name": "studio-ui",
                "scripts": {"dev": "vite"},
                "dependencies": {"react": "^19.0.0", "zod": "^3.24.0"},
            }
        ),
        encoding="utf-8",
    )
    (proj / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"strict": True, "jsx": "react-jsx"}}),
        encoding="utf-8",
    )
    (proj / "src" / "main.tsx").write_text(
        "import React from 'react';\n"
        "import { createRoot } from 'react-dom/client';\n"
        "import { App } from './App';\n"
        "export function bootstrap() { return createRoot(document.body); }\n",
        encoding="utf-8",
    )
    (proj / "ARCHITECTURE.md").write_text(
        "# System Architecture\n\n"
        "The frontend uses React with strict TypeScript and Zod validation.\n\n"
        "## Security Constraints\n"
        "Client code must never store raw API secrets in localStorage.\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Summaries are content-aware
    sums = {s["relative_path"]: s["summary"] for s in cm.file_repo.get_latest_summaries(pid)}
    assert "studio-ui" in sums["package.json"]
    assert "strict" in sums["tsconfig.json"]
    assert "entry point" in sums["src/main.tsx"] and "./App" in sums["src/main.tsx"]
    assert "React with strict TypeScript" in sums["ARCHITECTURE.md"]

    # Architecture & Constraints populated without manual memory_save
    pkg = cm.context.retrieve(pid, "React TypeScript architecture constraints secrets")
    assert pkg["architecture_context"], "Expected non-empty architecture_context"
    assert pkg["constraints"], "Expected non-empty constraints"
    assert pkg["retrieval_diagnostics"], "Expected retrieval_diagnostics"
    assert all("retrieval_reason" in d and "provenance" in d for d in pkg["retrieval_diagnostics"])


def test_sha256_deduplication_and_independent_invalidation(tmp_path: Path) -> None:
    proj = tmp_path / "dup_proj"
    proj.mkdir()
    (proj / "docs").mkdir()
    (proj / "mirror").mkdir()
    identical_doc = "# Auth Guide\n\nTokens must be validated on every request.\n"
    (proj / "docs" / "auth.md").write_text(identical_doc, encoding="utf-8")
    (proj / "mirror" / "auth_copy.md").write_text(identical_doc, encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    pkg = cm.context.retrieve(pid, "Auth Guide Tokens validated")
    assert len(pkg["relevant_file_summaries"]) == 1
    assert pkg["duplicates_suppressed"] >= 1
    kept = pkg["relevant_file_summaries"][0]
    assert len(kept["duplicate_paths"]) == 1

    # Save explicit memory linked only to docs/auth.md
    mem = cm.memories.save_memory(
        project_id=pid,
        category="Conventions",
        title="Auth token rule",
        content="Validate tokens on every request.",
        source_references=[{"relative_path": "docs/auth.md"}],
    )

    # Modify mirror/auth_copy.md only -> docs/auth.md memory stays current
    (proj / "mirror" / "auth_copy.md").write_text("# Updated Mirror\n\nDifferent content.\n", encoding="utf-8")
    cm.projects.sync(pid)
    m_after = cm.memory_repo.get_by_id(mem["id"])
    assert m_after is not None and m_after["freshness"] == "current"

    # Now modify docs/auth.md -> linked memory becomes stale
    (proj / "docs" / "auth.md").write_text("# Auth Guide v2\n\nNew rules.\n", encoding="utf-8")
    cm.projects.sync(pid)
    m_stale = cm.memory_repo.get_by_id(mem["id"])
    assert m_stale is not None and m_stale["freshness"] == "stale"


def test_unified_search_across_sources(tmp_path: Path) -> None:
    proj = tmp_path / "search_proj"
    proj.mkdir()
    (proj / "README.md").write_text("# Billing Engine\n\nHandles invoice generation.\n", encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "memory.db")
    pid = cm.projects.initialize(str(proj))["project_id"]
    cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Invoice rounding",
        content="Use Decimal half-even rounding for billing invoices.",
    )

    all_hits = cm.memories.search_memories(pid, "invoice")
    source_types = {h["result_source_type"] for h in all_hits}
    assert "saved_memory" in source_types
    assert "file_summary" in source_types or "extracted_knowledge" in source_types

    only_saved = cm.memories.search_memories(pid, "invoice", source_types=["saved_memory"])
    assert all(h["result_source_type"] == "saved_memory" for h in only_saved)


def test_real_world_test_project_smoke(tmp_path: Path) -> None:
    real_proj = Path.home() / "Projects" / "test"
    if not real_proj.is_dir():
        pytest.skip("~/Projects/test not present")

    cm = ContextMemoryApp.create(db_path=tmp_path / "real_test.db")
    init_res = cm.projects.initialize(str(real_proj))
    pid = init_res["project_id"]
    assert init_res["project_metadata"]["indexed_files"] > 0

    indexed = {f["relative_path"] for f in cm.file_repo.get_by_project(pid)}
    assert "tsconfig.tsbuildinfo" not in indexed
    assert "package-lock.json" not in indexed

    search_hits = cm.memories.search_memories(pid, "architecture")
    assert len(search_hits) > 0

    pkg = cm.context.retrieve(pid, "project architecture typescript react")
    assert pkg["architecture_context"] or pkg["constraints"]
    assert pkg["relevant_file_summaries"]
