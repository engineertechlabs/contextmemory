"""Project repository for registration and metadata lookup."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class ProjectRepository:
    """CRUD operations for the projects table."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_by_id(self, project_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def get_by_root_path(self, root_path: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM projects WHERE root_path = ?", (root_path,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            return [self._row_to_dict(r) for r in rows]

    def register_or_get(
        self,
        root_path: str,
        name: str,
        project_type: str = "unknown",
        configuration: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Register a project or return existing one. Returns (project_dict, created)."""
        existing = self.get_by_root_path(root_path)
        if existing is not None:
            return existing, False

        now = utc_now_iso()
        project_id = str(uuid.uuid4())
        config_json = json.dumps(configuration or {})
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, root_path, project_type, created_at, updated_at, configuration)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, name, root_path, project_type, now, now, config_json),
            )
        created = self.get_by_id(project_id)
        assert created is not None
        return created, True

    def touch_updated(self, project_id: str, project_type: str | None = None) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if project_type is not None:
                conn.execute(
                    "UPDATE projects SET updated_at = ?, project_type = ? WHERE id = ?",
                    (now, project_type, project_id),
                )
            else:
                conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["configuration"] = json.loads(d["configuration"]) if d.get("configuration") else {}
        return d
