"""Project overview, statistics, distributions, activity, and health API routes."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.overview_service import OverviewDashboardService
from context_memory.dashboard.services.project_service import ProjectNotFoundError


def build_overview_routes(service: OverviewDashboardService) -> list[Route]:
    def _wrap(handler):
        async def _endpoint(request: Request) -> JSONResponse:
            project_id = request.path_params["project_id"]
            try:
                return JSONResponse(handler(request, project_id).model_dump())
            except ProjectNotFoundError as exc:
                return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
            except ValueError as exc:
                return JSONResponse(ErrorResponse(error="bad_request", detail=str(exc)).model_dump(), status_code=400)

        return _endpoint

    def _overview(req: Request, pid: str):
        return service.get_overview(pid)

    def _stats(req: Request, pid: str):
        return service.get_statistics(pid)

    def _langs(req: Request, pid: str):
        return service.get_languages(pid)

    def _know(req: Request, pid: str):
        return service.get_knowledge_distribution(pid)

    def _activity(req: Request, pid: str):
        limit = int(req.query_params.get("limit", 20))
        offset = int(req.query_params.get("offset", 0))
        return service.get_activity(pid, limit=limit, offset=offset)

    def _health(req: Request, pid: str):
        return service.get_health(pid)

    return [
        Route("/api/dashboard/projects/{project_id}/overview", _wrap(_overview), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/languages", _wrap(_langs), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge-distribution", _wrap(_know), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/activity", _wrap(_activity), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/health", _wrap(_health), methods=["GET"]),
    ]
