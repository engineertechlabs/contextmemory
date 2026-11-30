"""Knowledge Explorer & Explicit Memory Management dashboard service."""

from __future__ import annotations

from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.knowledge import (
    CreateExplicitMemoryRequest,
    DeleteMemoryResponse,
    KnowledgeDetailResponse,
    KnowledgeFeedbackItem,
    KnowledgeGraphEdge,
    KnowledgeGraphNode,
    KnowledgeGraphResponse,
    KnowledgeListItem,
    KnowledgeListResponse,
    KnowledgeRelationshipsResponse,
    KnowledgeSourceItem,
    KnowledgeStatisticsResponse,
    RelatedMemoryItem,
    RelatedSourceFileItem,
    SourceFileKnowledgeResponse,
    UpdateExplicitMemoryRequest,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


class MemoryNotFoundError(LookupError):
    """Raised when a requested memory_id does not exist in the project."""


class SourceFileNotFoundError(LookupError):
    """Raised when a requested file_id does not exist in the project."""


class ExplicitMemoryMutationError(ValueError):
    """Raised when attempting to mutate extracted knowledge as an explicit memory."""


def _classify_status(row: dict[str, Any]) -> str:
    cat = row.get("category", "")
    freshness = row.get("freshness", "current")
    prov = row.get("provenance_status", "")

    if prov == "superseded":
        return "superseded_decision"
    if prov == "conflicting":
        return "conflicting_decision"
    if cat == "Decisions" and (prov == "historical_decision" or freshness == "stale"):
        return "historical_decision"
    if freshness != "current" or prov in ("stale_evidence", "outdated"):
        return "stale_evidence"
    if cat == "Decisions" and prov == "unverified":
        return "unverified_decision"
    return "current_evidence"


def _to_list_item(row: dict[str, Any]) -> KnowledgeListItem:
    sources = row.get("sources") or []
    paths = [s.get("relative_path") for s in sources if s.get("relative_path")]
    raw_content = (row.get("content") or "").strip()
    preview = raw_content[:220] + ("…" if len(raw_content) > 220 else "")
    source_type = row.get("source_type", "agent")
    return KnowledgeListItem(
        id=row["id"],
        project_id=row["project_id"],
        category=row["category"],
        title=row["title"],
        content_preview=preview,
        record_kind="extracted" if source_type == "extracted" else "explicit",
        source_type=source_type,
        freshness=row.get("freshness", "current"),
        provenance_status=row.get("provenance_status", ""),
        status_badge=_classify_status(row),
        confidence=float(row.get("confidence", 0.85)),
        importance=int(row.get("importance", 3)),
        source_count=len(sources),
        primary_source_path=paths[0] if paths else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class KnowledgeDashboardService:
    """Provides project-scoped knowledge exploration, provenance, and explicit memory CRUD."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app

    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def get_statistics(self, project_id: str) -> KnowledgeStatisticsResponse:
        self._require_project(project_id)
        raw = self.cm.memory_repo.get_knowledge_statistics(project_id)
        return KnowledgeStatisticsResponse(project_id=project_id, **raw)

    def list_knowledge(
        self,
        project_id: str,
        *,
        origin: str = "all",
        category: str | None = None,
        status: str | None = None,
        file_id: str | None = None,
        source_path: str | None = None,
        query: str | None = None,
        sort: str = "updated_desc",
        limit: int = 25,
        offset: int = 0,
    ) -> KnowledgeListResponse:
        self._require_project(project_id)
        bounded_limit = max(1, min(100, limit))
        bounded_offset = max(0, offset)
        norm_cat = self.cm.memories.normalize_category(category) if category else None

        if origin not in ("all", "extracted", "explicit"):
            raise ValueError(f"Invalid origin '{origin}'. Allowed: all, extracted, explicit")

        res = self.cm.memory_repo.query_knowledge(
            project_id,
            origin=origin,
            category=norm_cat,
            status=status or None,
            file_id=file_id or None,
            source_path=source_path or None,
            query=query or None,
            sort=sort,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        items = [_to_list_item(r) for r in res["items"]]
        total = res["total"]
        return KnowledgeListResponse(
            project_id=project_id,
            items=items,
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
            has_more=(bounded_offset + len(items)) < total,
        )

    def get_detail(self, project_id: str, memory_id: str) -> KnowledgeDetailResponse:
        self._require_project(project_id)
        row = self.cm.memory_repo.get_by_id(memory_id)
        if not row or row.get("project_id") != project_id:
            raise MemoryNotFoundError(f"Knowledge entry '{memory_id}' not found in project '{project_id}'")

        sources = []
        for s in row.get("sources") or []:
            sh = s.get("source_hash") or ""
            ch = s.get("current_file_hash")
            sources.append(
                KnowledgeSourceItem(
                    file_id=s.get("file_id"),
                    relative_path=s.get("relative_path"),
                    source_hash=sh,
                    current_file_hash=ch,
                    source_location=s.get("source_location", ""),
                    file_modified_at=s.get("file_modified_at"),
                    hash_matches=(sh == ch) if (sh and ch) else None,
                )
            )
        feedback = [
            KnowledgeFeedbackItem(
                id=f["id"],
                feedback_type=f["feedback_type"],
                explanation=f.get("explanation", ""),
                created_at=f["created_at"],
            )
            for f in (row.get("feedback") or [])
        ]
        source_type = row.get("source_type", "agent")
        return KnowledgeDetailResponse(
            id=row["id"],
            project_id=row["project_id"],
            category=row["category"],
            title=row["title"],
            content=row["content"],
            record_kind="extracted" if source_type == "extracted" else "explicit",
            source_type=source_type,
            freshness=row.get("freshness", "current"),
            provenance_status=row.get("provenance_status", ""),
            status_badge=_classify_status(row),
            confidence=float(row.get("confidence", 0.85)),
            importance=int(row.get("importance", 3)),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            sources=sources,
            feedback=feedback,
        )

    def get_relationships(self, project_id: str, memory_id: str) -> KnowledgeRelationshipsResponse:
        self._require_project(project_id)
        raw = self.cm.memory_repo.get_knowledge_relationships(project_id, memory_id)
        if not raw:
            raise MemoryNotFoundError(f"Knowledge entry '{memory_id}' not found in project '{project_id}'")

        seen_ids: set[str] = set()
        related: list[RelatedMemoryItem] = []
        for r in raw["explicit_relations"]:
            seen_ids.add(r["id"])
            related.append(
                RelatedMemoryItem(
                    id=r["id"],
                    title=r["title"],
                    category=r["category"],
                    record_kind="extracted" if r["source_type"] == "extracted" else "explicit",
                    status_badge=_classify_status(r),
                    relation_type=r["relation_type"],
                )
            )
        for r in raw["shared_source_memories"]:
            if r["id"] in seen_ids:
                continue
            seen_ids.add(r["id"])
            related.append(
                RelatedMemoryItem(
                    id=r["id"],
                    title=r["title"],
                    category=r["category"],
                    record_kind="extracted" if r["source_type"] == "extracted" else "explicit",
                    status_badge=_classify_status(r),
                    relation_type="shared_source",
                )
            )

        return KnowledgeRelationshipsResponse(
            project_id=project_id,
            memory_id=memory_id,
            source_files=[RelatedSourceFileItem(**sf) for sf in raw["source_files"]],
            related_memories=related,
        )

    def get_by_source_file(self, project_id: str, file_id: str) -> SourceFileKnowledgeResponse:
        self._require_project(project_id)
        raw = self.cm.memory_repo.get_knowledge_by_source_file(project_id, file_id)
        if not raw:
            raise SourceFileNotFoundError(f"File '{file_id}' not found in project '{project_id}'")
        f = raw["file"]
        return SourceFileKnowledgeResponse(
            project_id=project_id,
            file_id=f["id"],
            relative_path=f["relative_path"],
            language=f["language"],
            file_hash=f["file_hash"],
            modified_at=f["modified_at"],
            items=[_to_list_item(r) for r in raw["items"]],
        )

    def create_explicit_memory(self, project_id: str, payload: CreateExplicitMemoryRequest) -> KnowledgeDetailResponse:
        self._require_project(project_id)
        refs = [{"relative_path": p.strip()} for p in payload.source_paths if p.strip()]
        created = self.cm.memories.save_memory(
            project_id=project_id,
            category=payload.category,
            title=payload.title,
            content=payload.content,
            source_references=refs,
            importance=payload.importance,
            source_type="user",
            confidence=payload.confidence,
        )
        return self.get_detail(project_id, created["id"])

    def update_explicit_memory(
        self,
        project_id: str,
        memory_id: str,
        payload: UpdateExplicitMemoryRequest,
    ) -> KnowledgeDetailResponse:
        self._require_project(project_id)
        norm_cat = self.cm.memories.normalize_category(payload.category) if payload.category is not None else None
        try:
            updated = self.cm.memory_repo.update_explicit(
                project_id,
                memory_id,
                title=payload.title,
                content=payload.content,
                category=norm_cat,
                importance=payload.importance,
                confidence=payload.confidence,
                update_reason=payload.update_reason.strip(),
            )
        except PermissionError as exc:
            raise ExplicitMemoryMutationError(str(exc)) from exc
        if not updated:
            raise MemoryNotFoundError(f"Explicit memory '{memory_id}' not found in project '{project_id}'")
        return self.get_detail(project_id, memory_id)

    def delete_explicit_memory(self, project_id: str, memory_id: str) -> DeleteMemoryResponse:
        self._require_project(project_id)
        try:
            deleted = self.cm.memory_repo.delete_explicit(project_id, memory_id)
        except PermissionError as exc:
            raise ExplicitMemoryMutationError(str(exc)) from exc
        if not deleted:
            raise MemoryNotFoundError(f"Explicit memory '{memory_id}' not found in project '{project_id}'")
        return DeleteMemoryResponse(project_id=project_id, memory_id=memory_id, deleted=True)

    def get_knowledge_graph(
        self,
        project_id: str,
        *,
        origin: str = "all",
        category: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 5000,
    ) -> KnowledgeGraphResponse:
        self._require_project(project_id)
        if origin not in ("all", "extracted", "explicit"):
            raise ValueError(f"Invalid origin '{origin}'. Allowed: all, extracted, explicit")
        norm_cat = self.cm.memories.normalize_category(category) if category else None
        raw = self.cm.memory_repo.get_knowledge_graph(project_id, limit=limit)
        stats = self.get_statistics(project_id)

        q = (query or "").strip().lower()
        filtered_nodes: list[dict[str, Any]] = []
        kept_ids: set[str] = set()
        for r in raw["nodes"]:
            rk = "extracted" if r.get("source_type") == "extracted" else "explicit"
            if origin != "all" and rk != origin:
                continue
            if norm_cat and r.get("category") != norm_cat:
                continue
            sb = _classify_status(r)
            if status:
                if status == "current" and r.get("freshness", "current") != "current":
                    continue
                if status == "stale" and r.get("freshness", "current") == "current" and sb not in ("stale_evidence", "historical_decision", "superseded_decision"):
                    continue
                if status not in ("current", "stale") and sb != status:
                    continue
            if q:
                hay = f"{r.get('title', '')} {r.get('category', '')} {' '.join(r.get('source_files') or [])}".lower()
                if q not in hay:
                    continue
            r["record_kind"] = rk
            r["status_badge"] = sb
            filtered_nodes.append(r)
            kept_ids.add(r["id"])

        degree_map: dict[str, int] = {nid: 0 for nid in kept_ids}
        filtered_edges: list[KnowledgeGraphEdge] = []
        for e in raw["edges"]:
            if e["source"] in kept_ids and e["target"] in kept_ids:
                degree_map[e["source"]] += 1
                degree_map[e["target"]] += 1
                filtered_edges.append(KnowledgeGraphEdge(**e))

        nodes = [
            KnowledgeGraphNode(
                id=r["id"],
                label=r["title"],
                title=r["title"],
                category=r["category"],
                record_kind=r["record_kind"],
                source_type=r.get("source_type", "agent"),
                freshness=r.get("freshness", "current"),
                provenance_status=r.get("provenance_status", ""),
                status_badge=r["status_badge"],
                confidence=float(r.get("confidence", 0.85)),
                importance=int(r.get("importance", 3)),
                degree=degree_map.get(r["id"], 0),
                source_count=len(r.get("source_files") or []),
                source_files=r.get("source_files") or [],
                source_file_ids=r.get("source_file_ids") or [],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in filtered_nodes
        ]

        return KnowledgeGraphResponse(
            project_id=project_id,
            nodes=nodes,
            edges=filtered_edges,
            node_count=len(nodes),
            edge_count=len(filtered_edges),
            total_count=raw["total_count"],
            truncated=raw["truncated"],
            statistics=stats,
        )
