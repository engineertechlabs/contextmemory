"""Pydantic schemas for Milestone 7.8 Search Analytics & Context Retrieval Observatory."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AnalyticsOverviewResponse(BaseModel):
    project_id: str
    retrieval_activity: dict[str, Any] = Field(default_factory=dict)
    context_preparation: dict[str, Any] = Field(default_factory=dict)
    token_analytics: dict[str, Any] = Field(default_factory=dict)


class RetrievalListResponse(BaseModel):
    project_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False


class ContextPackageListResponse(BaseModel):
    project_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False
