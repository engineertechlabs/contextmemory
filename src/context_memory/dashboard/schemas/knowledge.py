"""Pydantic schemas for Milestone 7.3 Knowledge Explorer & Explicit Memory Management API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class KnowledgeSourceItem(BaseModel):
    file_id: str | None = None
    relative_path: str | None = None
    source_hash: str = ""
    current_file_hash: str | None = None
    source_location: str = ""
    file_modified_at: str | None = None
    hash_matches: bool | None = None


class KnowledgeFeedbackItem(BaseModel):
    id: str
    feedback_type: str
    explanation: str = ""
    created_at: str


class KnowledgeListItem(BaseModel):
    id: str
    project_id: str
    category: str
    title: str
    content_preview: str
    record_kind: str  # "extracted" | "explicit"
    source_type: str
    freshness: str
    provenance_status: str
    status_badge: str  # current_evidence | stale_evidence | historical_decision | superseded_decision | conflicting_decision | unverified_decision
    confidence: float
    importance: int
    source_count: int
    primary_source_path: str | None = None
    created_at: str
    updated_at: str


class KnowledgeStatisticsResponse(BaseModel):
    project_id: str
    total_entries: int
    extracted_count: int
    explicit_count: int
    stale_count: int
    last_updated: str | None = None
    by_category: dict[str, int] = Field(default_factory=dict)


class KnowledgeListResponse(BaseModel):
    project_id: str
    items: list[KnowledgeListItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class KnowledgeDetailResponse(BaseModel):
    id: str
    project_id: str
    category: str
    title: str
    content: str
    record_kind: str
    source_type: str
    freshness: str
    provenance_status: str
    status_badge: str
    confidence: float
    importance: int
    created_at: str
    updated_at: str
    sources: list[KnowledgeSourceItem] = Field(default_factory=list)
    feedback: list[KnowledgeFeedbackItem] = Field(default_factory=list)


class RelatedMemoryItem(BaseModel):
    id: str
    title: str
    category: str
    record_kind: str
    status_badge: str
    relation_type: str = "shared_source"


class RelatedSourceFileItem(BaseModel):
    file_id: str | None = None
    relative_path: str | None = None
    language: str | None = None
    file_hash: str | None = None
    source_hash: str = ""
    source_location: str = ""
    modified_at: str | None = None


class KnowledgeRelationshipsResponse(BaseModel):
    project_id: str
    memory_id: str
    source_files: list[RelatedSourceFileItem] = Field(default_factory=list)
    related_memories: list[RelatedMemoryItem] = Field(default_factory=list)


class SourceFileKnowledgeResponse(BaseModel):
    project_id: str
    file_id: str
    relative_path: str
    language: str
    file_hash: str
    modified_at: str
    items: list[KnowledgeListItem] = Field(default_factory=list)


class CreateExplicitMemoryRequest(BaseModel):
    category: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=20000)
    importance: int = Field(default=3, ge=1, le=5)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    source_paths: list[str] = Field(default_factory=list)


class UpdateExplicitMemoryRequest(BaseModel):
    category: str | None = Field(default=None, min_length=1, max_length=40)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    content: str | None = Field(default=None, min_length=1, max_length=20000)
    importance: int | None = Field(default=None, ge=1, le=5)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    update_reason: str = Field(default="", max_length=500)


class DeleteMemoryResponse(BaseModel):
    project_id: str
    memory_id: str
    deleted: bool


class KnowledgeGraphNode(BaseModel):
    id: str
    label: str
    title: str
    category: str
    record_kind: str
    source_type: str
    freshness: str
    provenance_status: str
    status_badge: str
    confidence: float
    importance: int
    degree: int = 0
    source_count: int = 0
    source_files: list[str] = Field(default_factory=list)
    source_file_ids: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str


class KnowledgeGraphEdge(BaseModel):
    source: str
    target: str
    relation_type: str
    origin: str  # "explicit_relation" | "shared_source"
    evidence: str = ""


class KnowledgeGraphResponse(BaseModel):
    project_id: str
    nodes: list[KnowledgeGraphNode] = Field(default_factory=list)
    edges: list[KnowledgeGraphEdge] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0
    total_count: int = 0
    truncated: bool = False
    statistics: KnowledgeStatisticsResponse
