"""Dashboard API routes for Milestone 7.8 Search Analytics & Context Retrieval Observatory."""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.analytics import (
    AnalyticsOverviewResponse,
    ContextPackageListResponse,
    RetrievalListResponse,
)
from context_memory.dashboard.services.analytics_service import (
    AnalyticsDashboardService,
    RetrievalNotFoundError,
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


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError as exc:
        raise ValueError("Invalid JSON request body") from exc


def build_analytics_routes(service: AnalyticsDashboardService) -> list[Route]:
    def _wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            try:
                return await handler(request)
            except (ProjectNotFoundError, RetrievalNotFoundError) as exc:
                return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)
            except ValueError as exc:
                return JSONResponse({"error": "invalid_request", "detail": str(exc)}, status_code=400)

        return endpoint

    async def _overview(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        return JSONResponse(AnalyticsOverviewResponse(**service.get_overview(pid)).model_dump())

    async def _retrievals(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_retrievals(
            pid,
            outcome=qp.get("outcome") or None,
            cache_status=qp.get("cache_status") or None,
            agent_id=qp.get("agent_id") or None,
            session_id=qp.get("session_id") or None,
            task_id=qp.get("task_id") or None,
            search=qp.get("search") or None,
            date_from=qp.get("date_from") or None,
            date_to=qp.get("date_to") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(RetrievalListResponse(**payload).model_dump())

    async def _retrieval_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        rid = request.path_params["retrieval_id"]
        return JSONResponse(service.get_retrieval_detail(pid, rid))

    async def _retrieval_ranking(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        rid = request.path_params["retrieval_id"]
        return JSONResponse(service.get_retrieval_ranking(pid, rid))

    async def _retrieval_feedback(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        rid = request.path_params["retrieval_id"]
        body = await _json_body(request)
        rating = str(body.get("rating") or "")
        note = str(body.get("note") or "")
        return JSONResponse(service.submit_feedback(pid, rid, rating, note))

    async def _quality(request: Request) -> JSONResponse:
        return JSONResponse(service.get_quality(request.path_params["project_id"]))

    async def _performance(request: Request) -> JSONResponse:
        return JSONResponse(service.get_performance(request.path_params["project_id"]))

    async def _tokens(request: Request) -> JSONResponse:
        return JSONResponse(service.get_tokens(request.path_params["project_id"]))

    async def _packages(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_context_packages(
            pid,
            search=qp.get("search") or None,
            freshness=qp.get("freshness") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(ContextPackageListResponse(**payload).model_dump())

    async def _package_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        pkg_id = request.path_params["package_id"]
        return JSONResponse(service.get_context_package_detail(pid, pkg_id))

    async def _cache(request: Request) -> JSONResponse:
        return JSONResponse(service.get_cache(request.path_params["project_id"]))

    async def _diagnostics_get(request: Request) -> JSONResponse:
        return JSONResponse(service.get_diagnostics_info(request.path_params["project_id"]))

    async def _diagnostics_run(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        body = await _json_body(request)
        query = str(body.get("query") or "")
        budget = body.get("context_budget")
        record = bool(body.get("record", False))
        return JSONResponse(service.run_diagnostic(pid, query, context_budget=int(budget) if budget else None, record=record))

    async def _benchmarks_run(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        body = await _json_body(request)
        query = str(body.get("query") or "architecture overview")
        return JSONResponse(service.run_benchmark(pid, query=query))

    async def _exploration_get(request: Request) -> JSONResponse:
        return JSONResponse(service.get_exploration_analytics(request.path_params["project_id"]))

    async def _exploration_post(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        body = await _json_body(request)
        return JSONResponse(
            service.record_exploration_event(
                pid,
                event_kind=str(body.get("event_kind") or ""),
                source_kind=str(body.get("source_kind") or "agent_reported"),
                session_id=body.get("session_id"),
                agent_id=body.get("agent_id"),
                task_id=body.get("task_id"),
                target_path=body.get("target_path"),
                sufficiency_status=body.get("sufficiency_status"),
                details=body.get("details") if isinstance(body.get("details"), dict) else None,
            )
        )

    return [
        Route("/api/dashboard/projects/{project_id}/analytics/overview", _wrap(_overview), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/retrievals", _wrap(_retrievals), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/retrievals/{retrieval_id}", _wrap(_retrieval_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/retrievals/{retrieval_id}/ranking", _wrap(_retrieval_ranking), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/retrievals/{retrieval_id}/feedback", _wrap(_retrieval_feedback), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/analytics/quality", _wrap(_quality), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/performance", _wrap(_performance), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/tokens", _wrap(_tokens), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/context-packages", _wrap(_packages), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/context-packages/{package_id}", _wrap(_package_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/cache", _wrap(_cache), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/diagnostics", _wrap(_diagnostics_get), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/diagnostics/run", _wrap(_diagnostics_run), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/analytics/benchmarks/run", _wrap(_benchmarks_run), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/analytics/exploration", _wrap(_exploration_get), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/analytics/exploration", _wrap(_exploration_post), methods=["POST"]),
    ]
