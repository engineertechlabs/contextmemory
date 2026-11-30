"""Overview, statistics, distribution, activity, and health schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ProjectStatistics(BaseModel):
    indexed_files: int
    total_memories: int
    explicit_memories: int
    extracted_knowledge: int
    architecture_entries: int
    implementation_entries: int
    constraints: int
    decisions: int
    dependencies: int
    errors: int
    active_agents: int
    active_tasks: int
    open_consistency_warnings: int
    stale_memories: int


class LanguageStat(BaseModel):
    language: str
    count: int
    percentage: float


class LanguageDistributionResponse(BaseModel):
    project_id: str
    total_files: int
    languages: list[LanguageStat]


class KnowledgeCategoryStat(BaseModel):
    category: str
    count: int


class KnowledgeDistributionResponse(BaseModel):
    project_id: str
    total_memories: int
    explicit_memories: int
    extracted_knowledge: int
    categories: list[KnowledgeCategoryStat]


class IndexingStatusSummary(BaseModel):
    indexed_files: int
    pending_dirty_files: int
    failed_indexing_jobs: int
    last_sync: str
    watcher_running: bool
    worker_running: bool
    indexing_status: str


class ActivityEvent(BaseModel):
    id: str
    event_type: str
    title: str
    relative_path: str = ""
    agent_id: str | None = None
    details: dict[str, Any] = {}
    created_at: str


class ActivityResponse(BaseModel):
    project_id: str
    events: list[ActivityEvent]
    limit: int
    offset: int
    has_more: bool


class ConsistencyWarningItem(BaseModel):
    id: str
    warning_type: str
    severity: str
    description: str
    affected_sources: list[str]
    evidence: str
    confidence: float
    suggested_investigation: str


class HealthResponse(BaseModel):
    project_id: str
    health_status: str
    metrics: dict[str, int]
    warnings: list[ConsistencyWarningItem]


class ProjectOverviewResponse(BaseModel):
    project_id: str
    name: str
    root_path: str
    project_type: str
    detected_languages: list[str]
    created_at: str
    last_sync: str
    sync_status: str
    available: bool
    statistics: ProjectStatistics
    indexing: IndexingStatusSummary
    languages: list[LanguageStat]
    knowledge_distribution: KnowledgeDistributionResponse
    health: HealthResponse
