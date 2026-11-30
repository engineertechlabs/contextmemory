"""Project schemas for Dashboard API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProjectSummaryItem(BaseModel):
    id: str
    name: str
    root_path: str
    project_type: str
    created_at: str
    updated_at: str
    indexed_files: int = 0
    sync_status: str = "synced"
    available: bool = True


class ProjectListResponse(BaseModel):
    projects: list[ProjectSummaryItem]
    total: int


class SyncRequest(BaseModel):
    force: bool = False
    verification_mode: str = Field(default="incremental", pattern="^(full|incremental|metadata_only)$")


class SyncResponse(BaseModel):
    project_id: str
    verification_mode: str
    changed_files: list[str]
    unchanged_files: list[str]
    removed_files: list[str]
    updated_summaries: int
    stale_memories_marked: int
    synchronization_status: str
