"""System status service for the dashboard."""

from __future__ import annotations

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.schemas.system import SystemStatusResponse


class SystemDashboardService:
    """Exposes non-sensitive local system diagnostics."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app

    def get_status(self) -> SystemStatusResponse:
        diag = self.cm.metrics.get_diagnostics()
        return SystemStatusResponse(
            status="ok",
            database_exists=bool(diag["database"]["exists"]),
            registered_projects=int(diag["database"]["registered_projects"]),
            watcher_running=bool(diag["watcher"]["running"]),
            worker_running=bool(diag["watcher"]["worker_running"]),
            pending_dirty_total=int(diag["dirty_queue"]["pending_total"]),
        )
