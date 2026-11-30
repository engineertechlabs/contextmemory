"""Milestone 6.1 tests: dependency graph constructs, cache isolation, historical decisions, and concurrency."""

from __future__ import annotations

import threading
from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_ts_dependency_graph_constructs_and_circular_deps(tmp_path: Path) -> None:
    proj = tmp_path / "ts_graph"
    proj.mkdir()
    (proj / "src").mkdir()
    (proj / "src" / "types.ts").write_text("export interface User { id: string; }\n", encoding="utf-8")
    (proj / "src" / "a.ts").write_text(
        "import type { User } from './types';\n"
        "import { b } from './b';\n"
        "export const a = () => b();\n",
        encoding="utf-8",
    )
    (proj / "src" / "b.ts").write_text(
        "import { a } from './a';\n"
        "export const b = () => a();\n",
        encoding="utf-8",
    )
    (proj / "src" / "index.ts").write_text(
        "export { a } from './a';\n"
        "export * from './types';\n"
        "export async function loadLazy() { return import('./b'); }\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "ts_graph.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    edges = cm.intel_repo.get_dependency_graph(pid)["edges"]
    pairs = {(e["source_path"], e["resolved_target_path"], e["symbol_name"]) for e in edges}

    assert ("src/a.ts", "src/types.ts", "static") in pairs
    assert ("src/a.ts", "src/b.ts", "static") in pairs
    assert ("src/b.ts", "src/a.ts", "static") in pairs  # circular
    assert ("src/index.ts", "src/a.ts", "reexport") in pairs
    assert ("src/index.ts", "src/types.ts", "reexport") in pairs
    assert ("src/index.ts", "src/b.ts", "dynamic") in pairs

    # Delete types.ts -> edges referencing it become unresolved/cleaned, no crash
    (proj / "src" / "types.ts").unlink()
    cm.projects.sync(pid)
    assert any(
        e["source_path"] == "src/a.ts" and e["resolved_target_path"] is None
        for e in cm.intel_repo.get_dependency_graph(pid)["edges"]
    )


def test_context_cache_unrelated_vs_relevant_invalidation(tmp_path: Path) -> None:
    proj = tmp_path / "cache_iso"
    proj.mkdir()
    auth_f = proj / "auth.py"
    other_f = proj / "utils.py"
    auth_f.write_text('"""Auth."""\ndef login():\n    return True\n', encoding="utf-8")
    other_f.write_text('"""Utils."""\ndef format_date():\n    return "2026"\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "cache.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    p1 = cm.context.prepare_context(pid, "login auth", intel_repo=cm.intel_repo)
    assert p1["cache_status"] == "miss_prepared"

    # Modify unrelated utils.py -> auth cache package stays valid!
    other_f.write_text('"""Utils v2."""\ndef format_date_v2():\n    return "2026"\n', encoding="utf-8")
    cm.projects.sync(pid)
    p2 = cm.context.prepare_context(pid, "login auth", intel_repo=cm.intel_repo)
    assert p2["cache_status"] == "hit"

    # Modify relevant auth.py -> auth cache package invalidated!
    auth_f.write_text('"""Auth v2."""\ndef login_v2():\n    return True\n', encoding="utf-8")
    cm.projects.sync(pid)
    p3 = cm.context.prepare_context(pid, "login auth", intel_repo=cm.intel_repo)
    assert p3["cache_status"] == "miss_prepared"


def test_historical_decision_preserved_and_concurrent_writes(tmp_path: Path) -> None:
    proj = tmp_path / "hist_proj"
    proj.mkdir()
    svc = proj / "service.py"
    svc.write_text("def run():\n    return 1\n", encoding="utf-8")

    db_path = tmp_path / "hist.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    pid = cm.projects.initialize(str(proj))["project_id"]

    dec = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Use SQLite WAL",
        content="SQLite WAL chosen for local durability.",
        source_references=[{"relative_path": "service.py"}],
    )
    impl = cm.memories.save_memory(
        project_id=pid,
        category="Implementation",
        title="service.py run()",
        content="run() returns 1.",
        source_references=[{"relative_path": "service.py"}],
    )

    svc.write_text("def run():\n    return 2\n", encoding="utf-8")
    cm.projects.sync(pid)

    dec_mem = cm.memory_repo.get_by_id(dec["id"])
    assert dec_mem is not None and dec_mem["provenance_status"] == "historical_decision"
    assert dec_mem["content"] == "SQLite WAL chosen for local durability."
    impl_mem = cm.memory_repo.get_by_id(impl["id"])
    assert impl_mem is not None and impl_mem["freshness"] == "stale"
    assert impl_mem["provenance_status"] == "stale_evidence"

    # Concurrent sync + retrieval
    errors: list[Exception] = []

    def _worker(i: int) -> None:
        try:
            app_i = ContextMemoryApp.create(db_path=db_path)
            app_i.context.retrieve(pid, "SQLite WAL service")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
