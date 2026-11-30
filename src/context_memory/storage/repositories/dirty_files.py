"""Persistent dirty-file queue repository for filesystem watcher and sync worker."""

from __future__ import annotations

import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class DirtyFileRepository:
    """Manages coalesced dirty-file events with recovery support."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def enqueue(self, project_id: str, relative_path: str, event_type: str) -> dict[str, Any]:
        """Insert or coalesce a dirty-file event for a project."""
        now = utc_now_iso()
        dirty_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO dirty_files (id, project_id, relative_path, event_type, first_detected_at, last_detected_at, status, error)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', '')
                ON CONFLICT(project_id, relative_path) DO UPDATE SET
                    event_type = excluded.event_type,
                    last_detected_at = excluded.last_detected_at,
                    status = 'pending',
                    error = ''
                """,
                (dirty_id, project_id, relative_path, event_type, now, now),
            )
            row = conn.execute(
                "SELECT * FROM dirty_files WHERE project_id = ? AND relative_path = ?",
                (project_id, relative_path),
            ).fetchone()
            assert row is not None
            return dict(row)

    def claim_pending(self, project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Atomically claim pending dirty entries for processing."""
        with self.db.transaction() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT * FROM dirty_files
                    WHERE project_id = ? AND status = 'pending'
                    ORDER BY last_detected_at ASC
                    LIMIT ?
                    """,
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM dirty_files
                    WHERE status = 'pending'
                    ORDER BY last_detected_at ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()

            claimed = [dict(r) for r in rows]
            if claimed:
                ids = [c["id"] for c in claimed]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE dirty_files SET status = 'processing' WHERE id IN ({placeholders})",
                    ids,
                )
                for c in claimed:
                    c["status"] = "processing"
            return claimed

    def mark_completed(self, dirty_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM dirty_files WHERE id = ?", (dirty_id,))

    def mark_failed(self, dirty_id: str, error: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE dirty_files SET status = 'failed', error = ? WHERE id = ?",
                (error[:500], dirty_id),
            )

    def reset_stale_processing(self) -> int:
        """Recover entries left in 'processing' state after an unclean shutdown."""
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE dirty_files SET status = 'pending' WHERE status = 'processing'"
            )
            return cur.rowcount

    def list_pending(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT * FROM dirty_files WHERE project_id = ? AND status IN ('pending', 'processing') ORDER BY last_detected_at ASC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM dirty_files WHERE status IN ('pending', 'processing') ORDER BY last_detected_at ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def count_pending(self, project_id: str | None = None) -> int:
        with self.db.read_only() as conn:
            if project_id:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM dirty_files WHERE project_id = ? AND status IN ('pending', 'processing')",
                    (project_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM dirty_files WHERE status IN ('pending', 'processing')"
                ).fetchone()
            return int(row["cnt"]) if row else 0
