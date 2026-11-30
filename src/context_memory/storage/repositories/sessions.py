"""Session, agent registration, and structured checkpoint repository."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class SessionRepository:
    """Manages persistent agent registrations, sessions, and structured task checkpoints."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert_agent(
        self,
        name: str,
        client_id: str,
        version: str = "1.0",
        agent_type: str = "generic",
        adapter_type: str = "generic_mcp",
        project_id: str | None = None,
        capabilities: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Idempotently register or update an agent by client_id."""
        now = utc_now_iso()
        caps_json = json.dumps(capabilities or {})
        meta_json = json.dumps(metadata or {})
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM agents WHERE client_id = ?", (client_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE agents
                    SET name = ?, version = ?, agent_type = ?, adapter_type = ?,
                        project_id = COALESCE(?, project_id),
                        capabilities = ?, metadata = ?, last_seen = ?
                    WHERE id = ?
                    """,
                    (
                        name,
                        version,
                        agent_type,
                        adapter_type,
                        project_id,
                        caps_json,
                        meta_json,
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM agents WHERE id = ?", (existing["id"],)).fetchone()
                return self._agent_to_dict(row)
            agent_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO agents (
                    id, name, client_id, version, agent_type, adapter_type,
                    project_id, capabilities, metadata, last_seen
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    agent_id,
                    name,
                    client_id,
                    version,
                    agent_type,
                    adapter_type,
                    project_id,
                    caps_json,
                    meta_json,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            assert row is not None
            return self._agent_to_dict(row)

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            return self._agent_to_dict(row) if row else None

    def get_agent_by_client(self, client_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM agents WHERE client_id = ?", (client_id,)).fetchone()
            return self._agent_to_dict(row) if row else None

    def list_agents(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT DISTINCT a.*
                    FROM agents a
                    LEFT JOIN sessions s ON s.agent_id = a.id
                    WHERE a.project_id = ? OR s.project_id = ?
                    ORDER BY a.last_seen DESC
                    """,
                    (project_id, project_id),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM agents ORDER BY last_seen DESC").fetchall()
            return [self._agent_to_dict(r) for r in rows]

    def create_session(self, project_id: str, task_title: str, agent_id: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        session_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sessions (id, project_id, agent_id, task_title, status, started_at)
                VALUES (?, ?, ?, ?, 'active', ?)
                """,
                (session_id, project_id, agent_id, task_title, now),
            )
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            assert row is not None
            return dict(row)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None

    def get_latest_session(self, project_id: str, agent_id: str | None = None) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            if agent_id:
                row = conn.execute(
                    "SELECT * FROM sessions WHERE project_id = ? AND agent_id = ? ORDER BY started_at DESC LIMIT 1",
                    (project_id, agent_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM sessions WHERE project_id = ? ORDER BY started_at DESC LIMIT 1",
                    (project_id,),
                ).fetchone()
            return dict(row) if row else None

    def list_sessions(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE project_id = ? ORDER BY started_at DESC",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def count_active_sessions(self, project_id: str | None = None) -> int:
        with self.db.read_only() as conn:
            if project_id:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM sessions WHERE project_id = ? AND status = 'active'",
                    (project_id,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM sessions WHERE status = 'active'").fetchone()
            return int(row["cnt"]) if row else 0

    def add_checkpoint(
        self,
        session_id: str,
        summary: str,
        completed_work: list[str] | None = None,
        pending_work: list[str] | None = None,
        modified_files: list[str] | None = None,
        important_decisions: list[str] | None = None,
        task_id: str | None = None,
        agent_id: str | None = None,
        task_objective: str = "",
        checkpoint_status: str = "paused",
        implementation_state: str = "",
        problems_encountered: list[str] | None = None,
        unresolved_issues: list[str] | None = None,
        next_actions: list[str] | None = None,
        source_references: list[dict[str, Any]] | None = None,
        file_hashes: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            srow = conn.execute("SELECT project_id, agent_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not srow:
                return None
            checkpoint_id = str(uuid.uuid4())
            resolved_agent = agent_id or srow["agent_id"]
            conn.execute(
                """
                INSERT INTO task_checkpoints (
                    id, session_id, summary, completed_work, pending_work,
                    modified_files, important_decisions, task_id, agent_id,
                    task_objective, checkpoint_status, implementation_state,
                    problems_encountered, unresolved_issues, next_actions,
                    source_references, file_hashes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    session_id,
                    summary,
                    json.dumps(completed_work or []),
                    json.dumps(pending_work or []),
                    json.dumps(modified_files or []),
                    json.dumps(important_decisions or []),
                    task_id,
                    resolved_agent,
                    task_objective,
                    checkpoint_status,
                    implementation_state,
                    json.dumps(problems_encountered or []),
                    json.dumps(unresolved_issues or []),
                    json.dumps(next_actions or []),
                    json.dumps(source_references or []),
                    json.dumps(file_hashes or {}),
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO checkpoints_fts (checkpoint_id, project_id, summary) VALUES (?, ?, ?)",
                (checkpoint_id, srow["project_id"], summary),
            )
            row = conn.execute("SELECT * FROM task_checkpoints WHERE id = ?", (checkpoint_id,)).fetchone()
            assert row is not None
            return self._checkpoint_to_dict(row)

    def get_checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT * FROM task_checkpoints WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
            return [self._checkpoint_to_dict(r) for r in rows]

    def get_latest_project_checkpoint(self, project_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT tc.*
                FROM task_checkpoints tc
                JOIN sessions s ON s.id = tc.session_id
                WHERE s.project_id = ?
                ORDER BY tc.created_at DESC
                LIMIT 1
                """,
                (project_id,),
            ).fetchone()
            return self._checkpoint_to_dict(row) if row else None

    def count_checkpoints(self, project_id: str | None = None) -> int:
        with self.db.read_only() as conn:
            if project_id:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM task_checkpoints tc
                    JOIN sessions s ON s.id = tc.session_id
                    WHERE s.project_id = ?
                    """,
                    (project_id,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM task_checkpoints").fetchone()
            return int(row["cnt"]) if row else 0

    def complete_session(self, session_id: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE sessions SET status = 'completed', ended_at = ? WHERE id = ?",
                (now, session_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_session(session_id)

    @staticmethod
    def _agent_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["capabilities"] = json.loads(d["capabilities"]) if d.get("capabilities") else {}
        d["metadata"] = json.loads(d["metadata"]) if d.get("metadata") else {}
        return d

    @staticmethod
    def _checkpoint_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        for key in (
            "completed_work",
            "pending_work",
            "modified_files",
            "important_decisions",
            "problems_encountered",
            "unresolved_issues",
            "next_actions",
            "source_references",
        ):
            d[key] = json.loads(d[key]) if d.get(key) else []
        d["file_hashes"] = json.loads(d["file_hashes"]) if d.get("file_hashes") else {}
        return d
