"""Pydantic schemas for Milestone 7.5 Timeline Explorer & Project Activity History API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TimelineEventItem(BaseModel):
    event_id: str
    project_id: str
    event_type: str
    category: str
    title: str
    description: str
    timestamp: str
    source_subsystem: str
    provenance_origin: str  # filesystem_observed | agent_reported | system_generated | user_initiated
    entity_type: str
    entity_id: str = ""
    relative_path: str = ""
    agent_id: str | None = None
    severity: str = "info"
    metadata: dict[str, Any] = Field(default_factory=dict)


class TimelineStatisticsResponse(BaseModel):
    project_id: str
    total_events: int
    events_today: int
    file_changes: int
    knowledge_changes: int
    decision_events: int
    agent_activities: int
    active_tasks: int
    warnings_count: int
    earliest_timestamp: str | None = None
    latest_timestamp: str | None = None


class TimelineListResponse(BaseModel):
    project_id: str
    items: list[TimelineEventItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class TimelineFiltersResponse(BaseModel):
    project_id: str
    categories: list[str]
    severities: list[str]
    subsystems: list[str]
    origins: list[str]
    agents: list[dict[str, str]]


class TimelineRelatedResponse(BaseModel):
    project_id: str
    event_id: str
    entity_type: str
    entity_id: str
    related_events: list[TimelineEventItem] = Field(default_factory=list)


class EntityHistoryResponse(BaseModel):
    project_id: str
    entity_type: str
    entity_id: str
    items: list[TimelineEventItem]
    total: int
    limit: int
    offset: int
    has_more: bool
