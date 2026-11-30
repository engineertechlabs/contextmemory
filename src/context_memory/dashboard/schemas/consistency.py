"""Pydantic schemas for Milestone 7.7 Consistency & Project Health Explorer."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ConsistencyWarningDetail(BaseModel):
    id: str
    project_id: str
    warning_key: str = ""
    warning_type: str
    severity: str
    description: str
    affected_sources: list[str] = Field(default_factory=list)
    evidence: str = ""
    confidence: float = 0.8
    suggested_investigation: str = ""
    status: str = "open"
    created_at: str
    updated_at: str = ""
    last_seen_at: str = ""
    acknowledged_at: str | None = None
    resolved_at: str | None = None
    dismissed_at: str | None = None
    reopened_at: str | None = None
    resolution_note: str = ""
    dismissal_reason: str = ""
    status_history: list[dict[str, Any]] = Field(default_factory=list)


class ConsistencyWarningListResponse(BaseModel):
    project_id: str
    items: list[ConsistencyWarningDetail] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False


class ConsistencyStatisticsResponse(BaseModel):
    project_id: str
    total_warnings: int = 0
    active_warnings: int = 0
    critical_warnings: int = 0
    high_warnings: int = 0
    medium_warnings: int = 0
    low_warnings: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    stale_knowledge: int = 0
    conflicting_decisions: int = 0
    broken_dependencies: int = 0
    documentation_code_drift: int = 0
    outdated_checkpoints: int = 0
    unverified_evidence: int = 0
    external_unresolved_imports: int = 0
    dependency_coverage_percent: float = 0.0


class ProjectHealthAssessmentResponse(BaseModel):
    project_id: str
    health_status: str
    explanation: str
    detected_issues: list[str] = Field(default_factory=list)
    inferred_risks: list[str] = Field(default_factory=list)
    statistics: ConsistencyStatisticsResponse
    assessed_at: str | None = None
    previous_assessment: dict[str, Any] | None = None
