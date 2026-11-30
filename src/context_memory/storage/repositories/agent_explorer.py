"""Read-model repository for Agent & Session Explorer with batched queries and secret redaction."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from context_memory.storage.database import Database

_SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api_?key|auth|credential|private_?key|access_?key|bearer|jwt|session_?key|cookie|dsn|connection_?string)",
    re.IGNORECASE,
)
_SENSITIVE_VAL_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]+|-----BEGIN\s+[A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


def sanitize_metadata(value: Any) -> Any:
    """Recursively redact credentials, tokens, and secrets from persisted metadata."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = sanitize_metadata(v)
        return out
    if isinstance(value, list):
        return [sanitize_metadata(item) for item in value]
    if isinstance(value, str):
        if _SENSITIVE_VAL_RE.search(value):
            return "[REDACTED]"
        return value
    return value


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not raw or not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _duration_seconds(start_ts: str | None, end_ts: str | None) -> float | None:
    s = _parse_iso(start_ts)
    e = _parse_iso(end_ts)
    if s and e and e >= s:
        return round((e - s).total_seconds(), 2)
    return None


def _derive_agent_status(
    last_seen: str | None,
    active_sessions: int,
    active_tasks: int,
    paused_tasks: int,
    latest_activity: str | None,
) -> str:
    if active_sessions > 0 or active_tasks > 0:
        return "active"
    ref_dt = _parse_iso(latest_activity or last_seen)
    if ref_dt is None:
        return "unknown"
    age_hours = (datetime.now(timezone.utc) - ref_dt).total_seconds() / 3600.0
    if paused_tasks > 0 or age_hours <= 24.0:
        return "idle"
    return "inactive"


def _derive_connectivity(meta: dict[str, Any]) -> tuple[str, str]:
    """Never mark an agent online merely from its registration record."""
    if meta.get("live_connected") is True and meta.get("heartbeat_at"):
        return "reported", "Adapter reported live heartbeat"
    return "unverified", "Registration persisted; live transport connectivity not monitored"


def _normalize_task_status(raw_status: str) -> str:
    s = (raw_status or "").lower()
    if s in {"active", "running"}:
        return "running"
    if s in {"paused", "interrupted"}:
        return "interrupted"
    if s in {"pending", "completed", "failed", "cancelled"}:
        return s
    return "unknown"


class AgentExplorerRepository:
    """Batched read-model queries for agents, sessions, tasks, checkpoints, and handoffs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            agent_rows = conn.execute(
                """
                SELECT DISTINCT a.id, a.last_seen, a.capabilities, a.metadata
                FROM agents a
                LEFT JOIN sessions s ON s.agent_id = a.id
                WHERE a.project_id = ? OR s.project_id = ?
                """,
                (project_id, project_id),
            ).fetchall()
            sess_counts = {
                r["status"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM sessions WHERE project_id = ? GROUP BY status",
                    (project_id,),
                ).fetchall()
            }
            task_counts = {
                r["status"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM tasks WHERE project_id = ? GROUP BY status",
                    (project_id,),
                ).fetchall()
            }
            cp_cnt = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM task_checkpoints tc
                    JOIN sessions s ON s.id = tc.session_id
                    WHERE s.project_id = ?
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )
            handoff_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM handoffs WHERE project_id = ?",
                    (project_id,),
                ).fetchone()["cnt"]
            )
            pkg_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(actual_tokens), 0) AS actual_sum,
                       COALESCE(SUM(estimated_tokens), 0) AS est_sum,
                       COUNT(actual_tokens) AS actual_cnt
                FROM context_packages
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()

            active_by_agent = {
                r["agent_id"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT agent_id, COUNT(*) AS cnt FROM sessions WHERE project_id = ? AND status = 'active' AND agent_id IS NOT NULL GROUP BY agent_id",
                    (project_id,),
                ).fetchall()
            }
            active_tasks_by_agent = {
                r["agent_id"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT agent_id, COUNT(*) AS cnt FROM tasks WHERE project_id = ? AND status IN ('active', 'running') AND agent_id IS NOT NULL GROUP BY agent_id",
                    (project_id,),
                ).fetchall()
            }
            active_agents = sum(
                1
                for r in agent_rows
                if active_by_agent.get(r["id"], 0) > 0 or active_tasks_by_agent.get(r["id"], 0) > 0
            )
            total_sessions = sum(sess_counts.values())
            total_tasks = sum(task_counts.values())
            running_tasks = task_counts.get("active", 0) + task_counts.get("running", 0)
            completed_tasks = task_counts.get("completed", 0)

        return {
            "project_id": project_id,
            "total_agents": len(agent_rows),
            "active_agents": active_agents,
            "total_sessions": total_sessions,
            "active_sessions": sess_counts.get("active", 0),
            "completed_sessions": sess_counts.get("completed", 0),
            "total_tasks": total_tasks,
            "running_tasks": running_tasks,
            "completed_tasks": completed_tasks,
            "total_checkpoints": cp_cnt,
            "total_handoffs": handoff_cnt,
            "context_packages_count": int(pkg_row["cnt"]) if pkg_row else 0,
            "measured_tokens_total": int(pkg_row["actual_sum"]) if pkg_row and int(pkg_row["actual_cnt"]) > 0 else None,
            "estimated_tokens_total": int(pkg_row["est_sum"]) if pkg_row else 0,
        }

    def list_agents(
        self,
        project_id: str,
        *,
        search: str | None = None,
        status: str | None = None,
        adapter_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self.db.read_only() as conn:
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

            sess_stats = {
                r["agent_id"]: dict(r)
                for r in conn.execute(
                    """
                    SELECT agent_id,
                           COUNT(*) AS total_sessions,
                           SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_sessions,
                           MAX(started_at) AS latest_session_at
                    FROM sessions
                    WHERE project_id = ? AND agent_id IS NOT NULL
                    GROUP BY agent_id
                    """,
                    (project_id,),
                ).fetchall()
            }
            task_stats = {
                r["agent_id"]: dict(r)
                for r in conn.execute(
                    """
                    SELECT agent_id,
                           COUNT(*) AS total_tasks,
                           SUM(CASE WHEN status IN ('active', 'running') THEN 1 ELSE 0 END) AS active_tasks,
                           SUM(CASE WHEN status IN ('paused', 'interrupted') THEN 1 ELSE 0 END) AS paused_tasks,
                           SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_tasks,
                           MAX(updated_at) AS latest_task_at
                    FROM tasks
                    WHERE project_id = ? AND agent_id IS NOT NULL
                    GROUP BY agent_id
                    """,
                    (project_id,),
                ).fetchall()
            }

        items: list[dict[str, Any]] = []
        q = (search or "").strip().lower()
        st_filter = (status or "").strip().lower()
        ad_filter = (adapter_type or "").strip().lower()

        for r in rows:
            aid = r["id"]
            ss = sess_stats.get(aid, {})
            ts = task_stats.get(aid, {})
            active_sess = int(ss.get("active_sessions") or 0)
            active_tasks = int(ts.get("active_tasks") or 0)
            paused_tasks = int(ts.get("paused_tasks") or 0)
            completed_tasks = int(ts.get("completed_tasks") or 0)
            latest_act = max(
                [x for x in (r["last_seen"], ss.get("latest_session_at"), ts.get("latest_task_at")) if x],
                default=r["last_seen"],
            )
            meta = sanitize_metadata(_parse_json_dict(r["metadata"]))
            caps = _parse_json_dict(r["capabilities"])
            derived_status = _derive_agent_status(r["last_seen"], active_sess, active_tasks, paused_tasks, latest_act)
            connectivity, conn_note = _derive_connectivity(meta)

            if st_filter and derived_status != st_filter:
                continue
            if ad_filter and (r["adapter_type"] or "").lower() != ad_filter:
                continue
            if q:
                hay = f"{aid} {r['name']} {r['client_id']} {r['agent_type']} {r['adapter_type']}".lower()
                if q not in hay:
                    continue

            items.append(
                {
                    "id": aid,
                    "name": r["name"],
                    "client_id": r["client_id"],
                    "version": r["version"],
                    "agent_type": r["agent_type"],
                    "adapter_type": r["adapter_type"],
                    "project_id": r["project_id"],
                    "capabilities": caps,
                    "metadata": meta,
                    "registered_at": r["last_seen"],
                    "last_activity": latest_act,
                    "status": derived_status,
                    "connectivity": connectivity,
                    "connectivity_note": conn_note,
                    "active_sessions": active_sess,
                    "total_sessions": int(ss.get("total_sessions") or 0),
                    "active_tasks": active_tasks,
                    "completed_tasks": completed_tasks,
                    "total_tasks": int(ts.get("total_tasks") or 0),
                }
            )

        total = len(items)
        page = items[offset : offset + limit]
        return {"project_id": project_id, "items": page, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(page) < total}

    def get_agent_detail(self, project_id: str, agent_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT DISTINCT a.*
                FROM agents a
                LEFT JOIN sessions s ON s.agent_id = a.id
                WHERE a.id = ? AND (a.project_id = ? OR s.project_id = ?)
                LIMIT 1
                """,
                (agent_id, project_id, project_id),
            ).fetchone()
            if not row:
                return None

            sessions = conn.execute(
                "SELECT * FROM sessions WHERE project_id = ? AND agent_id = ? ORDER BY started_at DESC LIMIT 20",
                (project_id, agent_id),
            ).fetchall()
            tasks = conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? AND agent_id = ? ORDER BY updated_at DESC LIMIT 50",
                (project_id, agent_id),
            ).fetchall()
            checkpoints = conn.execute(
                """
                SELECT tc.*
                FROM task_checkpoints tc
                JOIN sessions s ON s.id = tc.session_id
                WHERE s.project_id = ? AND (tc.agent_id = ? OR s.agent_id = ?)
                ORDER BY tc.created_at DESC
                LIMIT 20
                """,
                (project_id, agent_id, agent_id),
            ).fetchall()
            handoffs = conn.execute(
                """
                SELECT * FROM handoffs
                WHERE project_id = ? AND (from_agent_id = ? OR to_agent_id = ?)
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (project_id, agent_id, agent_id),
            ).fetchall()
            pkg_stats = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(actual_tokens), 0) AS actual_sum,
                       COALESCE(SUM(estimated_tokens), 0) AS est_sum,
                       COUNT(actual_tokens) AS actual_cnt
                FROM context_packages
                WHERE project_id = ? AND agent_id = ?
                """,
                (project_id, agent_id),
            ).fetchone()

        sess_list = [self._format_session_row(dict(s)) for s in sessions]
        task_list = [self._format_task_row(dict(t)) for t in tasks]
        active_sess = sum(1 for s in sess_list if s["status"] == "active")
        active_tasks = sum(1 for t in task_list if t["status_normalized"] == "running")
        paused_tasks = sum(1 for t in task_list if t["status_normalized"] == "interrupted")
        completed_tasks = sum(1 for t in task_list if t["status_normalized"] == "completed")
        failed_tasks = sum(1 for t in task_list if t["status_normalized"] == "failed")
        cancelled_tasks = sum(1 for t in task_list if t["status_normalized"] == "cancelled")

        task_durations = [
            d for t in task_list if (d := _duration_seconds(t["started_at"], t["completed_at"])) is not None
        ]
        sess_durations = [
            d for s in sess_list if (d := _duration_seconds(s["started_at"], s["ended_at"])) is not None
        ]
        latest_act = max(
            [x for x in [row["last_seen"], *(s["started_at"] for s in sess_list), *(t["updated_at"] for t in task_list)] if x],
            default=row["last_seen"],
        )
        meta = sanitize_metadata(_parse_json_dict(row["metadata"]))
        caps = _parse_json_dict(row["capabilities"])
        derived_status = _derive_agent_status(row["last_seen"], active_sess, active_tasks, paused_tasks, latest_act)
        connectivity, conn_note = _derive_connectivity(meta)

        return {
            "agent": {
                "id": row["id"],
                "name": row["name"],
                "client_id": row["client_id"],
                "version": row["version"],
                "agent_type": row["agent_type"],
                "adapter_type": row["adapter_type"],
                "project_id": row["project_id"],
                "capabilities": caps,
                "metadata": meta,
                "registered_at": row["last_seen"],
                "last_activity": latest_act,
                "status": derived_status,
                "connectivity": connectivity,
                "connectivity_note": conn_note,
                "active_sessions": active_sess,
                "total_sessions": len(sess_list),
                "active_tasks": active_tasks,
                "completed_tasks": completed_tasks,
                "total_tasks": len(task_list),
            },
            "recent_sessions": sess_list,
            "current_tasks": [t for t in task_list if t["status_normalized"] in {"running", "pending", "interrupted"}],
            "completed_tasks": [t for t in task_list if t["status_normalized"] == "completed"],
            "cancelled_tasks": [t for t in task_list if t["status_normalized"] == "cancelled"],
            "recent_checkpoints": [self._format_checkpoint_row(dict(c)) for c in checkpoints],
            "handoff_history": [dict(h) for h in handoffs],
            "performance": {
                "tasks_completed": completed_tasks,
                "tasks_failed": failed_tasks,
                "avg_task_duration_seconds": round(sum(task_durations) / len(task_durations), 2) if task_durations else None,
                "avg_session_duration_seconds": round(sum(sess_durations) / len(sess_durations), 2) if sess_durations else None,
                "checkpoint_count": len(checkpoints),
                "context_preparations_count": int(pkg_stats["cnt"]) if pkg_stats else 0,
                "measured_tokens_total": int(pkg_stats["actual_sum"]) if pkg_stats and int(pkg_stats["actual_cnt"]) > 0 else None,
                "estimated_tokens_total": int(pkg_stats["est_sum"]) if pkg_stats else 0,
            },
        }

    def list_sessions(
        self,
        project_id: str,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT s.*, a.name AS agent_name, a.adapter_type AS agent_adapter
                FROM sessions s
                LEFT JOIN agents a ON a.id = s.agent_id
                WHERE s.project_id = ?
                ORDER BY s.started_at DESC
                """,
                (project_id,),
            ).fetchall()

            task_counts = {
                r["session_id"]: {"cnt": int(r["cnt"]), "last_at": r["last_at"]}
                for r in conn.execute(
                    "SELECT session_id, COUNT(*) AS cnt, MAX(updated_at) AS last_at FROM tasks WHERE project_id = ? AND session_id IS NOT NULL GROUP BY session_id",
                    (project_id,),
                ).fetchall()
            }
            cp_counts = {
                r["session_id"]: {"cnt": int(r["cnt"]), "last_at": r["last_at"]}
                for r in conn.execute(
                    """
                    SELECT tc.session_id, COUNT(*) AS cnt, MAX(tc.created_at) AS last_at
                    FROM task_checkpoints tc
                    JOIN sessions s ON s.id = tc.session_id
                    WHERE s.project_id = ?
                    GROUP BY tc.session_id
                    """,
                    (project_id,),
                ).fetchall()
            }
            ho_counts: dict[str, int] = {}
            for r in conn.execute(
                "SELECT from_session_id, to_session_id FROM handoffs WHERE project_id = ?",
                (project_id,),
            ).fetchall():
                if r["from_session_id"]:
                    ho_counts[r["from_session_id"]] = ho_counts.get(r["from_session_id"], 0) + 1
                if r["to_session_id"] and r["to_session_id"] != r["from_session_id"]:
                    ho_counts[r["to_session_id"]] = ho_counts.get(r["to_session_id"], 0) + 1
            restored_ids = {
                r["entity_id"]
                for r in conn.execute(
                    "SELECT DISTINCT entity_id FROM timeline_events WHERE project_id = ? AND event_type = 'session_restored'",
                    (project_id,),
                ).fetchall()
            }

        items: list[dict[str, Any]] = []
        q = (search or "").strip().lower()
        st_filter = (status or "").strip().lower()

        for r in rows:
            sid = r["id"]
            if agent_id and r["agent_id"] != agent_id:
                continue
            tc_info = task_counts.get(sid, {})
            cp_info = cp_counts.get(sid, {})
            is_restored = sid in restored_ids or (r["status"] or "").lower() == "restored"
            eff_status = self._effective_session_status(r["status"], is_restored)
            if st_filter and eff_status != st_filter:
                continue
            if q:
                hay = f"{sid} {r['task_title']} {r['agent_name'] or ''} {r['agent_id'] or ''}".lower()
                if q not in hay:
                    continue
            last_act = max(
                [x for x in (r["ended_at"], r["started_at"], tc_info.get("last_at"), cp_info.get("last_at")) if x],
                default=r["started_at"],
            )
            items.append(
                {
                    "id": sid,
                    "project_id": r["project_id"],
                    "agent_id": r["agent_id"],
                    "agent_name": r["agent_name"] or "Unknown Agent",
                    "agent_adapter": r["agent_adapter"] or "",
                    "task_title": r["task_title"],
                    "status": eff_status,
                    "raw_status": r["status"],
                    "restored": is_restored,
                    "started_at": r["started_at"],
                    "last_activity": last_act,
                    "ended_at": r["ended_at"],
                    "task_count": int(tc_info.get("cnt") or 0),
                    "checkpoint_count": int(cp_info.get("cnt") or 0),
                    "handoff_count": ho_counts.get(sid, 0),
                }
            )

        total = len(items)
        page = items[offset : offset + limit]
        return {"project_id": project_id, "items": page, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(page) < total}

    def get_session_detail(self, project_id: str, session_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT s.*, a.name AS agent_name, a.adapter_type AS agent_adapter, a.client_id AS agent_client_id
                FROM sessions s
                LEFT JOIN agents a ON a.id = s.agent_id
                WHERE s.id = ? AND s.project_id = ?
                """,
                (session_id, project_id),
            ).fetchone()
            if not row:
                return None
            tasks = conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? AND session_id = ? ORDER BY updated_at DESC",
                (project_id, session_id),
            ).fetchall()
            checkpoints = conn.execute(
                "SELECT * FROM task_checkpoints WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
            handoffs = conn.execute(
                "SELECT * FROM handoffs WHERE project_id = ? AND (from_session_id = ? OR to_session_id = ?) ORDER BY created_at DESC",
                (project_id, session_id, session_id),
            ).fetchall()
            pkgs = conn.execute(
                "SELECT * FROM context_packages WHERE project_id = ? AND session_id = ? ORDER BY created_at DESC",
                (project_id, session_id),
            ).fetchall()
            restored_row = conn.execute(
                "SELECT created_at, title FROM timeline_events WHERE project_id = ? AND event_type = 'session_restored' AND entity_id = ? ORDER BY created_at DESC LIMIT 1",
                (project_id, session_id),
            ).fetchone()

        is_restored = restored_row is not None or (row["status"] or "").lower() == "restored"
        eff_status = self._effective_session_status(row["status"], is_restored)
        cp_list = [self._format_checkpoint_row(dict(c)) for c in checkpoints]
        pkg_list = [dict(p) for p in pkgs]

        return {
            "session": {
                "id": row["id"],
                "project_id": row["project_id"],
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"] or "Unknown Agent",
                "agent_adapter": row["agent_adapter"] or "",
                "task_title": row["task_title"],
                "status": eff_status,
                "raw_status": row["status"],
                "restored": is_restored,
                "started_at": row["started_at"],
                "ended_at": row["ended_at"],
                "duration_seconds": _duration_seconds(row["started_at"], row["ended_at"]),
            },
            "tasks": [self._format_task_row(dict(t)) for t in tasks],
            "checkpoints": cp_list,
            "handoffs": [dict(h) for h in handoffs],
            "context_state": {
                "last_checkpoint": cp_list[0] if cp_list else None,
                "context_packages": pkg_list,
                "latest_fingerprint": pkg_list[0]["fingerprint"] if pkg_list else None,
                "restoration_status": "restored" if is_restored else "not_restored",
                "restored_at": restored_row["created_at"] if restored_row else None,
            },
        }

    def list_session_checkpoints(self, project_id: str, session_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            srow = conn.execute("SELECT id FROM sessions WHERE id = ? AND project_id = ?", (session_id, project_id)).fetchone()
            if not srow:
                return None
            handoff_cp_ids = {
                r["checkpoint_id"]
                for r in conn.execute("SELECT DISTINCT checkpoint_id FROM handoffs WHERE project_id = ? AND checkpoint_id IS NOT NULL", (project_id,)).fetchall()
            }
            pkg_by_sess = conn.execute(
                "SELECT id, fingerprint, status, estimated_tokens, actual_tokens FROM context_packages WHERE project_id = ? AND session_id = ? ORDER BY created_at DESC LIMIT 1",
                (project_id, session_id),
            ).fetchone()
            rows = conn.execute(
                "SELECT * FROM task_checkpoints WHERE session_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (session_id, limit, offset),
            ).fetchall()
            total = int(conn.execute("SELECT COUNT(*) AS cnt FROM task_checkpoints WHERE session_id = ?", (session_id,)).fetchone()["cnt"])

        items = [
            self._format_checkpoint_row(dict(r), handoff_cp_ids=handoff_cp_ids, context_pkg=dict(pkg_by_sess) if pkg_by_sess else None)
            for r in rows
        ]
        return {"project_id": project_id, "session_id": session_id, "items": items, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(items) < total}

    def list_tasks(
        self,
        project_id: str,
        *,
        status: str | None = None,
        agent_id: str | None = None,
        session_id: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT t.*, a.name AS agent_name, s.task_title AS session_title
                FROM tasks t
                LEFT JOIN agents a ON a.id = t.agent_id
                LEFT JOIN sessions s ON s.id = t.session_id
                WHERE t.project_id = ?
                ORDER BY t.updated_at DESC
                """,
                (project_id,),
            ).fetchall()

        items: list[dict[str, Any]] = []
        q = (search or "").strip().lower()
        st_filter = (status or "").strip().lower()
        for r in rows:
            if agent_id and r["agent_id"] != agent_id:
                continue
            if session_id and r["session_id"] != session_id:
                continue
            item = self._format_task_row(dict(r))
            if st_filter and st_filter != "all" and item["status_normalized"] != st_filter and item["status"].lower() != st_filter:
                continue
            if q:
                hay = f"{item['id']} {item['description']} {item['agent_name']} {item['session_title'] or ''}".lower()
                if q not in hay:
                    continue
            items.append(item)

        total = len(items)
        page = items[offset : offset + limit]
        return {"project_id": project_id, "items": page, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(page) < total}

    def get_task_detail(self, project_id: str, task_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT t.*, a.name AS agent_name, s.task_title AS session_title, s.status AS session_status
                FROM tasks t
                LEFT JOIN agents a ON a.id = t.agent_id
                LEFT JOIN sessions s ON s.id = t.session_id
                WHERE t.id = ? AND t.project_id = ?
                """,
                (task_id, project_id),
            ).fetchone()
            if not row:
                return None
            cps = conn.execute(
                """
                SELECT tc.*
                FROM task_checkpoints tc
                JOIN sessions s ON s.id = tc.session_id
                WHERE s.project_id = ? AND (tc.task_id = ? OR tc.session_id = ?)
                ORDER BY tc.created_at DESC
                """,
                (project_id, task_id, row["session_id"] or ""),
            ).fetchall()
        task = self._format_task_row(dict(row))
        task["session_status"] = row["session_status"]
        return {
            "task": task,
            "checkpoints": [self._format_checkpoint_row(dict(c)) for c in cps],
        }

    def list_task_checkpoints(self, project_id: str, task_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            trow = conn.execute("SELECT id, session_id FROM tasks WHERE id = ? AND project_id = ?", (task_id, project_id)).fetchone()
            if not trow:
                return None
            handoff_cp_ids = {
                r["checkpoint_id"]
                for r in conn.execute("SELECT DISTINCT checkpoint_id FROM handoffs WHERE project_id = ? AND checkpoint_id IS NOT NULL", (project_id,)).fetchall()
            }
            rows = conn.execute(
                """
                SELECT tc.*
                FROM task_checkpoints tc
                JOIN sessions s ON s.id = tc.session_id
                WHERE s.project_id = ? AND tc.task_id = ?
                ORDER BY tc.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (project_id, task_id, limit, offset),
            ).fetchall()
            total = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM task_checkpoints tc
                    JOIN sessions s ON s.id = tc.session_id
                    WHERE s.project_id = ? AND tc.task_id = ?
                    """,
                    (project_id, task_id),
                ).fetchone()["cnt"]
            )
        items = [self._format_checkpoint_row(dict(r), handoff_cp_ids=handoff_cp_ids) for r in rows]
        return {"project_id": project_id, "task_id": task_id, "items": items, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(items) < total}

    def list_handoffs(
        self,
        project_id: str,
        *,
        status: str | None = None,
        agent_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT h.*,
                       fa.name AS from_agent_name,
                       ta.name AS to_agent_name,
                       fs.task_title AS from_session_title,
                       ts.task_title AS to_session_title,
                       ts.status AS to_session_status,
                       tc.summary AS checkpoint_summary,
                       tc.task_id AS checkpoint_task_id,
                       cp.id AS context_package_id,
                       cp.fingerprint AS context_fingerprint
                FROM handoffs h
                LEFT JOIN agents fa ON fa.id = h.from_agent_id
                LEFT JOIN agents ta ON ta.id = h.to_agent_id
                LEFT JOIN sessions fs ON fs.id = h.from_session_id
                LEFT JOIN sessions ts ON ts.id = h.to_session_id
                LEFT JOIN task_checkpoints tc ON tc.id = h.checkpoint_id
                LEFT JOIN context_packages cp ON cp.session_id = h.to_session_id
                WHERE h.project_id = ?
                ORDER BY h.created_at DESC
                """,
                (project_id,),
            ).fetchall()
            restored_sessions = {
                r["entity_id"]
                for r in conn.execute(
                    "SELECT DISTINCT entity_id FROM timeline_events WHERE project_id = ? AND event_type = 'session_restored'",
                    (project_id,),
                ).fetchall()
            }

        seen_ids: set[str] = set()
        items: list[dict[str, Any]] = []
        st_filter = (status or "").strip().lower()
        for r in rows:
            hid = r["id"]
            if hid in seen_ids:
                continue
            seen_ids.add(hid)
            if agent_id and r["from_agent_id"] != agent_id and r["to_agent_id"] != agent_id:
                continue
            h_status = self._derive_handoff_status(r, restored_sessions)
            if st_filter and h_status != st_filter:
                continue
            items.append(
                {
                    "id": hid,
                    "project_id": r["project_id"],
                    "from_agent_id": r["from_agent_id"],
                    "from_agent_name": r["from_agent_name"] or ("Unknown Agent" if r["from_agent_id"] else None),
                    "to_agent_id": r["to_agent_id"],
                    "to_agent_name": r["to_agent_name"] or ("Unknown Agent" if r["to_agent_id"] else None),
                    "from_session_id": r["from_session_id"],
                    "from_session_title": r["from_session_title"],
                    "to_session_id": r["to_session_id"],
                    "to_session_title": r["to_session_title"],
                    "checkpoint_id": r["checkpoint_id"],
                    "task_id": r["checkpoint_task_id"],
                    "status": h_status,
                    "context_package_id": r["context_package_id"],
                    "context_fingerprint": r["context_fingerprint"],
                    "transferred_summary": r["checkpoint_summary"] or "",
                    "created_at": r["created_at"],
                }
            )

        total = len(items)
        page = items[offset : offset + limit]
        return {"project_id": project_id, "items": page, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(page) < total}

    def get_handoff_detail(self, project_id: str, handoff_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            r = conn.execute(
                """
                SELECT h.*,
                       fa.name AS from_agent_name,
                       ta.name AS to_agent_name,
                       fs.task_title AS from_session_title,
                       ts.task_title AS to_session_title,
                       ts.status AS to_session_status
                FROM handoffs h
                LEFT JOIN agents fa ON fa.id = h.from_agent_id
                LEFT JOIN agents ta ON ta.id = h.to_agent_id
                LEFT JOIN sessions fs ON fs.id = h.from_session_id
                LEFT JOIN sessions ts ON ts.id = h.to_session_id
                WHERE h.id = ? AND h.project_id = ?
                """,
                (handoff_id, project_id),
            ).fetchone()
            if not r:
                return None
            cp_row = conn.execute("SELECT * FROM task_checkpoints WHERE id = ?", (r["checkpoint_id"],)).fetchone() if r["checkpoint_id"] else None
            pkg_row = conn.execute(
                "SELECT * FROM context_packages WHERE project_id = ? AND session_id IN (?, ?) ORDER BY created_at DESC LIMIT 1",
                (project_id, r["to_session_id"] or "", r["from_session_id"] or ""),
            ).fetchone()
            restored_sessions = {
                x["entity_id"]
                for x in conn.execute(
                    "SELECT DISTINCT entity_id FROM timeline_events WHERE project_id = ? AND event_type = 'session_restored'",
                    (project_id,),
                ).fetchall()
            }

        cp = self._format_checkpoint_row(dict(cp_row), handoff_cp_ids={r["checkpoint_id"]} if r["checkpoint_id"] else set()) if cp_row else None
        return {
            "id": r["id"],
            "project_id": r["project_id"],
            "from_agent_id": r["from_agent_id"],
            "from_agent_name": r["from_agent_name"] or ("Unknown Agent" if r["from_agent_id"] else None),
            "to_agent_id": r["to_agent_id"],
            "to_agent_name": r["to_agent_name"] or ("Unknown Agent" if r["to_agent_id"] else None),
            "from_session_id": r["from_session_id"],
            "from_session_title": r["from_session_title"],
            "to_session_id": r["to_session_id"],
            "to_session_title": r["to_session_title"],
            "checkpoint_id": r["checkpoint_id"],
            "task_id": cp.get("task_id") if cp else None,
            "status": self._derive_handoff_status(r, restored_sessions),
            "context_package": dict(pkg_row) if pkg_row else None,
            "checkpoint": cp,
            "created_at": r["created_at"],
        }

    @staticmethod
    def _effective_session_status(raw_status: str | None, is_restored: bool) -> str:
        st = (raw_status or "").lower()
        if st == "completed":
            return "completed"
        if is_restored:
            return "restored"
        if st in {"active", "interrupted"}:
            return st
        return "unknown"

    @staticmethod
    def _derive_handoff_status(row: Any, restored_sessions: set[str]) -> str:
        to_sid = row["to_session_id"]
        if to_sid and (to_sid in restored_sessions or (row["to_session_status"] or "").lower() == "restored"):
            return "restored"
        if to_sid and not row["to_session_title"]:
            return "failed"
        if not to_sid or not row["to_agent_id"]:
            return "pending"
        return "accepted"

    @staticmethod
    def _format_session_row(d: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": d["id"],
            "project_id": d["project_id"],
            "agent_id": d.get("agent_id"),
            "task_title": d.get("task_title", ""),
            "status": d.get("status", "unknown"),
            "started_at": d.get("started_at"),
            "ended_at": d.get("ended_at"),
            "duration_seconds": _duration_seconds(d.get("started_at"), d.get("ended_at")),
        }

    @staticmethod
    def _format_task_row(d: dict[str, Any]) -> dict[str, Any]:
        cps = _parse_json_list(d.get("checkpoint_ids"))
        return {
            "id": d["id"],
            "project_id": d["project_id"],
            "agent_id": d.get("agent_id"),
            "agent_name": d.get("agent_name") or ("Unknown Agent" if d.get("agent_id") else "Unassigned"),
            "session_id": d.get("session_id"),
            "session_title": d.get("session_title") or "",
            "description": d.get("description", ""),
            "status": d.get("status", "unknown"),
            "status_normalized": _normalize_task_status(d.get("status", "")),
            "started_at": d.get("started_at"),
            "updated_at": d.get("updated_at"),
            "completed_at": d.get("completed_at"),
            "related_files": _parse_json_list(d.get("related_files")),
            "decisions_made": _parse_json_list(d.get("decisions_made")),
            "checkpoint_ids": cps,
            "checkpoint_count": len(cps),
        }

    @staticmethod
    def _format_checkpoint_row(
        d: dict[str, Any],
        *,
        handoff_cp_ids: set[str] | None = None,
        context_pkg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cp_id = d["id"]
        cp_status = (d.get("checkpoint_status") or "paused").lower()
        if handoff_cp_ids and cp_id in handoff_cp_ids:
            cp_type = "handoff"
        elif cp_status in {"restored", "session_restored"}:
            cp_type = "session_restoration"
        else:
            cp_type = "task_progress"

        impl_state = sanitize_metadata(d.get("implementation_state") or "")
        return {
            "id": cp_id,
            "session_id": d.get("session_id"),
            "task_id": d.get("task_id"),
            "agent_id": d.get("agent_id"),
            "summary": sanitize_metadata(d.get("summary") or ""),
            "task_objective": sanitize_metadata(d.get("task_objective") or ""),
            "checkpoint_type": cp_type,
            "checkpoint_status": cp_status,
            "implementation_state": impl_state,
            "completed_work": sanitize_metadata(_parse_json_list(d.get("completed_work"))),
            "pending_work": sanitize_metadata(_parse_json_list(d.get("pending_work"))),
            "modified_files": _parse_json_list(d.get("modified_files")),
            "important_decisions": sanitize_metadata(_parse_json_list(d.get("important_decisions"))),
            "problems_encountered": sanitize_metadata(_parse_json_list(d.get("problems_encountered"))),
            "unresolved_issues": sanitize_metadata(_parse_json_list(d.get("unresolved_issues"))),
            "next_actions": sanitize_metadata(_parse_json_list(d.get("next_actions"))),
            "source_references": sanitize_metadata(_parse_json_list(d.get("source_references"))),
            "file_hashes": _parse_json_dict(d.get("file_hashes")),
            "context_package": context_pkg,
            "created_at": d.get("created_at"),
        }
