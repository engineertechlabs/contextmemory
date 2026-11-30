"""Dashboard API routes for Milestone 7.6 Agent & Session Explorer."""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.agents import (
    AgentDetailResponse,
    AgentListResponse,
    AgentStatisticsResponse,
    HandoffListResponse,
    SessionListResponse,
    TaskListResponse,
)
from context_memory.dashboard.services.agent_service import (
    AgentDashboardService,
    AgentEntityNotFoundError,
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


def build_agent_routes(service: AgentDashboardService) -> list[Route]:
    def _wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            try:
                return await handler(request)
            except (ProjectNotFoundError, AgentEntityNotFoundError) as exc:
                return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)
            except ValueError as exc:
                return JSONResponse({"error": "invalid_request", "detail": str(exc)}, status_code=400)

        return endpoint

    async def _list_agents(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_agents(
            pid,
            search=qp.get("search"),
            status=qp.get("status"),
            adapter_type=qp.get("adapter_type"),
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(AgentListResponse(**payload).model_dump())

    async def _stats(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        payload = service.get_statistics(pid)
        return JSONResponse(AgentStatisticsResponse(**payload).model_dump())

    async def _project_activity(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.get_agent_activity(
            pid,
            agent_id=qp.get("agent_id") or None,
            session_id=qp.get("session_id") or None,
            task_id=qp.get("task_id") or None,
            activity_type=qp.get("activity_type") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(payload)

    async def _list_sessions(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_sessions(
            pid,
            agent_id=qp.get("agent_id") or None,
            status=qp.get("status") or None,
            search=qp.get("search") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(SessionListResponse(**payload).model_dump())

    async def _session_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        sid = request.path_params["session_id"]
        return JSONResponse(service.get_session_detail(pid, sid))

    async def _session_checkpoints(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        sid = request.path_params["session_id"]
        payload = service.list_session_checkpoints(
            pid,
            sid,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(payload)

    async def _restore_session(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        sid = request.path_params["session_id"]
        return JSONResponse(service.restore_session(pid, sid))

    async def _list_tasks(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_tasks(
            pid,
            status=qp.get("status") or None,
            agent_id=qp.get("agent_id") or None,
            session_id=qp.get("session_id") or None,
            search=qp.get("search") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(TaskListResponse(**payload).model_dump())

    async def _task_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        tid = request.path_params["task_id"]
        return JSONResponse(service.get_task_detail(pid, tid))

    async def _task_checkpoints(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        tid = request.path_params["task_id"]
        payload = service.list_task_checkpoints(
            pid,
            tid,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(payload)

    async def _resume_task(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        tid = request.path_params["task_id"]
        return JSONResponse(service.resume_task(pid, tid))

    async def _cancel_task(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        tid = request.path_params["task_id"]
        reason = ""
        raw = await request.body()
        if raw:
            try:
                body: Any = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict):
                    reason = str(body.get("reason") or "")
            except ValueError as exc:
                raise ValueError("Invalid JSON request body") from exc
        return JSONResponse(service.cancel_task(pid, tid, reason=reason))

    async def _list_handoffs(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        qp = request.query_params
        payload = service.list_handoffs(
            pid,
            status=qp.get("status") or None,
            agent_id=qp.get("agent_id") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(HandoffListResponse(**payload).model_dump())

    async def _handoff_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        hid = request.path_params["handoff_id"]
        return JSONResponse(service.get_handoff_detail(pid, hid))

    async def _agent_detail(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        aid = request.path_params["agent_id"]
        payload = service.get_agent_detail(pid, aid)
        return JSONResponse(AgentDetailResponse(**payload).model_dump())

    async def _agent_activity(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        aid = request.path_params["agent_id"]
        qp = request.query_params
        payload = service.get_agent_activity(
            pid,
            aid,
            activity_type=qp.get("activity_type") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(payload)

    async def _agent_sessions(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        aid = request.path_params["agent_id"]
        service.get_agent_detail(pid, aid)
        qp = request.query_params
        payload = service.list_sessions(
            pid,
            agent_id=aid,
            status=qp.get("status") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
            offset=_int_param(request, "offset", 0, 0, 100000),
        )
        return JSONResponse(SessionListResponse(**payload).model_dump())

    return [
        Route("/api/dashboard/projects/{project_id}/agents", _wrap(_list_agents), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/activity", _wrap(_project_activity), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/sessions", _wrap(_list_sessions), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/sessions/{session_id}", _wrap(_session_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/sessions/{session_id}/checkpoints", _wrap(_session_checkpoints), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/sessions/{session_id}/restore", _wrap(_restore_session), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/agents/tasks", _wrap(_list_tasks), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/tasks/{task_id}", _wrap(_task_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/tasks/{task_id}/checkpoints", _wrap(_task_checkpoints), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/tasks/{task_id}/resume", _wrap(_resume_task), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/agents/tasks/{task_id}/cancel", _wrap(_cancel_task), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/agents/handoffs", _wrap(_list_handoffs), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/handoffs/{handoff_id}", _wrap(_handoff_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/{agent_id}", _wrap(_agent_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/{agent_id}/activity", _wrap(_agent_activity), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/agents/{agent_id}/sessions", _wrap(_agent_sessions), methods=["GET"]),
    ]
