"""Dependency-aware knowledge invalidation, symbol diffing, and change intelligence engine."""

from __future__ import annotations

from typing import Any

from context_memory.indexing.dependency_analyzer import DependencyAnalyzer
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.intelligence import IntelligenceRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.sessions import SessionRepository
from context_memory.storage.repositories.tasks import TaskRepository


class InvalidationEngine:
    """Tracks symbol diffs, dependency impacts, stale memories, and timeline events."""

    def __init__(
        self,
        file_repo: FileRepository,
        memory_repo: MemoryRepository,
        session_repo: SessionRepository,
        task_repo: TaskRepository,
        intel_repo: IntelligenceRepository,
        dep_analyzer: DependencyAnalyzer,
    ) -> None:
        self.file_repo = file_repo
        self.memory_repo = memory_repo
        self.session_repo = session_repo
        self.task_repo = task_repo
        self.intel_repo = intel_repo
        self.dep_analyzer = dep_analyzer

    def on_file_indexed(
        self,
        project_id: str,
        file_id: str,
        relative_path: str,
        language: str,
        text: str,
        change_type: str,
        old_hash: str,
        new_hash: str,
        known_files_map: dict[str, str] | None = None,
        known_paths: set[str] | None = None,
        record_timeline: bool = True,
        record_change: bool = True,
        link_incoming: bool = True,
    ) -> dict[str, Any] | None:
        """Analyze symbol diffs and dependency impacts for a created/modified file."""
        old_syms = (
            {s["symbol_name"] for s in self.intel_repo.get_file_symbols(file_id)}
            if change_type == "modified"
            else set()
        )
        new_sym_objs, raw_deps = self.dep_analyzer.analyze(relative_path, language, text)
        new_syms = {s["symbol_name"] for s in new_sym_objs}

        added_symbols = sorted(new_syms - old_syms)
        removed_symbols = sorted(old_syms - new_syms)

        # Targeted path resolution: use provided map during bulk sync, or indexed IN(...) query for single-file sync
        if known_files_map is not None:
            all_files = known_files_map
            paths_set = known_paths if known_paths is not None else set(all_files.keys())
        else:
            candidates: list[str] = []
            for dep in raw_deps:
                candidates.extend(self.dep_analyzer.candidate_target_paths(relative_path, dep["target_path"]))
            all_files = self.file_repo.get_ids_by_relative_paths(project_id, candidates)
            paths_set = set(all_files.keys())

        resolved_deps: list[dict[str, Any]] = []
        for dep in raw_deps:
            target_rel = self.dep_analyzer.resolve_target_path(relative_path, dep["target_path"], paths_set)
            resolved_deps.append(
                {
                    "target_path": target_rel or dep["target_path"],
                    "target_file_id": all_files.get(target_rel) if target_rel else None,
                    "relation_type": dep["relation_type"],
                    "symbol_name": dep.get("symbol_name", ""),
                }
            )

        self.intel_repo.replace_file_symbols_and_deps(
            project_id, file_id, new_sym_objs, resolved_deps, is_new=(change_type == "created")
        )
        if link_incoming:
            self.intel_repo.link_incoming_dependencies(
                project_id,
                file_id,
                relative_path,
                resolver_fn=self.dep_analyzer.resolve_target_path,
            )

        dependents = self.intel_repo.get_dependents(file_id) if change_type == "modified" else []
        dependent_paths = [d["source_relative_path"] for d in dependents]

        affected_memory_ids: list[str] = []
        affected_tasks: list[str] = []
        affected_checkpoints: list[str] = []
        if change_type == "modified":
            # Mark memories linked to this file or its direct dependents stale (never deleting explicit memories)
            for dep in dependents:
                self.memory_repo.mark_stale_for_file(dep["source_file_id"])
            target_file_ids = [file_id, *(d["source_file_id"] for d in dependents)]
            affected_memory_ids = self.memory_repo.get_memory_ids_for_files(target_file_ids)

            # Invalidate cached context packages referencing this file or its dependents
            self.intel_repo.invalidate_context_packages_for_file(project_id, relative_path)
            for dp in dependent_paths:
                self.intel_repo.invalidate_context_packages_for_file(project_id, dp)

            # Identify affected active/paused tasks and checkpoints
            affected_tasks = [
                t["id"]
                for t in self.task_repo.list_tasks(project_id)
                if t["status"] in {"pending", "active", "paused"}
                and (relative_path in t["related_files"] or any(dp in t["related_files"] for dp in dependent_paths))
            ]
            for sess in self.session_repo.list_sessions(project_id):
                for cp in self.session_repo.get_checkpoints(sess["id"]):
                    if relative_path in cp.get("modified_files", []) or relative_path in (cp.get("file_hashes") or {}):
                        affected_checkpoints.append(cp["id"])

        change: dict[str, Any] | None = None
        if record_change:
            change = self.intel_repo.record_change_event(
                project_id=project_id,
                file_id=file_id,
                relative_path=relative_path,
                change_type=change_type,
                old_hash=old_hash,
                new_hash=new_hash,
                added_symbols=added_symbols,
                removed_symbols=removed_symbols,
                affected_dependents=dependent_paths,
                affected_memories=affected_memory_ids,
                affected_tasks=affected_tasks,
                affected_checkpoints=affected_checkpoints,
            )
        if record_timeline:
            self.intel_repo.record_timeline_event(
                project_id=project_id,
                event_type=f"file_{change_type}",
                entity_id=file_id,
                relative_path=relative_path,
                title=f"{change_type.capitalize()}: {relative_path}",
                details={
                    "added_symbols": added_symbols,
                    "removed_symbols": removed_symbols,
                    "affected_dependents": dependent_paths,
                },
            )
        return change

    def on_file_deleted(self, project_id: str, file_id: str, relative_path: str, old_hash: str) -> dict[str, Any]:
        old_syms = sorted(s["symbol_name"] for s in self.intel_repo.get_file_symbols(file_id))
        dependents = self.intel_repo.get_dependents(file_id)
        dependent_paths = [d["source_relative_path"] for d in dependents]
        self.intel_repo.invalidate_context_packages_for_file(project_id, relative_path)
        for dp in dependent_paths:
            self.intel_repo.invalidate_context_packages_for_file(project_id, dp)

        change = self.intel_repo.record_change_event(
            project_id=project_id,
            file_id=file_id,
            relative_path=relative_path,
            change_type="deleted",
            old_hash=old_hash,
            new_hash="",
            added_symbols=[],
            removed_symbols=old_syms,
            affected_dependents=dependent_paths,
            affected_memories=[],
            affected_tasks=[],
            affected_checkpoints=[],
        )
        self.intel_repo.record_timeline_event(
            project_id=project_id,
            event_type="file_deleted",
            entity_id=file_id,
            relative_path=relative_path,
            title=f"Deleted: {relative_path}",
            details={"removed_symbols": old_syms, "affected_dependents": dependent_paths},
        )
        return change

    def get_invalidation_status(self, project_id: str) -> dict[str, Any]:
        memories = self.memory_repo.list_by_project(project_id)
        by_freshness: dict[str, int] = {}
        for m in memories:
            f = str(m.get("freshness", "current"))
            by_freshness[f] = by_freshness.get(f, 0) + 1
        return {
            "project_id": project_id,
            "memories_by_freshness": by_freshness,
            "recent_change_events": self.intel_repo.list_change_events(project_id, limit=15),
        }
