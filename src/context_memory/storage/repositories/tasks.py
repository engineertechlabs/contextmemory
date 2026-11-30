"""Task, context package, and cross-agent handoff repository."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class TaskRepository:
    """CRUD operations for tasks, context_packages, and handoffs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create_task(
        self,
        project_id: str,
        description: str,
        agent_id: str | None = None,
        session_id: str | None = None,
        status: str = "active",
        related_files: list[str] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        task_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, project_id, agent_id, session_id, description, status,
                    started_at, updated_at, related_files, decisions_made, checkpoint_ids
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]')
                """,
                (
                    task_id,
                    project_id,
                    agent_id,
                    session_id,
                    description,
                    status,
                    now,
                    now,
                    json.dumps(related_files or []),
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            assert row is not None
            return self._task_to_dict(row)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._task_to_dict(row) if row else None

    def list_tasks(self, project_id: str, status: str | None = None) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE project_id = ? AND status = ? ORDER BY updated_at DESC",
                    (project_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE project_id = ? ORDER BY updated_at DESC",
                    (project_id,),
                ).fetchall()
            return [self._task_to_dict(r) for r in rows]

    def update_task(
        self,
        task_id: str,
        status: str | None = None,
        description: str | None = None,
        related_files: list[str] | None = None,
        decisions_made: list[str] | None = None,
        append_checkpoint_id: str | None = None,
        completed_at: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            existing = self._task_to_dict(row)
            new_status = status if status is not None else existing["status"]
            new_desc = description if description is not None else existing["description"]
            new_files = related_files if related_files is not None else existing["related_files"]
            new_decisions = decisions_made if decisions_made is not None else existing["decisions_made"]
            new_cps = list(existing["checkpoint_ids"])
            if append_checkpoint_id and append_checkpoint_id not in new_cps:
                new_cps.append(append_checkpoint_id)
            new_completed = completed_at if completed_at is not None else existing["completed_at"]

            conn.execute(
                """
                UPDATE tasks
                SET status = ?, description = ?, updated_at = ?, completed_at = ?,
                    related_files = ?, decisions_made = ?, checkpoint_ids = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    new_desc,
                    now,
                    new_completed,
                    json.dumps(new_files),
                    json.dumps(new_decisions),
                    json.dumps(new_cps),
                    task_id,
                ),
            )
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            assert updated is not None
            return self._task_to_dict(updated)

    def count_tasks_by_status(self, project_id: str | None = None) -> dict[str, int]:
        with self.db.read_only() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM tasks WHERE project_id = ? GROUP BY status",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status").fetchall()
            return {r["status"]: int(r["cnt"]) for r in rows}

    def record_context_package(
        self,
        project_id: str,
        fingerprint: str,
        task_description: str,
        estimated_tokens: int,
        session_id: str | None = None,
        agent_id: str | None = None,
        status: str = "prepared",
        actual_tokens: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Record a context package and return (package_dict, is_reused_fingerprint)."""
        now = utc_now_iso()
        pkg_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            prev = conn.execute(
                "SELECT id FROM context_packages WHERE project_id = ? AND fingerprint = ? LIMIT 1",
                (project_id, fingerprint),
            ).fetchone()
            reused = prev is not None
            conn.execute(
                """
                INSERT INTO context_packages (
                    id, project_id, session_id, agent_id, fingerprint,
                    task_description, status, estimated_tokens, actual_tokens, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pkg_id,
                    project_id,
                    session_id,
                    agent_id,
                    fingerprint,
                    task_description,
                    status,
                    estimated_tokens,
                    actual_tokens,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM context_packages WHERE id = ?", (pkg_id,)).fetchone()
            assert row is not None
            return dict(row), reused

    def record_handoff(
        self,
        project_id: str,
        from_session_id: str | None,
        to_session_id: str | None,
        from_agent_id: str | None,
        to_agent_id: str | None,
        checkpoint_id: str | None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        hid = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO handoffs (
                    id, project_id, from_session_id, to_session_id,
                    from_agent_id, to_agent_id, checkpoint_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (hid, project_id, from_session_id, to_session_id, from_agent_id, to_agent_id, checkpoint_id, now),
            )
            row = conn.execute("SELECT * FROM handoffs WHERE id = ?", (hid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_analytics_counts(self, project_id: str | None = None) -> dict[str, Any]:
        with self.db.read_only() as conn:
            where = "WHERE project_id = ?" if project_id else ""
            params = (project_id,) if project_id else ()
            handoffs = conn.execute(f"SELECT COUNT(*) AS cnt FROM handoffs {where}", params).fetchone()["cnt"]
            prepared = conn.execute(f"SELECT COUNT(*) AS cnt FROM context_packages {where}", params).fetchone()["cnt"]
            injected = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM context_packages {where + ' AND ' if where else 'WHERE '} status IN ('injected', 'consumed')",
                params,
            ).fetchone()["cnt"]
            distinct_fp = conn.execute(
                f"SELECT COUNT(DISTINCT fingerprint) AS cnt FROM context_packages {where}",
                params,
            ).fetchone()["cnt"]
            reuse_rate = round((prepared - distinct_fp) / prepared, 4) if prepared > 0 else 0.0
            return {
                "cross_agent_handoffs": int(handoffs),
                "context_packages_prepared": int(prepared),
                "context_packages_injected": int(injected),
                "context_reuse_rate": max(0.0, reuse_rate),
            }

    @staticmethod
    def _task_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        for k in ("related_files", "decisions_made", "checkpoint_ids"):
            d[k] = json.loads(d[k]) if d.get(k) else []
        return d
