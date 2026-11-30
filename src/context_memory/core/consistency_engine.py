"""Architectural consistency analysis and transparent project health diagnostics."""

from __future__ import annotations

from typing import Any

from context_memory.storage.repositories.dirty_files import DirtyFileRepository
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.intelligence import IntelligenceRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


class ConsistencyEngine:
    """Detects documentation/code drift, broken dependencies, stale checkpoints, and conflicts."""

    def __init__(
        self,
        project_repo: ProjectRepository,
        file_repo: FileRepository,
        memory_repo: MemoryRepository,
        session_repo: SessionRepository,
        task_repo: TaskRepository,
        dirty_repo: DirtyFileRepository,
        intel_repo: IntelligenceRepository,
    ) -> None:
        self.project_repo = project_repo
        self.file_repo = file_repo
        self.memory_repo = memory_repo
        self.session_repo = session_repo
        self.task_repo = task_repo
        self.dirty_repo = dirty_repo
        self.intel_repo = intel_repo

    def run_consistency_check(self, project_id: str) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")

        warnings: list[dict[str, Any]] = []
        active_files = {f["relative_path"]: f for f in self.file_repo.get_by_project(project_id)}

        # 1. Broken relative dependencies
        graph = self.intel_repo.get_dependency_graph(project_id)
        for edge in graph["edges"]:
            if edge["relation_type"] == "imports" and edge["resolved_target_path"] is None:
                if str(edge["target_path"]).startswith("."):
                    warnings.append(
                        {
                            "warning_type": "broken_dependency",
                            "severity": "high",
                            "description": f"{edge['source_path']} imports unresolved relative module '{edge['target_path']}'.",
                            "affected_sources": [edge["source_path"], edge["target_path"]],
                            "evidence": f"Import '{edge['target_path']}' did not resolve to any indexed file.",
                            "confidence": 0.9,
                            "suggested_investigation": f"Check whether '{edge['target_path']}' was renamed, moved, or deleted.",
                        }
                    )

        # 2. Outdated checkpoints referencing modified or deleted files
        for sess in self.session_repo.list_sessions(project_id):
            for cp in self.session_repo.get_checkpoints(sess["id"]):
                stale_refs: list[str] = []
                for rel, old_hash in (cp.get("file_hashes") or {}).items():
                    frec = active_files.get(rel)
                    if not frec or frec["file_hash"] != old_hash:
                        stale_refs.append(rel)
                for rel in cp.get("modified_files", []):
                    if rel not in active_files and rel not in stale_refs:
                        stale_refs.append(rel)
                if stale_refs:
                    warnings.append(
                        {
                            "warning_type": "outdated_checkpoint",
                            "severity": "medium",
                            "description": f"Checkpoint '{cp['summary'][:60]}' references modified or deleted files.",
                            "affected_sources": stale_refs,
                            "evidence": f"Files changed or missing since checkpoint {cp['id']}: {', '.join(stale_refs)}.",
                            "confidence": 0.95,
                            "suggested_investigation": "Verify current source files before resuming from this checkpoint.",
                        }
                    )

        # 3. Removed symbols still referenced in current memories/docs
        recent_changes = self.intel_repo.list_change_events(project_id, limit=20)
        removed_map: dict[str, str] = {}
        for ch in recent_changes:
            for sym in ch.get("removed_symbols", []):
                if len(sym) > 3:
                    removed_map[sym] = ch["relative_path"]

        memories = self.memory_repo.list_by_project(project_id)
        if removed_map:
            for m in memories:
                if m["freshness"] != "current":
                    continue
                for sym, origin in removed_map.items():
                    if sym in m["content"]:
                        warnings.append(
                            {
                                "warning_type": "documentation_code_drift",
                                "severity": "medium",
                                "description": f"Memory '{m['title']}' references removed symbol '{sym}' from {origin}.",
                                "affected_sources": [origin, *[s.get("relative_path", "") for s in m.get("sources", []) if s.get("relative_path")]],
                                "evidence": f"Symbol '{sym}' was removed from {origin}, but memory {m['id']} is still marked current.",
                                "confidence": 0.75,
                                "suggested_investigation": f"Review memory {m['id']} against current {origin}.",
                            }
                        )
                        break

        # 4. Conflicting current decisions
        decisions = [m for m in memories if m["category"] == "Decisions" and m["freshness"] == "current"]
        for i in range(len(decisions)):
            for j in range(i + 1, len(decisions)):
                d1, d2 = decisions[i], decisions[j]
                if d1["content"].strip().lower() == d2["content"].strip().lower():
                    continue
                words1 = {w.lower() for w in d1["content"].split() if len(w) > 4}
                words2 = {w.lower() for w in d2["content"].split() if len(w) > 4}
                overlap = words1 & words2
                if len(overlap) >= 3:
                    warnings.append(
                        {
                            "warning_type": "conflicting_decisions",
                            "severity": "medium",
                            "description": f"Potentially conflicting decisions: '{d1['title']}' vs '{d2['title']}'.",
                            "affected_sources": [d1["id"], d2["id"]],
                            "evidence": f"Shared topic terms: {', '.join(sorted(overlap)[:6])}.",
                            "confidence": 0.65,
                            "suggested_investigation": "Confirm which decision is authoritative and mark the superseded one.",
                        }
                    )

        persisted = self.intel_repo.replace_consistency_warnings(project_id, warnings)
        return {
            "project_id": project_id,
            "warning_count": len(persisted),
            "warnings": persisted,
        }

    def get_project_health(self, project_id: str) -> dict[str, Any]:
        consistency = self.run_consistency_check(project_id)
        warnings = consistency["warnings"]
        stale_memories = self.memory_repo.count_stale(project_id)
        unresolved_tasks = len(
            [t for t in self.task_repo.list_tasks(project_id) if t["status"] in {"pending", "active", "paused"}]
        )
        pending_dirty = self.dirty_repo.count_pending(project_id)

        broken_deps = sum(1 for w in warnings if w["warning_type"] == "broken_dependency")
        outdated_cps = sum(1 for w in warnings if w["warning_type"] == "outdated_checkpoint")
        conflicting_decs = sum(1 for w in warnings if w["warning_type"] == "conflicting_decisions")
        drift_warnings = sum(1 for w in warnings if w["warning_type"] == "documentation_code_drift")

        if broken_deps > 0:
            status = "degraded"
        elif stale_memories > 0 or outdated_cps > 0 or conflicting_decs > 0 or drift_warnings > 0:
            status = "attention_needed"
        else:
            status = "healthy"

        return {
            "project_id": project_id,
            "health_status": status,
            "metrics": {
                "stale_memories": stale_memories,
                "broken_dependencies": broken_deps,
                "outdated_checkpoints": outdated_cps,
                "conflicting_decisions": conflicting_decs,
                "documentation_code_drift": drift_warnings,
                "unresolved_tasks": unresolved_tasks,
                "pending_dirty_files": pending_dirty,
            },
            "warnings": warnings,
        }
