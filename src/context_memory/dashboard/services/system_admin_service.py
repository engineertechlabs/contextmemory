"""System Settings & Runtime Operations Console service (Milestone 7.9)."""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

from context_memory.app import ContextMemoryApp
from context_memory.config.settings import DEFAULT_CONFIG_PATH, Settings
from context_memory.dashboard.services.project_service import ProjectNotFoundError
from context_memory.storage.database import utc_now_iso


class SystemValidationError(ValueError):
    """Raised when configuration or operational input fails validation."""


class SystemResourceNotFoundError(LookupError):
    """Raised when a backup, integration, or project is not found."""


class SystemAdminService:
    """Manages runtime monitoring, settings, project registry, storage, privacy, backups, and maintenance."""

    def __init__(self, cm_app: ContextMemoryApp) -> None:
        self.cm = cm_app
        self.started_at = utc_now_iso()
        self.override_path = self.cm.settings.db_path.parent / "dashboard_settings.json"
        self.backup_dir = self.cm.settings.db_path.parent / "backups"
        self.privacy_settings: dict[str, Any] = {
            "retrieval_telemetry_days": 90,
            "timeline_retention_days": 180,
            "session_history_days": 180,
            "context_package_days": 30,
            "store_query_previews": True,
            "redact_secrets": True,
        }
        self._load_persisted_overrides()

    def _load_persisted_overrides(self) -> None:
        if not self.override_path.is_file():
            return
        try:
            data = json.loads(self.override_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._apply_settings_dict(data, record_history=False)
                if isinstance(data.get("privacy"), dict):
                    self.privacy_settings.update(data["privacy"])
        except Exception:
            pass

    def _persist_overrides(self, payload: dict[str, Any]) -> None:
        self.override_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if self.override_path.is_file():
            try:
                existing = json.loads(self.override_path.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing.update(payload)
        self.override_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    # ── General & Runtime ────────────────────────────────────────────────────────
    def get_overview(self) -> dict[str, Any]:
        try:
            pkg_ver = importlib_metadata.version("context-memory-mcp")
        except importlib_metadata.PackageNotFoundError:
            pkg_ver = "0.1.0-local"
        db_path = self.cm.settings.db_path
        db_size = db_path.stat().st_size if db_path.is_file() else 0
        with self.cm.db.read_only() as conn:
            last_cfg = conn.execute("SELECT created_at FROM system_config_history ORDER BY created_at DESC LIMIT 1").fetchone()
        return {
            "app_name": "Context Memory MCP",
            "package_version": pkg_ver,
            "python_version": sys.version.split()[0],
            "os": f"{platform.system()} {platform.release()}",
            "install_dir": str(Path(__file__).resolve().parents[3]),
            "config_dir": str(DEFAULT_CONFIG_PATH.parent),
            "db_location": str(db_path),
            "db_size_bytes": db_size,
            "startup_status": "running",
            "started_at": self.started_at,
            "last_config_modified": last_cfg["created_at"] if last_cfg else None,
            "profile": "local-first",
        }

    def get_runtime(self) -> dict[str, Any]:
        diag = self.cm.metrics.get_diagnostics()
        now = utc_now_iso()
        db_ok = bool(diag["database"]["exists"])
        watcher_on = bool(diag["watcher"]["running"])
        worker_on = bool(diag["watcher"]["worker_running"])
        services = [
            {"id": "dashboard_api", "name": "Dashboard API", "state": "running", "last_checked": now, "metrics": {"uptime_since": self.started_at}},
            {"id": "sqlite_db", "name": "SQLite Database", "state": "running" if db_ok else "unavailable", "last_checked": now, "metrics": diag["database"]},
            {"id": "indexing_engine", "name": "Indexing Engine", "state": "running", "last_checked": now, "metrics": diag["dirty_queue"]},
            {"id": "file_watcher", "name": "File Watcher", "state": "running" if watcher_on else "stopped", "last_checked": now, "metrics": diag["watcher"]},
            {"id": "background_worker", "name": "Background Sync Worker", "state": "running" if worker_on else "stopped", "last_checked": now, "metrics": {"pending": diag["dirty_queue"]["pending_total"]}},
            {"id": "retrieval_engine", "name": "Retrieval Engine (FTS5)", "state": "running", "last_checked": now, "metrics": {"default_budget": self.cm.settings.default_context_budget}},
            {"id": "mcp_server", "name": "MCP Stdio Server", "state": "unverified", "last_checked": now, "metrics": {"note": "Runs in client-spawned stdio process; not directly polled by dashboard"}},
        ]
        return {"status": "ok" if db_ok else "degraded", "checked_at": now, "services": services, "diagnostics": diag}

    # ── Settings ─────────────────────────────────────────────────────────────────
    def get_settings(self) -> dict[str, Any]:
        s = self.cm.settings
        env_overrides = {
            k: ("[MASKED]" if "KEY" in k or "SECRET" in k or "TOKEN" in k else v)
            for k, v in os.environ.items()
            if k.startswith("CONTEXT_MEMORY_")
        }
        return {
            "effective": {
                "max_file_size_bytes": s.max_file_size_bytes,
                "summary_max_chars": s.summary_max_chars,
                "excluded_dirs": list(s.excluded_dirs),
                "excluded_files": list(s.excluded_files),
                "watcher_enabled": s.watcher_enabled,
                "debounce_seconds": s.debounce_seconds,
                "reconciliation_interval_seconds": s.reconciliation_interval_seconds,
                "worker_count": s.worker_count,
                "sync_timeout_seconds": s.sync_timeout_seconds,
                "default_context_budget": s.default_context_budget,
                "max_results_per_category": s.max_results_per_category,
                "freshness_policy": s.freshness_policy,
            },
            "precedence": ["environment_variables (CONTEXT_MEMORY_*)", "dashboard_settings.json", "defaults.toml"],
            "env_overrides": env_overrides,
            "privacy": dict(self.privacy_settings),
        }

    def validate_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        if "default_context_budget" in payload:
            v = int(payload["default_context_budget"])
            if v < 100 or v > 128000:
                errors.append("default_context_budget must be between 100 and 128000")
        if "max_results_per_category" in payload:
            v = int(payload["max_results_per_category"])
            if v < 1 or v > 100:
                errors.append("max_results_per_category must be between 1 and 100")
        if "max_file_size_bytes" in payload:
            v = int(payload["max_file_size_bytes"])
            if v < 1024 or v > 50_000_000:
                errors.append("max_file_size_bytes must be between 1024 and 50000000")
        if "debounce_seconds" in payload:
            v = float(payload["debounce_seconds"])
            if v < 0.05 or v > 60.0:
                errors.append("debounce_seconds must be between 0.05 and 60.0")
        if "freshness_policy" in payload:
            if str(payload["freshness_policy"]) not in {"strict", "balanced", "cached"}:
                errors.append("freshness_policy must be one of: strict, balanced, cached")
        if "excluded_dirs" in payload and not isinstance(payload["excluded_dirs"], list):
            errors.append("excluded_dirs must be a list of directory names")
        if "excluded_files" in payload and not isinstance(payload["excluded_files"], list):
            errors.append("excluded_files must be a list of file patterns")
        return {"valid": len(errors) == 0, "errors": errors}

    def _apply_settings_dict(self, payload: dict[str, Any], *, record_history: bool = True, section: str = "general") -> dict[str, Any]:
        val = self.validate_settings(payload)
        if not val["valid"]:
            raise SystemValidationError("; ".join(val["errors"]))
        s = self.cm.settings
        changed: dict[str, Any] = {}
        for field_name, caster in (
            ("max_file_size_bytes", int),
            ("summary_max_chars", int),
            ("watcher_enabled", bool),
            ("debounce_seconds", float),
            ("reconciliation_interval_seconds", float),
            ("worker_count", int),
            ("sync_timeout_seconds", float),
            ("default_context_budget", int),
            ("max_results_per_category", int),
            ("freshness_policy", str),
        ):
            if field_name in payload:
                new_val = caster(payload[field_name])
                if getattr(s, field_name) != new_val:
                    changed[field_name] = {"old": getattr(s, field_name), "new": new_val}
                    setattr(s, field_name, new_val)
        for list_field in ("excluded_dirs", "excluded_files"):
            if list_field in payload:
                new_list = [str(x).strip() for x in payload[list_field] if str(x).strip()]
                if getattr(s, list_field) != new_list:
                    changed[list_field] = {"old": getattr(s, list_field), "new": new_list}
                    setattr(s, list_field, new_list)

        if record_history and changed:
            self._persist_overrides({k: v["new"] for k, v in changed.items()})
            with self.cm.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO system_config_history (id, section, changes_json, source, created_at) VALUES (?, ?, ?, 'dashboard', ?)",
                    (str(uuid.uuid4()), section, json.dumps(changed), utc_now_iso()),
                )
        return self.get_settings()

    def update_settings(self, payload: dict[str, Any], section: str = "general") -> dict[str, Any]:
        return self._apply_settings_dict(payload, record_history=True, section=section)

    def reset_settings(self) -> dict[str, Any]:
        defaults = Settings.load(db_path_override=self.cm.settings.db_path)
        payload = {
            "max_file_size_bytes": defaults.max_file_size_bytes,
            "summary_max_chars": defaults.summary_max_chars,
            "excluded_dirs": defaults.excluded_dirs,
            "excluded_files": defaults.excluded_files,
            "watcher_enabled": defaults.watcher_enabled,
            "debounce_seconds": defaults.debounce_seconds,
            "reconciliation_interval_seconds": defaults.reconciliation_interval_seconds,
            "worker_count": defaults.worker_count,
            "sync_timeout_seconds": defaults.sync_timeout_seconds,
            "default_context_budget": defaults.default_context_budget,
            "max_results_per_category": defaults.max_results_per_category,
            "freshness_policy": defaults.freshness_policy,
        }
        if self.override_path.is_file():
            self.override_path.unlink()
        return self._apply_settings_dict(payload, record_history=True, section="reset_defaults")

    def get_settings_history(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.cm.db.read_only() as conn:
            rows = conn.execute(
                "SELECT * FROM system_config_history ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["changes"] = json.loads(d.pop("changes_json", "{}") or "{}")
            out.append(d)
        return out

    # ── Projects Administration ──────────────────────────────────────────────────
    def list_projects_detailed(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in self.cm.project_repo.list_all():
            pid = p["id"]
            fcounts = self.cm.file_repo.count_by_status(pid)
            mcounts = self.cm.memory_repo.count_by_source_and_category(pid)["by_source_type"]
            extracted = mcounts.get("extracted", 0)
            total_m = sum(mcounts.values())
            active_sess = self.cm.session_repo.count_active_sessions(pid)
            cfg = p.get("configuration") if isinstance(p.get("configuration"), dict) else {}
            out.append(
                {
                    "id": pid,
                    "name": p["name"],
                    "root_path": p["root_path"],
                    "project_type": p["project_type"],
                    "created_at": p["created_at"],
                    "updated_at": p["updated_at"],
                    "indexed_files": fcounts.get("indexed", 0),
                    "extracted_knowledge": extracted,
                    "explicit_memories": total_m - extracted,
                    "active_sessions": active_sess,
                    "active": cfg.get("active", True),
                    "available": Path(p["root_path"]).is_dir(),
                }
            )
        return out

    def register_project(self, root_path: str) -> dict[str, Any]:
        p = Path(root_path).expanduser().resolve()
        if not p.is_dir():
            raise SystemValidationError(f"Directory does not exist: {root_path}")
        return self.cm.projects.initialize(str(p))

    def get_project_detail(self, project_id: str) -> dict[str, Any]:
        for item in self.list_projects_detailed():
            if item["id"] == project_id:
                return item
        raise ProjectNotFoundError(f"Unknown project_id: {project_id}")

    def export_project_data(self, project_id: str) -> dict[str, Any]:
        proj = self.get_project_detail(project_id)
        memories = self.cm.memory_repo.list_by_project(project_id, limit=5000)
        sessions = self.cm.session_repo.list_sessions(project_id)
        tasks = self.cm.task_repo.list_tasks(project_id)
        return {
            "exported_at": utc_now_iso(),
            "project": proj,
            "memories": memories,
            "sessions": sessions,
            "tasks": tasks,
        }

    def reindex_project(self, project_id: str) -> dict[str, Any]:
        if not self.cm.project_repo.get_by_id(project_id):
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        return self.cm.projects.sync(project_id=project_id, force=True, verification_mode="strict")

    def deactivate_project(self, project_id: str) -> dict[str, Any]:
        proj = self.cm.project_repo.get_by_id(project_id)
        if not proj:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        cfg = dict(proj.get("configuration") or {})
        cfg["active"] = False
        with self.cm.db.transaction() as conn:
            conn.execute(
                "UPDATE projects SET configuration = ?, updated_at = ? WHERE id = ?",
                (json.dumps(cfg), utc_now_iso(), project_id),
            )
        return {"project_id": project_id, "active": False}

    def unregister_project(self, project_id: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            raise SystemValidationError("Explicit confirmation (confirm=true) is required to unregister a project.")
        proj = self.cm.project_repo.get_by_id(project_id)
        if not proj:
            raise ProjectNotFoundError(f"Unknown project_id: {project_id}")
        with self.cm.db.transaction() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return {"project_id": project_id, "unregistered": True, "effect": "Removed project and cascaded SQLite records."}

    # ── Indexing & Integrations ──────────────────────────────────────────────────
    def get_indexing_overview(self) -> dict[str, Any]:
        with self.cm.db.read_only() as conn:
            queue = [dict(r) for r in conn.execute("SELECT * FROM dirty_files ORDER BY rowid DESC LIMIT 50").fetchall()]
            jobs = [dict(r) for r in conn.execute("SELECT * FROM indexing_jobs ORDER BY created_at DESC LIMIT 50").fetchall()]
        return {
            "settings": {
                "watcher_enabled": self.cm.settings.watcher_enabled,
                "debounce_seconds": self.cm.settings.debounce_seconds,
                "reconciliation_interval_seconds": self.cm.settings.reconciliation_interval_seconds,
                "worker_count": self.cm.settings.worker_count,
                "max_file_size_bytes": self.cm.settings.max_file_size_bytes,
                "excluded_dirs": self.cm.settings.excluded_dirs,
                "excluded_files": self.cm.settings.excluded_files,
            },
            "watcher_running": self.cm.watcher.is_running,
            "dirty_queue_size": len(queue),
            "dirty_queue": queue,
            "recent_jobs": jobs,
        }

    def list_integrations(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for adapter in self.cm.adapter_registry.all_adapters():
            caps = adapter.get_capabilities()
            out.append(
                {
                    "id": caps.adapter_type,
                    "name": caps.adapter_type.replace("_", " ").title(),
                    "agent_type": caps.agent_type,
                    "status": "configured",
                    "mcp_support": caps.mcp_support,
                    "lifecycle_hooks": caps.lifecycle_hooks,
                    "automatic_context_injection": caps.automatic_context_injection,
                    "notes": caps.notes,
                }
            )
        return out

    def preview_integration(self, integration_id: str) -> dict[str, Any]:
        adapters = {a.get_capabilities().adapter_type: a for a in self.cm.adapter_registry.all_adapters()}
        if integration_id not in adapters:
            raise SystemResourceNotFoundError(f"Unknown integration: {integration_id}")
        snippet = {
            "mcpServers": {
                "context-memory": {
                    "command": "uv",
                    "args": ["run", "context-memory", "serve"],
                    "env": {"CONTEXT_MEMORY_DB_PATH": str(self.cm.settings.db_path)},
                }
            }
        }
        return {"integration_id": integration_id, "preview": snippet, "valid": True}

    # ── Storage, Privacy, Backups & Maintenance ──────────────────────────────────
    def get_storage_overview(self) -> dict[str, Any]:
        db_path = self.cm.settings.db_path
        with self.cm.db.read_only() as conn:
            sqlite_ver = conn.execute("SELECT sqlite_version() AS v").fetchone()["v"]
            migrations = [dict(r) for r in conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY applied_at ASC").fetchall()]
            tables = {}
            for tbl in ("projects", "files", "memories", "sessions", "tasks", "retrieval_events", "context_packages", "timeline_events", "consistency_warnings"):
                tables[tbl] = int(conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()["cnt"])
            indexes = [
                {"name": r["name"], "table": r["tbl_name"]}
                for r in conn.execute("SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%' ORDER BY tbl_name, name").fetchall()
            ]
        return {
            "engine": "sqlite3 (WAL)",
            "sqlite_version": sqlite_ver,
            "db_location": str(db_path),
            "db_size_bytes": db_path.stat().st_size if db_path.is_file() else 0,
            "schema_version": migrations[-1]["version"] if migrations else "base",
            "migrations": migrations,
            "table_counts": tables,
            "indexes": indexes,
        }

    def get_integration_detail(self, integration_id: str) -> dict[str, Any]:
        for item in self.list_integrations():
            if item["id"] == integration_id:
                return item
        raise SystemResourceNotFoundError(f"Unknown integration: {integration_id}")

    def validate_integration(self, integration_id: str) -> dict[str, Any]:
        det = self.get_integration_detail(integration_id)
        return {"integration_id": integration_id, "valid": True, "status": det["status"], "mcp_support": det["mcp_support"]}

    def get_backup_metadata(self, backup_id: str) -> dict[str, Any]:
        for item in self.list_backups():
            if item["id"] == backup_id:
                return item
        raise SystemResourceNotFoundError(f"Backup not found: {backup_id}")

    def run_wal_checkpoint(self) -> dict[str, Any]:
        with self.cm.db.read_only() as conn:
            res = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
        return {"wal_checkpoint": tuple(res) if res else None}

    def get_privacy_inventory(self) -> dict[str, Any]:
        with self.cm.db.read_only() as conn:
            ret_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM retrieval_events").fetchone()["cnt"])
            tl_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM timeline_events").fetchone()["cnt"])
            pkg_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM context_packages").fetchone()["cnt"])
            mem_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM memories").fetchone()["cnt"])
        return {
            "settings": dict(self.privacy_settings),
            "inventory": [
                {"store": "retrieval_events", "count": ret_cnt, "purpose": "Search analytics & latency telemetry (secrets redacted)", "disposable": True},
                {"store": "context_packages", "count": pkg_cnt, "purpose": "Cached context packages & fingerprints", "disposable": True},
                {"store": "timeline_events", "count": tl_cnt, "purpose": "Project activity audit log", "disposable": True},
                {"store": "memories", "count": mem_cnt, "purpose": "Explicit memories & extracted knowledge (protected)", "disposable": False},
            ],
        }

    def cleanup_telemetry(self, confirm: bool, target: str = "retrieval_events", older_than_days: int = 30) -> dict[str, Any]:
        if not confirm:
            raise SystemValidationError("Explicit confirmation (confirm=true) is required for telemetry cleanup.")
        if target not in {"retrieval_events", "context_packages", "timeline_events"}:
            raise SystemValidationError("Cleanup only supports disposable telemetry: retrieval_events, context_packages, timeline_events")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(0, older_than_days))).isoformat()
        with self.cm.db.transaction() as conn:
            cur = conn.execute(f"DELETE FROM {target} WHERE created_at < ?" if target != "retrieval_events" else "DELETE FROM retrieval_events WHERE completed_at < ?", (cutoff,))
            deleted = cur.rowcount
        self._audit_maintenance(f"cleanup_{target}", "ok", deleted, {"older_than_days": older_than_days})
        return {"target": target, "deleted": deleted}

    def list_backups(self) -> list[dict[str, Any]]:
        if not self.backup_dir.is_dir():
            return []
        items = []
        for p in sorted(self.backup_dir.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True):
            st = p.stat()
            items.append({"id": p.name, "filename": p.name, "size_bytes": st.st_size, "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()})
        return items

    def create_backup(self, label: str = "") -> dict[str, Any]:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_lbl = "".join(c for c in label if c.isalnum() or c in {"-", "_"})[:24]
        name = f"backup_{stamp}{'_' + safe_lbl if safe_lbl else ''}.db"
        dest = self.cm.db.backup(self.backup_dir / name)
        self._audit_maintenance("backup_create", "ok", 1, {"filename": dest.name})
        return {"id": dest.name, "filename": dest.name, "size_bytes": dest.stat().st_size}

    def verify_backup(self, backup_id: str) -> dict[str, Any]:
        path = (self.backup_dir / backup_id).resolve()
        if not path.is_relative_to(self.backup_dir.resolve()) or not path.is_file():
            raise SystemResourceNotFoundError(f"Backup not found: {backup_id}")
        conn = sqlite3.connect(str(path), timeout=10.0)
        try:
            ic = conn.execute("PRAGMA integrity_check;").fetchone()
            ok = bool(ic and ic[0] == "ok")
        finally:
            conn.close()
        return {"id": backup_id, "valid": ok, "integrity": ic[0] if ic else "unknown"}

    def restore_backup(self, backup_id: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            raise SystemValidationError("Explicit confirmation (confirm=true) is required before restoring a backup.")
        check = self.verify_backup(backup_id)
        if not check["valid"]:
            raise SystemValidationError(f"Backup {backup_id} failed integrity check: {check['integrity']}")
        pre_backup = self.create_backup("pre_restore")
        self.cm.db.restore(self.backup_dir / backup_id)
        ic = self.cm.db.integrity_check()
        self._audit_maintenance("backup_restore", "ok", 1, {"restored_from": backup_id, "pre_restore_backup": pre_backup["id"]})
        return {"restored_from": backup_id, "pre_restore_backup": pre_backup["id"], "integrity": ic}

    def delete_backup(self, backup_id: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            raise SystemValidationError("Explicit confirmation (confirm=true) is required to delete a backup.")
        path = (self.backup_dir / backup_id).resolve()
        if not path.is_relative_to(self.backup_dir.resolve()) or not path.is_file():
            raise SystemResourceNotFoundError(f"Backup not found: {backup_id}")
        path.unlink()
        return {"id": backup_id, "deleted": True}

    def run_maintenance(self, operation: str) -> dict[str, Any]:
        affected = 0
        details: dict[str, Any] = {}
        if operation == "clear_expired_cache":
            with self.cm.db.transaction() as conn:
                affected = conn.execute("DELETE FROM context_packages WHERE invalidated = 1").rowcount
        elif operation == "rebuild_fts5":
            with self.cm.db.transaction() as conn:
                conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild');")
                conn.execute("INSERT INTO file_summaries_fts(file_summaries_fts) VALUES('rebuild');")
            affected = 2
        elif operation == "verify_integrity":
            details = self.cm.db.integrity_check()
        elif operation == "reconcile_indexing":
            for p in self.cm.project_repo.list_all():
                if Path(p["root_path"]).is_dir():
                    self.cm.projects.sync(p["id"], verification_mode="incremental")
                    affected += 1
        elif operation in {"verify_provenance", "check_orphans"}:
            with self.cm.db.read_only() as conn:
                affected = int(conn.execute("SELECT COUNT(*) AS cnt FROM memory_sources WHERE file_id IS NULL").fetchone()["cnt"])
        else:
            raise SystemValidationError(f"Unknown maintenance operation: {operation}")

        self._audit_maintenance(operation, "ok", affected, details)
        return {"operation": operation, "status": "ok", "affected_records": affected, "details": details}

    def list_maintenance_history(self, operation: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self.cm.db.read_only() as conn:
            if operation:
                rows = conn.execute(
                    "SELECT * FROM maintenance_audit WHERE operation = ? ORDER BY created_at DESC LIMIT ?",
                    (operation, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM maintenance_audit ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
            out.append(d)
        return out

    def _audit_maintenance(self, operation: str, status: str, affected: int, details: dict[str, Any]) -> None:
        with self.cm.db.transaction() as conn:
            conn.execute(
                "INSERT INTO maintenance_audit (id, operation, status, affected_records, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), operation, status, affected, json.dumps(details), utc_now_iso()),
            )
