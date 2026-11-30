"""Decisions Explorer & Decision History dashboard service."""

from __future__ import annotations

from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.decisions import (
    AffectedComponentItem,
    CreateDecisionRequest,
    DecisionAlternativeItem,
    DecisionChainNode,
    DecisionConsequences,
    DecisionDetailResponse,
    DecisionEvidenceSourceItem,
    DecisionHistoryEvent,
    DecisionHistoryResponse,
    DecisionListItem,
    DecisionListResponse,
    DecisionRelationshipsResponse,
    DecisionStatisticsResponse,
    DecisionSupportingRecordItem,
    LinkConflictRequest,
    RelatedDecisionItem,
    ResolveConflictRequest,
    SupersedeDecisionRequest,
    TransitionDecisionRequest,
    UpdateDecisionRequest,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.repositories.decisions import (
    DecisionRepository,
    InvalidDecisionTransitionError,
    VALID_DECISION_CATEGORIES,
    VALID_DECISION_STATUSES,
)


class DecisionNotFoundError(LookupError):
    """Raised when a requested decision_id does not exist in the project."""


class DecisionMutationForbiddenError(ValueError):
    """Raised when attempting to edit extracted decision knowledge."""


def _to_list_item(d: dict[str, Any]) -> DecisionListItem:
    raw = (d.get("decision_statement") or d.get("content") or "").strip()
    summary = raw[:200] + ("…" if len(raw) > 200 else "")
    sources = d.get("sources") or []
    return DecisionListItem(
        id=d["id"],
        project_id=d["project_id"],
        title=d["title"],
        summary=summary,
        decision_category=d.get("decision_category") or "Architecture",
        status=d["status"],
        record_kind="extracted" if d.get("source_type") == "extracted" else "explicit",
        freshness=d.get("freshness", "current"),
        importance=int(d.get("importance", 3)),
        source_count=len(sources),
        superseded_by_id=d.get("superseded_by_id"),
        decided_at=d.get("decided_at") or d["created_at"],
        updated_at=d["updated_at"],
    )


def _to_detail_response(d: dict[str, Any]) -> DecisionDetailResponse:
    sources = []
    for s in d.get("sources") or []:
        sh = s.get("source_hash") or ""
        ch = s.get("current_file_hash")
        sources.append(
            DecisionEvidenceSourceItem(
                file_id=s.get("file_id"),
                relative_path=s.get("relative_path"),
                language=s.get("language"),
                source_hash=sh,
                current_file_hash=ch,
                source_location=s.get("source_location", ""),
                file_modified_at=s.get("file_modified_at"),
                hash_matches=(sh == ch) if (sh and ch) else None,
            )
        )

    alts = [
        DecisionAlternativeItem(**a) if isinstance(a, dict) else DecisionAlternativeItem(title=str(a))
        for a in (d.get("alternatives") or [])
    ]
    csq_raw = d.get("consequences") or {}
    csq = DecisionConsequences(**csq_raw) if isinstance(csq_raw, dict) else DecisionConsequences()

    return DecisionDetailResponse(
        id=d["id"],
        project_id=d["project_id"],
        title=d["title"],
        decision_category=d.get("decision_category") or "Architecture",
        status=d["status"],
        record_kind="extracted" if d.get("source_type") == "extracted" else "explicit",
        freshness=d.get("freshness", "current"),
        importance=int(d.get("importance", 3)),
        confidence=float(d.get("confidence", 0.85)),
        decision_statement=(d.get("decision_statement") or d.get("content") or "").strip(),
        problem_context=d.get("problem_context") or "",
        rationale=d.get("rationale") or "",
        constraints_text=d.get("constraints_text") or "",
        alternatives=alts,
        consequences=csq,
        superseded_by_id=d.get("superseded_by_id"),
        decided_at=d.get("decided_at") or d["created_at"],
        created_at=d["created_at"],
        updated_at=d["updated_at"],
        sources=sources,
        supporting_records=[DecisionSupportingRecordItem(**sr) for sr in (d.get("supporting_records") or [])],
    )


class DecisionsDashboardService:
    """Provides project-scoped decision exploration, lifecycle transitions, and supersession."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.repo = DecisionRepository(cm_app.db)

    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self.cm.project_repo.get_by_id(project_id)
        if not project:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return project

    def get_statistics(self, project_id: str) -> DecisionStatisticsResponse:
        self._require_project(project_id)
        return DecisionStatisticsResponse(project_id=project_id, **self.repo.get_statistics(project_id))

    def list_decisions(
        self,
        project_id: str,
        *,
        category: str | None = None,
        status: str | None = None,
        query: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        sort: str = "updated_desc",
        limit: int = 25,
        offset: int = 0,
    ) -> DecisionListResponse:
        self._require_project(project_id)
        if status and status not in VALID_DECISION_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Allowed: {', '.join(VALID_DECISION_STATUSES)}")
        if category and category not in VALID_DECISION_CATEGORIES:
            raise ValueError(f"Invalid category '{category}'.")

        bounded_limit = max(1, min(100, limit))
        bounded_offset = max(0, offset)
        res = self.repo.list_decisions(
            project_id,
            category=category,
            status=status,
            query=query,
            date_from=date_from,
            date_to=date_to,
            sort=sort,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        items = [_to_list_item(d) for d in res["items"]]
        return DecisionListResponse(
            project_id=project_id,
            items=items,
            total=res["total"],
            limit=bounded_limit,
            offset=bounded_offset,
            has_more=(bounded_offset + len(items)) < res["total"],
        )

    def get_detail(self, project_id: str, decision_id: str) -> DecisionDetailResponse:
        self._require_project(project_id)
        d = self.repo.get_detail(project_id, decision_id)
        if not d:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return _to_detail_response(d)

    def get_history(self, project_id: str, decision_id: str) -> DecisionHistoryResponse:
        self._require_project(project_id)
        raw = self.repo.get_history(project_id, decision_id)
        if not raw:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return DecisionHistoryResponse(
            project_id=project_id,
            decision_id=decision_id,
            events=[DecisionHistoryEvent(**e) for e in raw["events"]],
            supersession_chain=[DecisionChainNode(**n) for n in raw["supersession_chain"]],
        )

    def get_relationships(self, project_id: str, decision_id: str) -> DecisionRelationshipsResponse:
        self._require_project(project_id)
        raw = self.repo.get_relationships(project_id, decision_id)
        if not raw:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return DecisionRelationshipsResponse(
            project_id=project_id,
            decision_id=decision_id,
            supersedes=[RelatedDecisionItem(**r) for r in raw["supersedes"]],
            superseded_by=[RelatedDecisionItem(**r) for r in raw["superseded_by"]],
            conflicts=[RelatedDecisionItem(**r) for r in raw["conflicts"]],
            related=[RelatedDecisionItem(**r) for r in raw["related"]],
            affected_components=[AffectedComponentItem(**c) for c in raw["affected_components"]],
        )

    def get_graph(
        self,
        project_id: str,
        *,
        status: str | None = None,
        category: str | None = None,
        query: str | None = None,
        limit: int = 300,
    ) -> dict[str, Any]:
        """Return decision nodes and actual memory_relations / supersession edges for graph view."""
        self._require_project(project_id)
        listed = self.repo.list_decisions(
            project_id,
            status=status,
            category=category,
            query=query,
            sort="updated_desc",
            limit=max(1, min(limit, 500)),
            offset=0,
        )
        items = listed.get("items", [])
        node_ids = {str(d["id"]) for d in items}
        edges: list[dict[str, Any]] = []
        seen_edges: set[tuple[str, str, str]] = set()

        for d in items:
            did = str(d["id"])
            sup_by = d.get("superseded_by_id")
            if sup_by and str(sup_by) in node_ids:
                key = (str(sup_by), did, "supersedes")
                if key not in seen_edges:
                    seen_edges.add(key)
                    edges.append({"source": str(sup_by), "target": did, "relation_type": "supersedes", "origin": "supersession"})

        if node_ids:
            placeholders = ",".join("?" for _ in node_ids)
            with self.cm.db.read_only() as conn:
                rel_rows = conn.execute(
                    f"""
                    SELECT mr.source_memory_id, mr.target_memory_id, mr.relation_type
                    FROM memory_relations mr
                    WHERE mr.source_memory_id IN ({placeholders})
                      AND mr.target_memory_id IN ({placeholders})
                    """,
                    [*node_ids, *node_ids],
                ).fetchall()
            for r in rel_rows:
                s_id = str(r["source_memory_id"])
                t_id = str(r["target_memory_id"])
                rtype = str(r["relation_type"] or "related_to")
                key = (s_id, t_id, rtype)
                if key not in seen_edges:
                    seen_edges.add(key)
                    edges.append({"source": s_id, "target": t_id, "relation_type": rtype, "origin": "memory_relations"})

        deg_map: dict[str, int] = {nid: 0 for nid in node_ids}
        for e in edges:
            deg_map[e["source"]] = deg_map.get(e["source"], 0) + 1
            deg_map[e["target"]] = deg_map.get(e["target"], 0) + 1

        nodes = []
        for d in items:
            did = str(d["id"])
            nodes.append(
                {
                    "id": did,
                    "title": d.get("title", ""),
                    "label": d.get("title", ""),
                    "category": d.get("decision_category", "Other"),
                    "decision_category": d.get("decision_category", "Other"),
                    "status": d.get("status", "active"),
                    "record_kind": d.get("record_kind", "explicit"),
                    "importance": d.get("importance", 3),
                    "source_count": d.get("source_count", 0),
                    "superseded_by_id": d.get("superseded_by_id"),
                    "decided_at": d.get("decided_at"),
                    "updated_at": d.get("updated_at"),
                    "summary": d.get("summary", ""),
                    "degree": deg_map.get(did, 0),
                }
            )
        return {
            "project_id": project_id,
            "total": listed.get("total", len(nodes)),
            "nodes": nodes,
            "edges": edges,
        }

    def create_decision(self, project_id: str, payload: CreateDecisionRequest) -> DecisionDetailResponse:
        self._require_project(project_id)
        created = self.repo.create_decision(
            project_id,
            title=payload.title,
            statement=payload.statement,
            decision_category=payload.decision_category,
            status=payload.status,
            problem_context=payload.problem_context,
            rationale=payload.rationale,
            constraints_text=payload.constraints_text,
            alternatives=payload.alternatives,
            consequences=payload.consequences,
            importance=payload.importance,
            confidence=payload.confidence,
            source_paths=payload.source_paths,
            related_decision_ids=payload.related_decision_ids,
        )
        return _to_detail_response(created)

    def update_decision(
        self,
        project_id: str,
        decision_id: str,
        payload: UpdateDecisionRequest,
    ) -> DecisionDetailResponse:
        self._require_project(project_id)
        try:
            updated = self.repo.update_decision(
                project_id,
                decision_id,
                title=payload.title,
                statement=payload.statement,
                decision_category=payload.decision_category,
                problem_context=payload.problem_context,
                rationale=payload.rationale,
                constraints_text=payload.constraints_text,
                alternatives=payload.alternatives,
                consequences=payload.consequences,
                importance=payload.importance,
            )
        except PermissionError as exc:
            raise DecisionMutationForbiddenError(str(exc)) from exc
        if not updated:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return _to_detail_response(updated)

    def transition_status(
        self,
        project_id: str,
        decision_id: str,
        payload: TransitionDecisionRequest,
    ) -> DecisionDetailResponse:
        self._require_project(project_id)
        updated = self.repo.transition_status(project_id, decision_id, payload.to_status, payload.reason)
        if not updated:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return _to_detail_response(updated)

    def supersede_decision(
        self,
        project_id: str,
        decision_id: str,
        payload: SupersedeDecisionRequest,
    ) -> DecisionDetailResponse:
        self._require_project(project_id)
        updated = self.repo.supersede_decision(
            project_id, decision_id, payload.superseding_decision_id, payload.reason
        )
        if not updated:
            raise DecisionNotFoundError(f"Decision '{decision_id}' or superseding decision not found in project '{project_id}'")
        return _to_detail_response(updated)

    def link_conflict(
        self,
        project_id: str,
        decision_id: str,
        payload: LinkConflictRequest,
    ) -> DecisionDetailResponse:
        self._require_project(project_id)
        updated = self.repo.link_conflict(
            project_id, decision_id, payload.conflicting_decision_id, payload.reason
        )
        if not updated:
            raise DecisionNotFoundError(f"Decision '{decision_id}' or conflicting decision not found in project '{project_id}'")
        return _to_detail_response(updated)

    def resolve_conflict(
        self,
        project_id: str,
        decision_id: str,
        payload: ResolveConflictRequest,
    ) -> DecisionDetailResponse:
        self._require_project(project_id)
        updated = self.repo.resolve_conflict(
            project_id,
            decision_id,
            payload.resolution_status,
            payload.reason,
            payload.winning_decision_id,
        )
        if not updated:
            raise DecisionNotFoundError(f"Decision '{decision_id}' not found in project '{project_id}'")
        return _to_detail_response(updated)
