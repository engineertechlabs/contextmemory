"""Unit tests for dependency graph, change intelligence, invalidation, consistency, and context cache."""

from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp


def test_dependency_graph_and_symbol_diff_invalidation(tmp_path: Path) -> None:
    proj = tmp_path / "dep_proj"
    proj.mkdir()
    (proj / "src").mkdir()
    svc = proj / "src" / "bbService.ts"
    app_tsx = proj / "src" / "App.tsx"

    svc.write_text(
        "export function legacyLogin(u: string) { return u; }\n"
        "export function fetchTasks() { return []; }\n",
        encoding="utf-8",
    )
    app_tsx.write_text(
        "import { legacyLogin, fetchTasks } from './bbService';\n"
        "export function App() { return legacyLogin('a'); }\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "dep.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    graph = cm.intel_repo.get_dependency_graph(pid)
    assert any(
        e["source_path"] == "src/App.tsx" and e["resolved_target_path"] == "src/bbService.ts"
        for e in graph["edges"]
    )

    # Save explicit memory linked to dependent App.tsx + historical decision
    app_mem = cm.memories.save_memory(
        project_id=pid,
        category="Implementation",
        title="App login flow",
        content="App.tsx calls legacyLogin from bbService.",
        source_references=[{"relative_path": "src/App.tsx"}],
    )
    dec_mem = cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Service layer boundary",
        content="All backend calls live in bbService.ts.",
        source_references=[{"relative_path": "src/bbService.ts"}],
    )

    # Modify bbService.ts: remove legacyLogin, add tokenLogin
    svc.write_text(
        "export function tokenLogin(token: string) { return token; }\n"
        "export function fetchTasks() { return []; }\n",
        encoding="utf-8",
    )
    cm.projects.sync(pid)

    changes = cm.intel_repo.list_change_events(pid, relative_path="src/bbService.ts")
    assert changes[0]["change_type"] == "modified"
    assert "tokenLogin" in changes[0]["added_symbols"]
    assert "legacyLogin" in changes[0]["removed_symbols"]
    assert "src/App.tsx" in changes[0]["affected_dependents"]

    # Dependent memory marked stale, historical decision preserved
    assert cm.memory_repo.get_by_id(app_mem["id"])["freshness"] == "stale"
    preserved_dec = cm.memory_repo.get_by_id(dec_mem["id"])
    assert preserved_dec is not None and preserved_dec["content"] == "All backend calls live in bbService.ts."


def test_consistency_check_broken_dep_drift_and_health(tmp_path: Path) -> None:
    proj = tmp_path / "cons_proj"
    proj.mkdir()
    (proj / "src").mkdir()
    (proj / "src" / "main.ts").write_text(
        "import { missingFn } from './doesNotExist';\nexport const x = 1;\n",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "cons.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    # Conflicting decisions
    cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Auth token storage A",
        content="Store authentication session tokens in HttpOnly cookies for security.",
    )
    cm.memories.save_memory(
        project_id=pid,
        category="Decisions",
        title="Auth token storage B",
        content="Store authentication session tokens in browser localStorage for convenience.",
    )

    health = cm.consistency.get_project_health(pid)
    assert health["health_status"] == "degraded"
    assert health["metrics"]["broken_dependencies"] >= 1
    assert health["metrics"]["conflicting_decisions"] >= 1


def test_proactive_context_prepare_and_invalidation(tmp_path: Path) -> None:
    proj = tmp_path / "prep_proj"
    proj.mkdir()
    mod = proj / "auth.py"
    mod.write_text('"""Auth module."""\ndef verify():\n    return True\n', encoding="utf-8")

    cm = ContextMemoryApp.create(db_path=tmp_path / "prep.db")
    pid = cm.projects.initialize(str(proj))["project_id"]

    p1 = cm.context.prepare_context(pid, "verify auth", intel_repo=cm.intel_repo)
    assert p1["cache_status"] == "miss_prepared"

    p2 = cm.context.prepare_context(pid, "verify auth", intel_repo=cm.intel_repo)
    assert p2["cache_status"] == "hit"

    # Modify auth.py -> invalidates cached context package
    mod.write_text('"""Auth module."""\ndef verify_v2():\n    return True\n', encoding="utf-8")
    cm.projects.sync(pid)

    cache_stat = cm.intel_repo.get_cache_status(pid)
    assert cache_stat["invalidated_packages"] >= 1

    p3 = cm.context.prepare_context(pid, "verify auth", intel_repo=cm.intel_repo)
    assert p3["cache_status"] == "miss_prepared"
