"""System status and error schemas."""

from __future__ import annotations

from pydantic import BaseModel


class SystemStatusResponse(BaseModel):
    status: str
    database_exists: bool
    registered_projects: int
    watcher_running: bool
    worker_running: bool
    pending_dirty_total: int


class ErrorResponse(BaseModel):
    error: str
    detail: str = ""
