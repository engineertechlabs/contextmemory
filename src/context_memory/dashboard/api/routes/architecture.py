"""Architecture & Dependency Explorer API routes."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.schemas.system import ErrorResponse
from context_memory.dashboard.services.architecture_service import (
    ArchitectureDashboardService,
    NodeNotFoundError,
)
from context_memory.dashboard.services.project_service import ProjectNotFoundError


def build_architecture_routes(service: ArchitectureDashboardService) -> list[Route]:
    def _wrap(handler):
        async def _endpoint(request: Request) -> JSONResponse:
            project_id = request.path_params["project_id"]
            try:
                res = handler(request, project_id)
                payload = res.model_dump() if hasattr(res, "model_dump") else res
                return JSONResponse(payload)
            except (ProjectNotFoundError, NodeNotFoundError) as exc:
                return JSONResponse(ErrorResponse(error="not_found", detail=str(exc)).model_dump(), status_code=404)
            except ValueError as exc:
                return JSONResponse(ErrorResponse(error="bad_request", detail=str(exc)).model_dump(), status_code=400)

        return _endpoint

    def _get_graph(req: Request, pid: str):
        qp = req.query_params
        include_unres = qp.get("include_unresolved", "true").lower() != "false"
        return service.get_graph(
            project_id=pid,
            language=qp.get("language") or None,
            search=qp.get("search") or None,
            include_unresolved=include_unres,
            focus_file_id=qp.get("focus_file_id") or None,
            limit=int(qp.get("limit", 120)),
            offset=int(qp.get("offset", 0)),
        )

    def _get_node(req: Request, pid: str):
        return service.get_node_detail(pid, req.path_params["file_id"])

    def _get_node_deps(req: Request, pid: str):
        return service.get_node_dependencies(pid, req.path_params["file_id"])

    def _search(req: Request, pid: str):
        qp = req.query_params
        return service.search_nodes(
            project_id=pid,
            query=qp.get("q", qp.get("query", "")),
            language=qp.get("language") or None,
            limit=int(qp.get("limit", 30)),
        )

    def _stats(req: Request, pid: str):
        return service.get_statistics(pid)

    def _detailed(req: Request, pid: str):
        qp = req.query_params
        return service.get_detailed_graph(
            project_id=pid,
            language=qp.get("language") or None,
            framework=qp.get("framework") or None,
            search=qp.get("search") or None,
            symbol_kind=qp.get("symbol_kind") or None,
            focus_file_id=qp.get("focus_file_id") or None,
            limit=max(1, min(int(qp.get("limit", 45)), 120)),
        )

    def _symbol_context(req: Request, pid: str):
        qp = req.query_params
        fid = qp.get("file_id") or ""
        ls = int(qp["line_start"]) if qp.get("line_start") else None
        le = int(qp["line_end"]) if qp.get("line_end") else None
        return service.get_symbol_source_context(pid, fid, ls, le)

    return [
        Route("/api/dashboard/projects/{project_id}/architecture", _wrap(_get_graph), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/architecture/detailed", _wrap(_detailed), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/architecture/symbol-context", _wrap(_symbol_context), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/architecture/nodes/{file_id}", _wrap(_get_node), methods=["GET"]),
        Route(
            "/api/dashboard/projects/{project_id}/architecture/nodes/{file_id}/dependencies",
            _wrap(_get_node_deps),
            methods=["GET"],
        ),
        Route("/api/dashboard/projects/{project_id}/architecture/search", _wrap(_search), methods=["GET"]),
        Route("/api/dashboard/projects/{project_id}/architecture/statistics", _wrap(_stats), methods=["GET"]),
    ]
