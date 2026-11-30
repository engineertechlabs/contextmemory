"""Pydantic schemas for Milestone 7.4 Decisions Explorer & Decision History API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DecisionAlternativeItem(BaseModel):
    title: str
    pros: str = ""
    cons: str = ""
    rejection_reason: str = ""


class DecisionConsequences(BaseModel):
    positive: str = ""
    trade_offs: str = ""
    risks: str = ""
    implications: str = ""


class DecisionEvidenceSourceItem(BaseModel):
    file_id: str | None = None
    relative_path: str | None = None
    language: str | None = None
    source_hash: str = ""
    current_file_hash: str | None = None
    source_location: str = ""
    file_modified_at: str | None = None
    hash_matches: bool | None = None


class DecisionSupportingRecordItem(BaseModel):
    id: str
    title: str
    category: str
    source_type: str
    freshness: str


class DecisionListItem(BaseModel):
    id: str
    project_id: str
    title: str
    summary: str
    decision_category: str
    status: str
    record_kind: str  # "explicit" | "extracted"
    freshness: str
    importance: int
    source_count: int
    superseded_by_id: str | None = None
    decided_at: str
    updated_at: str


class DecisionStatisticsResponse(BaseModel):
    project_id: str
    total_decisions: int
    active_count: int
    proposed_count: int
    historical_count: int
    superseded_count: int
    conflicting_count: int
    unverified_count: int
    rejected_count: int
    by_category: dict[str, int] = Field(default_factory=dict)


class DecisionListResponse(BaseModel):
    project_id: str
    items: list[DecisionListItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class DecisionDetailResponse(BaseModel):
    id: str
    project_id: str
    title: str
    decision_category: str
    status: str
    record_kind: str
    freshness: str
    importance: int
    confidence: float
    decision_statement: str
    problem_context: str = ""
    rationale: str = ""
    constraints_text: str = ""
    alternatives: list[DecisionAlternativeItem] = Field(default_factory=list)
    consequences: DecisionConsequences = Field(default_factory=DecisionConsequences)
    superseded_by_id: str | None = None
    decided_at: str
    created_at: str
    updated_at: str
    sources: list[DecisionEvidenceSourceItem] = Field(default_factory=list)
    supporting_records: list[DecisionSupportingRecordItem] = Field(default_factory=list)


class DecisionHistoryEvent(BaseModel):
    id: str
    from_status: str
    to_status: str
    reason: str = ""
    related_decision_id: str | None = None
    created_at: str


class DecisionChainNode(BaseModel):
    id: str
    title: str
    status: str
    decided_at: str
    is_current: bool = False


class DecisionHistoryResponse(BaseModel):
    project_id: str
    decision_id: str
    events: list[DecisionHistoryEvent] = Field(default_factory=list)
    supersession_chain: list[DecisionChainNode] = Field(default_factory=list)


class RelatedDecisionItem(BaseModel):
    id: str
    title: str
    category: str
    status: str
    relation_type: str


class AffectedComponentItem(BaseModel):
    file_id: str
    relative_path: str
    language: str


class DecisionRelationshipsResponse(BaseModel):
    project_id: str
    decision_id: str
    supersedes: list[RelatedDecisionItem] = Field(default_factory=list)
    superseded_by: list[RelatedDecisionItem] = Field(default_factory=list)
    conflicts: list[RelatedDecisionItem] = Field(default_factory=list)
    related: list[RelatedDecisionItem] = Field(default_factory=list)
    affected_components: list[AffectedComponentItem] = Field(default_factory=list)


class CreateDecisionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    statement: str = Field(min_length=1, max_length=12000)
    decision_category: str = Field(default="Architecture", max_length=60)
    status: str = Field(default="active", max_length=30)
    problem_context: str = Field(default="", max_length=8000)
    rationale: str = Field(default="", max_length=8000)
    constraints_text: str = Field(default="", max_length=4000)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    consequences: dict[str, Any] = Field(default_factory=dict)
    importance: int = Field(default=4, ge=1, le=5)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    source_paths: list[str] = Field(default_factory=list)
    related_decision_ids: list[str] = Field(default_factory=list)


class UpdateDecisionRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    statement: str | None = Field(default=None, min_length=1, max_length=12000)
    decision_category: str | None = Field(default=None, max_length=60)
    problem_context: str | None = Field(default=None, max_length=8000)
    rationale: str | None = Field(default=None, max_length=8000)
    constraints_text: str | None = Field(default=None, max_length=4000)
    alternatives: list[dict[str, Any]] | None = None
    consequences: dict[str, Any] | None = None
    importance: int | None = Field(default=None, ge=1, le=5)


class TransitionDecisionRequest(BaseModel):
    to_status: str = Field(min_length=1, max_length=30)
    reason: str = Field(default="", max_length=500)


class SupersedeDecisionRequest(BaseModel):
    superseding_decision_id: str = Field(min_length=1)
    reason: str = Field(default="", max_length=500)


class LinkConflictRequest(BaseModel):
    conflicting_decision_id: str = Field(min_length=1)
    reason: str = Field(default="", max_length=500)


class ResolveConflictRequest(BaseModel):
    resolution_status: str = Field(min_length=1, max_length=30)
    winning_decision_id: str | None = None
    reason: str = Field(default="", max_length=500)
