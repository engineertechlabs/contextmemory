"""Persistent memory manager with validation, unified search, and feedback."""

from __future__ import annotations

from typing import Any

from context_memory.core.ranking_engine import RankingEngine
from context_memory.retrieval.fulltext import FullTextSearch
from context_memory.storage.repositories.files import FileRepository
from context_memory.storage.repositories.memories import MemoryRepository
from context_memory.storage.repositories.projects import ProjectRepository


VALID_CATEGORIES: dict[str, str] = {
    "architecture": "Architecture",
    "decisions": "Decisions",
    "conventions": "Conventions",
    "implementation": "Implementation",
    "dependencies": "Dependencies",
    "errors": "Errors",
    "tasks": "Tasks",
    "constraints": "Constraints",
    "session": "Session",
}

VALID_FEEDBACK_TYPES = {
    "useful",
    "relevant",
    "partially_relevant",
    "irrelevant",
    "outdated",
    "incorrect",
    "conflicting",
    "superseded",
}
VALID_SOURCE_TYPES = {"saved_memory", "extracted_knowledge", "file_summary"}


class MemoryManager:
    """Manages persistent project memories, unified search, validation, and feedback."""

    def __init__(
        self,
        project_repo: ProjectRepository,
        memory_repo: MemoryRepository,
        fts: FullTextSearch,
        file_repo: FileRepository | None = None,
    ) -> None:
        self.project_repo = project_repo
        self.memory_repo = memory_repo
        self.fts = fts
        self.file_repo = file_repo
        self.ranking = RankingEngine()

    @staticmethod
    def normalize_category(category: str) -> str:
        key = category.strip().lower()
        if key not in VALID_CATEGORIES:
            allowed = ", ".join(VALID_CATEGORIES.values())
            raise ValueError(f"Invalid category '{category}'. Allowed: {allowed}")
        return VALID_CATEGORIES[key]

    def save_memory(
        self,
        project_id: str,
        category: str,
        title: str,
        content: str,
        source_references: list[dict[str, str]] | None = None,
        importance: int = 3,
        source_type: str = "agent",
        confidence: float = 0.85,
    ) -> dict[str, Any]:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        norm_cat = self.normalize_category(category)
        clamped_importance = max(1, min(5, int(importance)))
        clamped_conf = max(0.0, min(1.0, float(confidence)))

        return self.memory_repo.create(
            project_id=project_id,
            category=norm_cat,
            title=title.strip(),
            content=content.strip(),
            source_type=source_type,
            confidence=clamped_conf,
            importance=clamped_importance,
            source_references=source_references,
        )

    def search_memories(
        self,
        project_id: str,
        query: str,
        category: str | None = None,
        limit: int = 20,
        source_types: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Unified search across saved memories, extracted knowledge, and file summaries."""
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        norm_cat = self.normalize_category(category) if category else None

        allowed_sources = set(source_types) if source_types else set(VALID_SOURCE_TYPES)
        unknown = allowed_sources - VALID_SOURCE_TYPES
        if unknown:
            raise ValueError(f"Invalid source_types: {sorted(unknown)}. Allowed: {sorted(VALID_SOURCE_TYPES)}")

        results: list[dict[str, Any]] = []

        if "saved_memory" in allowed_sources or "extracted_knowledge" in allowed_sources:
            mem_hits = self.fts.search_memories(project_id=project_id, query=query, category=norm_cat, limit=limit * 2)
            if not mem_hits and not query.strip():
                mem_hits = self.memory_repo.list_by_project(project_id, category=norm_cat, limit=limit * 2)
            full_map = self.memory_repo.get_by_ids([m["id"] for m in mem_hits])
            for m in mem_hits:
                is_extracted = m.get("source_type") == "extracted"
                origin_type = "extracted_knowledge" if is_extracted else "saved_memory"
                if origin_type not in allowed_sources:
                    continue
                full = full_map.get(m["id"]) or dict(m)
                full["bm25_score"] = m.get("bm25_score", 0.0)
                full["result_source_type"] = origin_type
                full["origin"] = (
                    [s.get("relative_path") for s in full.get("sources", []) if s.get("relative_path")]
                    or [full.get("source_type", "agent")]
                )
                full["relevance_score"] = self.ranking.score_memory(full)
                results.append(full)

        if "file_summary" in allowed_sources and norm_cat is None:
            file_hits = self.fts.search_file_summaries(project_id=project_id, query=query, limit=limit * 2)
            ranked_files = self.ranking.rank_file_summaries(file_hits)
            dup_map = (
                self.file_repo.get_duplicate_paths_map(project_id, [f["file_hash"] for f in ranked_files])
                if self.file_repo
                else {}
            )
            seen_hashes: set[str] = set()
            for f in ranked_files:
                fhash = f.get("file_hash", "")
                if fhash and fhash in seen_hashes:
                    continue
                if fhash:
                    seen_hashes.add(fhash)
                all_paths = dup_map.get(fhash, [f["relative_path"]])
                results.append(
                    {
                        "id": f["file_id"],
                        "project_id": project_id,
                        "category": "FileSummary",
                        "title": f["relative_path"],
                        "content": f["summary"],
                        "source_type": "indexed_file",
                        "result_source_type": "file_summary",
                        "origin": all_paths,
                        "freshness": "current",
                        "provenance_status": "extracted",
                        "relevance_score": f["relevance_score"],
                        "file_hash": fhash,
                    }
                )

        results.sort(key=lambda r: float(r.get("relevance_score", 0.0)), reverse=True)
        return results[:limit]

    def update_memory(
        self,
        memory_id: str,
        updated_content: str | None = None,
        update_reason: str = "",
        *,
        project_id: str | None = None,
        title: str | None = None,
        category: str | None = None,
        source_references: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        if project_id is not None:
            norm_cat = self.normalize_category(category) if category is not None else None
            updated = self.memory_repo.update_explicit(
                project_id,
                memory_id,
                title=title,
                content=updated_content,
                category=norm_cat,
                source_references=source_references,
                update_reason=update_reason.strip(),
            )
            if not updated:
                raise ValueError(f"Unknown memory_id '{memory_id}' in project '{project_id}'")
            return updated
        if updated_content is None:
            raise ValueError("updated_content is required when project_id is not specified")
        updated = self.memory_repo.update(memory_id, updated_content.strip(), update_reason.strip())
        if not updated:
            raise ValueError(f"Unknown memory_id: {memory_id}")
        return updated

    def delete_memory(self, project_id: str, memory_id: str) -> bool:
        if not self.project_repo.get_by_id(project_id):
            raise ValueError(f"Unknown project_id: {project_id}")
        return self.memory_repo.delete_explicit(project_id, memory_id)

    def record_feedback(self, memory_id: str, feedback_type: str, explanation: str = "") -> dict[str, Any]:
        ftype = feedback_type.strip().lower()
        if ftype not in VALID_FEEDBACK_TYPES:
            raise ValueError(f"Invalid feedback_type '{feedback_type}'. Allowed: {sorted(VALID_FEEDBACK_TYPES)}")
        updated = self.memory_repo.add_feedback(memory_id, ftype, explanation.strip())
        if not updated:
            raise ValueError(f"Unknown memory_id: {memory_id}")
        return updated
