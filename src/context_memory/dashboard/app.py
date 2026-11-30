"""Starlette ASGI application for the local Context Memory Dashboard."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.api.routes.agents import build_agent_routes
from context_memory.dashboard.api.routes.analytics import build_analytics_routes
from context_memory.dashboard.api.routes.architecture import build_architecture_routes
from context_memory.dashboard.api.routes.consistency import build_consistency_routes
from context_memory.dashboard.api.routes.decisions import build_decision_routes
from context_memory.dashboard.api.routes.knowledge import build_knowledge_routes
from context_memory.dashboard.api.routes.overview import build_overview_routes
from context_memory.dashboard.api.routes.projects import build_project_routes
from context_memory.dashboard.api.routes.system import build_system_routes
from context_memory.dashboard.api.routes.timeline import build_timeline_routes
from context_memory.dashboard.services.agent_service import AgentDashboardService
from context_memory.dashboard.services.analytics_service import AnalyticsDashboardService
from context_memory.dashboard.services.architecture_service import ArchitectureDashboardService
from context_memory.dashboard.services.consistency_service import ConsistencyDashboardService
from context_memory.dashboard.services.decisions_service import DecisionsDashboardService
from context_memory.dashboard.services.knowledge_service import KnowledgeDashboardService
from context_memory.dashboard.services.overview_service import OverviewDashboardService
from context_memory.dashboard.services.project_service import ProjectDashboardService
from context_memory.dashboard.services.system_admin_service import SystemAdminService
from context_memory.dashboard.services.system_service import SystemDashboardService
from context_memory.dashboard.services.timeline_service import TimelineDashboardService


DASHBOARD_DIR = Path(__file__).resolve().parent
STATIC_DIR = DASHBOARD_DIR / "static"
TEMPLATES_DIR = DASHBOARD_DIR / "templates"


def create_dashboard_app(
    db_path: Path | None = None,
    cm_app: ContextMemoryApp | None = None,
) -> Starlette:
    """Create the local-only Starlette Dashboard ASGI application."""
    owns_app = cm_app is None
    app_instance = cm_app or ContextMemoryApp.create(db_path=db_path)

    project_svc = ProjectDashboardService(app_instance)
    overview_svc = OverviewDashboardService(app_instance)
    arch_svc = ArchitectureDashboardService(app_instance)
    knowledge_svc = KnowledgeDashboardService(app_instance)
    decisions_svc = DecisionsDashboardService(app_instance)
    timeline_svc = TimelineDashboardService(app_instance)
    agent_svc = AgentDashboardService(app_instance)
    consistency_svc = ConsistencyDashboardService(app_instance)
    analytics_svc = AnalyticsDashboardService(app_instance)
    system_svc = SystemDashboardService(app_instance)
    system_admin_svc = SystemAdminService(app_instance)

    async def index(request: Request) -> FileResponse:
        return FileResponse(
            TEMPLATES_DIR / "index.html",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    @asynccontextmanager
    async def lifespan(app: Starlette):
        yield
        if owns_app:
            app_instance.shutdown()

    routes = [
        Route("/", index, methods=["GET"]),
        *build_project_routes(project_svc),
        *build_overview_routes(overview_svc),
        *build_architecture_routes(arch_svc),
        *build_knowledge_routes(knowledge_svc),
        *build_decision_routes(decisions_svc),
        *build_timeline_routes(timeline_svc),
        *build_agent_routes(agent_svc),
        *build_consistency_routes(consistency_svc),
        *build_analytics_routes(analytics_svc),
        *build_system_routes(system_svc, system_admin_svc),
        Mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static"),
    ]

    async def _no_cache_dispatch(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    starlette_app = Starlette(routes=routes, lifespan=lifespan)
    starlette_app.add_middleware(BaseHTTPMiddleware, dispatch=_no_cache_dispatch)
    starlette_app.state.cm_app = app_instance
    return starlette_app
