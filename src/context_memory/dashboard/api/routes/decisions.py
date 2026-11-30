"""Decisions Explorer & Decision History API routes."""

from __future__ import annotations

import json

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.decisions import (
    CreateDecisionRequest,
    LinkConflictRequest,
    ResolveConflictRequest,
    SupersedeDecisionRequest,
    TransitionDecisionRequest,
    UpdateDecisionRequest,
)
from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.decisions_service import (
    DecisionMutationForbiddenError,
    DecisionNotFoundError,
    DecisionsDashboardService,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.repositories.decisions import InvalidDecisionTransitionError


def build_decision_routes(service: DecisionsDashboardService) -> list[Route]:
    def _wrap(handler):
        async def _endpoint(request: Request) -> JSONResponse:
            project_id = request.path_params["project_id"]
            try:
                res = await handler(request, project_id)
                payload = res.model_dump() if hasattr(res, "model_dump") else res
                return JSONResponse(payload)
            except (ProjectNotFoundError, DecisionNotFoundError) as exc:
                return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
            except DecisionMutationForbiddenError as exc:
                return JSONResponse(ErrorResponse(error="forbidden", detail=str(exc)).model_dump(), status_code=403)
            except InvalidDecisionTransitionError as exc:
                return JSONResponse(ErrorResponse(error="conflict", detail=str(exc)).model_dump(), status_code=409)
            except (ValueError, ValidationError, json.JSONDecodeError) as exc:
                return JSONResponse(ErrorResponse(error="bad_request", detail=str(exc)).model_dump(), status_code=400)

        return _endpoint

    async def _list(req: Request, pid: str):
        qp = req.query_params
        return service.list_decisions(
            pid,
            category=qp.get("category") or None,
            status=qp.get("status") or None,
            query=qp.get("q", qp.get("query", "")) or None,
            date_from=qp.get("date_from") or None,
            date_to=qp.get("date_to") or None,
            sort=qp.get("sort", "updated_desc"),
            limit=int(qp.get("limit", 25)),
            offset=int(qp.get("offset", 0)),
        )

    async def _stats(req: Request, pid: str):
        return service.get_statistics(pid)

    async def _graph(req: Request, pid: str):
        q = req.query_params
        return service.get_graph(
            pid,
            status=q.get("status") or None,
            category=q.get("category") or None,
            query=q.get("query") or None,
            limit=max(1, min(int(q.get("limit", 300)), 500)),
        )

    async def _search(req: Request, pid: str):
        qp = req.query_params
        return service.list_decisions(
            pid,
            category=qp.get("category") or None,
            status=qp.get("status") or None,
            query=qp.get("q", qp.get("query", "")),
            sort=qp.get("sort", "relevance"),
            limit=int(qp.get("limit", 25)),
            offset=int(qp.get("offset", 0)),
        )

    async def _create(req: Request, pid: str):
        body = await req.json()
        return service.create_decision(pid, CreateDecisionRequest(**body))

    async def _update(req: Request, pid: str):
        body = await req.json()
        return service.update_decision(pid, req.path_params["decision_id"], UpdateDecisionRequest(**body))

    async def _detail(req: Request, pid: str):
        return service.get_detail(pid, req.path_params["decision_id"])

    async def _history(req: Request, pid: str):
        return service.get_history(pid, req.path_params["decision_id"])

    async def _relationships(req: Request, pid: str):
        return service.get_relationships(pid, req.path_params["decision_id"])

    async def _transition(req: Request, pid: str):
        body = await req.json()
        return service.transition_status(pid, req.path_params["decision_id"], TransitionDecisionRequest(**body))

    async def _supersede(req: Request, pid: str):
        body = await req.json()
        return service.supersede_decision(pid, req.path_params["decision_id"], SupersedeDecisionRequest(**body))

    async def _conflict(req: Request, pid: str):
        body = await req.json()
        return service.link_conflict(pid, req.path_params["decision_id"], LinkConflictRequest(**body))

    async def _resolve_conflict(req: Request, pid: str):
        body = await req.json()
        return service.resolve_conflict(pid, req.path_params["decision_id"], ResolveConflictRequest(**body))

    return [
        Route("/api/dashboard/projects/{project_id}/decisions", _wrap(_list), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions", _wrap(_create), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/decisions/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/graph", _wrap(_graph), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/search", _wrap(_search), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}", _wrap(_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}", _wrap(_update), methods=["PATCH"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/history", _wrap(_history), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/relationships", _wrap(_relationships), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/transition", _wrap(_transition), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/supersede", _wrap(_supersede), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/conflict", _wrap(_conflict), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/decisions/{decision_id}/resolve-conflict", _wrap(_resolve_conflict), methods=["POST"]),
    ]
