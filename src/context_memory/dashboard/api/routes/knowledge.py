"""Knowledge Explorer & Explicit Memory Management API routes."""

from __future__ import annotations

import json

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.knowledge import (
    CreateExplicitMemoryRequest,
    UpdateExplicitMemoryRequest,
)
from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.knowledge_service import (
    ExplicitMemoryMutationError,
    KnowledgeDashboardService,
    MemoryNotFoundError,
    SourceFileNotFoundError,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


def build_knowledge_routes(service: KnowledgeDashboardService) -> list[Route]:
    def _wrap(handler):
        async def _endpoint(request: Request) -> JSONResponse:
            project_id = request.path_params["project_id"]
            try:
                res = await handler(request, project_id)
                payload = res.model_dump() if hasattr(res, "model_dump") else res
                return JSONResponse(payload)
            except (ProjectNotFoundError, MemoryNotFoundError, SourceFileNotFoundError) as exc:
                return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
            except ExplicitMemoryMutationError as exc:
                return JSONResponse(ErrorResponse(error="forbidden", detail=str(exc)).model_dump(), status_code=403)
            except (ValueError, ValidationError, json.JSONDecodeError) as exc:
                return JSONResponse(ErrorResponse(error="bad_request", detail=str(exc)).model_dump(), status_code=400)

        return _endpoint

    async def _list(req: Request, pid: str):
        qp = req.query_params
        return service.list_knowledge(
            pid,
            origin=qp.get("origin", "all"),
            category=qp.get("category") or None,
            status=qp.get("status") or None,
            file_id=qp.get("file_id") or None,
            source_path=qp.get("source_path") or None,
            query=qp.get("q", qp.get("query", "")) or None,
            sort=qp.get("sort", "updated_desc"),
            limit=int(qp.get("limit", 25)),
            offset=int(qp.get("offset", 0)),
        )

    async def _stats(req: Request, pid: str):
        return service.get_statistics(pid)

    async def _graph(req: Request, pid: str):
        qp = req.query_params
        return service.get_knowledge_graph(
            pid,
            origin=qp.get("origin", "all"),
            category=qp.get("category") or None,
            status=qp.get("status") or None,
            query=qp.get("q", qp.get("query", "")) or None,
            limit=int(qp.get("limit", 5000)),
        )

    async def _search(req: Request, pid: str):
        qp = req.query_params
        return service.list_knowledge(
            pid,
            origin=qp.get("origin", "all"),
            category=qp.get("category") or None,
            status=qp.get("status") or None,
            source_path=qp.get("source_path") or None,
            query=qp.get("q", qp.get("query", "")),
            sort=qp.get("sort", "relevance"),
            limit=int(qp.get("limit", 25)),
            offset=int(qp.get("offset", 0)),
        )

    async def _by_source(req: Request, pid: str):
        return service.get_by_source_file(pid, req.path_params["file_id"])

    async def _create_memory(req: Request, pid: str):
        body = await req.json()
        payload = CreateExplicitMemoryRequest(**body)
        return service.create_explicit_memory(pid, payload)

    async def _update_memory(req: Request, pid: str):
        body = await req.json()
        payload = UpdateExplicitMemoryRequest(**body)
        return service.update_explicit_memory(pid, req.path_params["memory_id"], payload)

    async def _delete_memory(req: Request, pid: str):
        return service.delete_explicit_memory(pid, req.path_params["memory_id"])

    async def _detail(req: Request, pid: str):
        return service.get_detail(pid, req.path_params["memory_id"])

    async def _relationships(req: Request, pid: str):
        return service.get_relationships(pid, req.path_params["memory_id"])

    return [
        Route("/api/dashboard/projects/{project_id}/knowledge", _wrap(_list), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/statistics", _wrap(_stats), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/graph", _wrap(_graph), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/search", _wrap(_search), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/sources/{file_id}", _wrap(_by_source), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/memories", _wrap(_create_memory), methods=["POST"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/memories/{memory_id}", _wrap(_update_memory), methods=["PATCH"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/memories/{memory_id}", _wrap(_delete_memory), methods=["DELETE"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/{memory_id}", _wrap(_detail), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/knowledge/{memory_id}/relationships", _wrap(_relationships), methods=["GET"]),
    ]
