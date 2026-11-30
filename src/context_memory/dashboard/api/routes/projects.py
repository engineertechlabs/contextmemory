"""Project listing and sync API routes."""

from __future__ import annotations

import json

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.project import SyncRequest
from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.project_service import ProjectDashboardService, ProjectNotFoundError


def build_project_routes(service: ProjectDashboardService) -> list[Route]:
    async def list_projects(request: Request) -> JSONResponse:
        resp = service.list_projects()
        return JSONResponse(resp.model_dump())

    async def sync_project(request: Request) -> JSONResponse:
        project_id = request.path_params["project_id"]
        try:
            raw = await request.body()
            payload = json.loads(raw) if raw else {}
            req = SyncRequest(**payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            return JSONResponse(ErrorResponse(error="invalid_request", detail=str(exc)).model_dump(), status_code=400)

        try:
            resp = service.sync_project(
                project_id=project_id,
                force=req.force,
                verification_mode=req.verification_mode,
            )
            return JSONResponse(resp.model_dump())
        except ProjectNotFoundError as exc:
            return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
        except ValueError as exc:
            return JSONResponse(ErrorResponse(error="sync_failed", detail=str(exc)).model_dump(), status_code=400)

    return [
        Route("/api/dashboard/projects", list_projects, methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/sync", sync_project, methods=["POST"]),
    ]
