"""Dashboard API routes for Milestone 7.7 Consistency & Project Health Explorer."""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.consistency import (
    ConsistencyStatisticsResponse,
    ConsistencyWarningDetail,
    ConsistencyWarningListResponse,
    ProjectHealthAssessmentResponse,
)
from context_memory.dashboard.services.consistency_service import (
    ConsistencyDashboardService,
    ConsistencyWarningNotFoundError,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


def _int_param(request: Request, name: str, default: int, min_val: int, max_val: int) -> int:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for '{name}': {raw}") from exc
    return max(min_val, min(val, max_val))


async def _read_note(request: Request) -> str:
    raw = await request.body()
    if not raw:
        return ""
    try:
        body: Any = json.loads(raw.decode("utf-8"))
        if isinstance(body, dict):
            return str(body.get("note") or body.get("reason") or "")
    except ValueError as exc:
        raise ValueError("Invalid JSON request body") from exc
    return ""


def build_consistency_routes(service: ConsistencyDashboardService) -> list[Route]:
    def _wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            try:
                return await handler(request)
            except (ProjectNotFoundError, ConsistencyWarningNotFoundError) as exc:
                return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)
            except ValueError as exc:
                return JSONResponse({"error": "invalid_request", "detail": str(exc)}, status_code=400)

        return endpoint

    async def _list(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_warnings(
            pid,
            severity=qp.get("severity") or None,
            warning_type=qp.get("warning_type") or None,
            status=qp.get("status") or None,
            search=qp.get("search") or None,
            sort_by=qp.get("sort") or "severity",
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(ConsistencyWarningListResponse(**payload).model_dump())

    async def _stats(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(ConsistencyStatisticsResponse(**service.get_statistics(pid)).model_dump())

    async def _health(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(ProjectHealthAssessmentResponse(**service.get_health(pid)).model_dump())

    async def _health_history(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        payload = service.get_health_history(
            pid,
            limit=_int_param(request, "limit", 30, 1, 100),
            offset=_int_param(request, "offset", 0, 0, 10000),
        )
        return JSONResponse(payload)

    async def _assess(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(ProjectHealthAssessmentResponse(**service.assess_health(pid)).model_dump())

    async def _changes(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(service.get_recent_changes(pid, limit=_int_param(request, "limit", 30, 1, 100)))

    async def _knowledge_consistency(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(
            service.list_knowledge_consistency(
                pid,
                limit=_int_param(request, "limit", 50, 1, 200),
                offset=_int_param(request, "offset", 0, 0, 100000),
            )
        )

    async def _detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        wid = request.path_params["warning_id"]
        return JSONResponse(ConsistencyWarningDetail(**service.get_warning_detail(pid, wid)).model_dump())

    async def _related(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        wid = request.path_params["warning_id"]
        return JSONResponse(service.get_warning_related(pid, wid))

    async def _acknowledge(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        wid = request.path_params["warning_id"]
        note = await _read_note(request)
        return JSONResponse(ConsistencyWarningDetail(**service.transition_warning(pid, wid, "acknowledged", note)).model_dump())

    async def _resolve(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        wid = request.path_params["warning_id"]
        note = await _read_note(request)
        return JSONResponse(ConsistencyWarningDetail(**service.transition_warning(pid, wid, "resolved", note)).model_dump())

    async def _dismiss(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        wid = request.path_params["warning_id"]
        note = await _read_note(request)
        return JSONResponse(ConsistencyWarningDetail(**service.transition_warning(pid, wid, "dismissed", note)).model_dump())

    return [
        Route("/api/dashboard/projects/{project_id}/consistency", _wrap(_list), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/health", _wrap(_health), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/health/history", _wrap(_health_history), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/assess", _wrap(_assess), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/consistency/changes", _wrap(_changes), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/knowledge", _wrap(_knowledge_consistency), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/warnings/{warning_id}", _wrap(_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/warnings/{warning_id}/related", _wrap(_related), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/consistency/warnings/{warning_id}/acknowledge", _wrap(_acknowledge), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/consistency/warnings/{warning_id}/resolve", _wrap(_resolve), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/consistency/warnings/{warning_id}/dismiss", _wrap(_dismiss), methods=["POST"]),
    ]
