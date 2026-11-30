"""Timeline Explorer & Project Activity History API routes."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.dashboard.services.timeline_service import (
    TimelineDashboardService,
    TimelineEventNotFoundError,
)


def build_timeline_routes(service: TimelineDashboardService) -> list[Route]:
    def _wrap(handler):
        async def _endpoint(request: Request) -> JSONResponse:
            project_id = request.path_params["project_id"]
            try:
                res = handler(request, project_id)
                payload = res.model_dump() if hasattr(res, "model_dump") else res
                return JSONResponse(payload)
            except (ProjectNotFoundError, TimelineEventNotFoundError) as exc:
                return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
            except ValueError as exc:
                return JSONResponse(ErrorResponse(error="bad_request", detail=str(exc)).model_dump(), status_code=400)

        return _endpoint

    def _list(req: Request, pid: str):
        qp = req.query_params
        return service.list_events(
            pid,
            category=qp.get("category") or None,
            severity=qp.get("severity") or None,
            source_subsystem=qp.get("source_subsystem") or None,
            origin=qp.get("origin") or None,
            file_path=qp.get("file_path") or None,
            agent_id=qp.get("agent_id") or None,
            task_id=qp.get("task_id") or None,
            decision_id=qp.get("decision_id") or None,
            date_from=qp.get("date_from") or None,
            date_to=qp.get("date_to") or None,
            query=qp.get("q", qp.get("query", "")) or None,
            sort=qp.get("sort", "newest"),
            limit=int(qp.get("limit", 30)),
            offset=int(qp.get("offset", 0)),
        )

    def _stats(req: Request, pid: str):
        return service.get_statistics(pid)

    def _filters(req: Request, pid: str):
        return service.get_filters(pid)

    def _search(req: Request, pid: str):
        qp = req.query_params
        return service.list_events(
            pid,
            category=qp.get("category") or None,
            severity=qp.get("severity") or None,
            query=qp.get("q", qp.get("query", "")),
            sort=qp.get("sort", "relevance"),
            limit=int(qp.get("limit", 30)),
            offset=int(qp.get("offset", 0)),
        )

    def _entity_history(req: Request, pid: str):
        qp = req.query_params
        return service.get_entity_history(
            pid,
            req.path_params["entity_type"],
            req.path_params["entity_id"],
            limit=int(qp.get("limit", 40)),
            offset=int(qp.get("offset", 0)),
        )

    def _detail(req: Request, pid: str):
        return service.get_event_detail(pid, req.path_params["event_id"])

    def _related(req: Request, pid: str):
        return service.get_related_events(pid, req.path_params["event_id"])

    return [
        Route("/api/dashboard/projects/{project_id}/timeline", _wrap(_list), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/filters", _wrap(_filters), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/search", _wrap(_search), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/entities/{entity_type}/{entity_id:path}", _wrap(_entity_history), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/{event_id}", _wrap(_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/timeline/{event_id}/related", _wrap(_related), methods=["GET"]),
    ]
