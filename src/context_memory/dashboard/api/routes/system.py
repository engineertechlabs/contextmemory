"""System status and administration API routes (Milestone 7.9)."""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.dashboard.services.system_admin_service import (
    SystemAdminService,
    SystemResourceNotFoundError,
    SystemValidationError,
)
from context_memory.dashboard.services.system_service import SystemDashboardService


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError as exc:
        raise SystemValidationError("Invalid JSON request body") from exc


def build_system_routes(
    service: SystemDashboardService,
    admin_service: SystemAdminService | None = None,
) -> list[Route]:
    def _wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            try:
                return await handler(request)
            except (ProjectNotFoundError, SystemResourceNotFoundError) as exc:
                return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)
            except SystemValidationError as exc:
                return JSONResponse({"error": "invalid_request", "detail": str(exc)}, status_code=400)

        return endpoint

    async def system_status(request: Request) -> JSONResponse:
        return JSONResponse(service.get_status().model_dump())

    routes = [Route("/api/dashboard/system/status", system_status, methods=["GET"])]
    if admin_service is None:
        return routes

    async def _overview(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_overview())

    async def _runtime(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_runtime())

    async def _settings_get(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_settings())

    async def _settings_patch(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.update_settings(body))

    async def _settings_validate(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.validate_settings(body))

    async def _settings_reset(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.reset_settings())

    async def _settings_history(request: Request) -> JSONResponse:
        return JSONResponse({"items": admin_service.get_settings_history()})

    async def _projects_list(request: Request) -> JSONResponse:
        return JSONResponse({"projects": admin_service.list_projects_detailed()})

    async def _projects_add(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.register_project(str(body.get("root_path") or "")))

    async def _project_detail(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_project_detail(request.path_params["project_id"]))

    async def _project_sync(request: Request) -> JSONResponse:
        pid = request.path_params["project_id"]
        admin_service.get_project_detail(pid)
        return JSONResponse(admin_service.cm.projects.sync(project_id=pid, verification_mode="incremental"))

    async def _project_export(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.export_project_data(request.path_params["project_id"]))

    async def _project_reindex(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.reindex_project(request.path_params["project_id"]))

    async def _project_deactivate(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.deactivate_project(request.path_params["project_id"]))

    async def _project_delete(request: Request) -> JSONResponse:
        confirm = request.query_params.get("confirm", "").lower() == "true"
        if not confirm:
            body = await _json_body(request)
            confirm = bool(body.get("confirm", False))
        return JSONResponse(admin_service.unregister_project(request.path_params["project_id"], confirm=confirm))

    async def _indexing(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_indexing_overview())

    async def _indexing_queue(request: Request) -> JSONResponse:
        ov = admin_service.get_indexing_overview()
        return JSONResponse({"size": ov["dirty_queue_size"], "items": ov["dirty_queue"]})

    async def _indexing_jobs(request: Request) -> JSONResponse:
        ov = admin_service.get_indexing_overview()
        return JSONResponse({"items": ov["recent_jobs"]})

    async def _indexing_patch(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.update_settings(body, section="indexing"))

    async def _integrations(request: Request) -> JSONResponse:
        return JSONResponse({"items": admin_service.list_integrations()})

    async def _integration_detail(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_integration_detail(request.path_params["integration_id"]))

    async def _integration_validate(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.validate_integration(request.path_params["integration_id"]))

    async def _integration_preview(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.preview_integration(request.path_params["integration_id"]))

    async def _storage(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_storage_overview())

    async def _storage_tables(request: Request) -> JSONResponse:
        st = admin_service.get_storage_overview()
        return JSONResponse({"table_counts": st["table_counts"], "indexes": st["indexes"]})

    async def _storage_integrity_check(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.cm.db.integrity_check())

    async def _backup_detail(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_backup_metadata(request.path_params["backup_id"]))

    async def _maintenance_op_history(request: Request) -> JSONResponse:
        return JSONResponse({"items": admin_service.list_maintenance_history(operation=request.path_params["operation"])})

    async def _storage_wal(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.run_wal_checkpoint())

    async def _privacy_get(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.get_privacy_inventory())

    async def _privacy_patch(request: Request) -> JSONResponse:
        body = await _json_body(request)
        for k in ("retrieval_telemetry_days", "timeline_retention_days", "session_history_days", "context_package_days"):
            if k in body:
                admin_service.privacy_settings[k] = max(1, int(body[k]))
        for k in ("store_query_previews", "redact_secrets"):
            if k in body:
                admin_service.privacy_settings[k] = bool(body[k])
        admin_service._persist_overrides({"privacy": admin_service.privacy_settings})
        return JSONResponse(admin_service.get_privacy_inventory())

    async def _privacy_cleanup(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(
            admin_service.cleanup_telemetry(
                confirm=bool(body.get("confirm", False)),
                target=str(body.get("target") or "retrieval_events"),
                older_than_days=int(body.get("older_than_days", 30)),
            )
        )

    async def _backups_list(request: Request) -> JSONResponse:
        return JSONResponse({"items": admin_service.list_backups()})

    async def _backups_create(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.create_backup(label=str(body.get("label") or "")))

    async def _backup_verify(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.verify_backup(request.path_params["backup_id"]))

    async def _backup_restore(request: Request) -> JSONResponse:
        body = await _json_body(request)
        return JSONResponse(admin_service.restore_backup(request.path_params["backup_id"], confirm=bool(body.get("confirm", False))))

    async def _backup_delete(request: Request) -> JSONResponse:
        confirm = request.query_params.get("confirm", "").lower() == "true"
        return JSONResponse(admin_service.delete_backup(request.path_params["backup_id"], confirm=confirm))

    async def _maintenance_list(request: Request) -> JSONResponse:
        return JSONResponse({"items": admin_service.list_maintenance_history()})

    async def _maintenance_run(request: Request) -> JSONResponse:
        return JSONResponse(admin_service.run_maintenance(request.path_params["operation"]))

    routes.extend(
        [
            Route("/api/dashboard/system/overview", _wrap(_overview), methods=["GET"]),
            Route("/api/dashboard/system/runtime", _wrap(_runtime), methods=["GET"]),
            Route("/api/dashboard/system/runtime/health", _wrap(_runtime), methods=["GET"]),
            Route("/api/dashboard/system/runtime/services", _wrap(_runtime), methods=["GET"]),
            Route("/api/dashboard/system/runtime/metrics", _wrap(_runtime), methods=["GET"]),
            Route("/api/dashboard/system/settings", _wrap(_settings_get), methods=["GET"]),
            Route("/api/dashboard/system/settings", _wrap(_settings_patch), methods=["PATCH"]),
            Route("/api/dashboard/system/settings/validate", _wrap(_settings_validate), methods=["POST"]),
            Route("/api/dashboard/system/settings/reset", _wrap(_settings_reset), methods=["POST"]),
            Route("/api/dashboard/system/settings/history", _wrap(_settings_history), methods=["GET"]),
            Route("/api/dashboard/system/projects", _wrap(_projects_list), methods=["GET"]),
            Route("/api/dashboard/system/projects", _wrap(_projects_add), methods=["POST"]),
            Route("/api/dashboard/system/projects/{project_id}", _wrap(_project_detail), methods=["GET"]),
            Route("/api/dashboard/system/projects/{project_id}/sync", _wrap(_project_sync), methods=["POST"]),
            Route("/api/dashboard/system/projects/{project_id}/export", _wrap(_project_export), methods=["GET"]),
            Route("/api/dashboard/system/projects/{project_id}/reindex", _wrap(_project_reindex), methods=["POST"]),
            Route("/api/dashboard/system/projects/{project_id}/deactivate", _wrap(_project_deactivate), methods=["POST"]),
            Route("/api/dashboard/system/projects/{project_id}", _wrap(_project_delete), methods=["DELETE"]),
            Route("/api/dashboard/system/indexing", _wrap(_indexing), methods=["GET"]),
            Route("/api/dashboard/system/indexing/queue", _wrap(_indexing_queue), methods=["GET"]),
            Route("/api/dashboard/system/indexing/jobs", _wrap(_indexing_jobs), methods=["GET"]),
            Route("/api/dashboard/system/indexing/settings", _wrap(_indexing_patch), methods=["PATCH"]),
            Route("/api/dashboard/system/integrations", _wrap(_integrations), methods=["GET"]),
            Route("/api/dashboard/system/integrations/{integration_id}", _wrap(_integration_detail), methods=["GET"]),
            Route("/api/dashboard/system/integrations/{integration_id}/validate", _wrap(_integration_validate), methods=["POST"]),
            Route("/api/dashboard/system/integrations/{integration_id}/preview", _wrap(_integration_preview), methods=["POST"]),
            Route("/api/dashboard/system/storage", _wrap(_storage), methods=["GET"]),
            Route("/api/dashboard/system/storage/tables", _wrap(_storage_tables), methods=["GET"]),
            Route("/api/dashboard/system/storage/integrity", _wrap(_storage_integrity_check), methods=["GET"]),
            Route("/api/dashboard/system/storage/integrity-check", _wrap(_storage_integrity_check), methods=["POST"]),
            Route("/api/dashboard/system/storage/wal-checkpoint", _wrap(_storage_wal), methods=["POST"]),
            Route("/api/dashboard/system/privacy", _wrap(_privacy_get), methods=["GET"]),
            Route("/api/dashboard/system/privacy", _wrap(_privacy_patch), methods=["PATCH"]),
            Route("/api/dashboard/system/privacy/inventory", _wrap(_privacy_get), methods=["GET"]),
            Route("/api/dashboard/system/privacy/cleanup", _wrap(_privacy_cleanup), methods=["POST"]),
            Route("/api/dashboard/system/backups", _wrap(_backups_list), methods=["GET"]),
            Route("/api/dashboard/system/backups", _wrap(_backups_create), methods=["POST"]),
            Route("/api/dashboard/system/backups/{backup_id}", _wrap(_backup_detail), methods=["GET"]),
            Route("/api/dashboard/system/backups/{backup_id}/verify", _wrap(_backup_verify), methods=["POST"]),
            Route("/api/dashboard/system/backups/{backup_id}/restore", _wrap(_backup_restore), methods=["POST"]),
            Route("/api/dashboard/system/backups/{backup_id}", _wrap(_backup_delete), methods=["DELETE"]),
            Route("/api/dashboard/system/maintenance", _wrap(_maintenance_list), methods=["GET"]),
            Route("/api/dashboard/system/maintenance/{operation}/run", _wrap(_maintenance_run), methods=["POST"]),
            Route("/api/dashboard/system/maintenance/{operation}/history", _wrap(_maintenance_op_history), methods=["GET"]),
        ]
    )
    return routes
