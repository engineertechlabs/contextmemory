"""Pydantic response schemas for Milestone 7.6 Agent & Session Explorer APIs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AgentSummaryItem(BaseModel):
    id: str
    name: str
    client_id: str
    version: str
    agent_type: str
    adapter_type: str
    project_id: str | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    registered_at: str | None = None
    last_activity: str | None = None
    status: str
    connectivity: str
    connectivity_note: str
    active_sessions: int = 0
    total_sessions: int = 0
    active_tasks: int = 0
    completed_tasks: int = 0
    total_tasks: int = 0


class AgentListResponse(BaseModel):
    project_id: str
    items: list[AgentSummaryItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False


class AgentStatisticsResponse(BaseModel):
    project_id: str
    total_agents: int = 0
    active_agents: int = 0
    total_sessions: int = 0
    active_sessions: int = 0
    completed_sessions: int = 0
    total_tasks: int = 0
    running_tasks: int = 0
    completed_tasks: int = 0
    total_checkpoints: int = 0
    total_handoffs: int = 0
    context_packages_count: int = 0
    measured_tokens_total: int | None = None
    estimated_tokens_total: int = 0


class AgentDetailResponse(BaseModel):
    agent: AgentSummaryItem
    recent_sessions: list[dict[str, Any]] = Field(default_factory=list)
    current_tasks: list[dict[str, Any]] = Field(default_factory=list)
    completed_tasks: list[dict[str, Any]] = Field(default_factory=list)
    cancelled_tasks: list[dict[str, Any]] = Field(default_factory=list)
    recent_checkpoints: list[dict[str, Any]] = Field(default_factory=list)
    handoff_history: list[dict[str, Any]] = Field(default_factory=list)
    performance: dict[str, Any] = Field(default_factory=dict)


class SessionListResponse(BaseModel):
    project_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False


class TaskListResponse(BaseModel):
    project_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False


class HandoffListResponse(BaseModel):
    project_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False
