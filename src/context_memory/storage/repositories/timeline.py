"""Read-model normalization repository for unified Milestone 7.5 Timeline Explorer."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from context_memory.storage.database import Database

VALID_TIMELINE_CATEGORIES = (
    "files",
    "knowledge",
    "decisions",
    "agents",
    "tasks",
    "sessions",
    "dependencies",
    "warnings",
    "synchronization",
)


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _classify_timeline_event(event_type: str) -> tuple[str, str, str]:
    """Map timeline_events.event_type -> (category, source_subsystem, provenance_origin)."""
    et = (event_type or "").lower()
    if any(k in et for k in ("sync", "index", "reconcil")):
        return "synchronization", "indexer", "system_generated"
    if any(k in et for k in ("dep", "graph", "import")):
        return "dependencies", "dependency_analyzer", "system_generated"
    if any(k in et for k in ("warn", "conflict", "drift")):
        return "warnings", "consistency_engine", "system_generated"
    if any(k in et for k in ("decision",)):
        return "decisions", "decision_engine", "agent_reported"
    if any(k in et for k in ("mem", "know", "extract", "stale")):
        return "knowledge", "knowledge_engine", "system_generated"
    if any(k in et for k in ("task",)):
        return "tasks", "task_manager", "agent_reported"
    if any(k in et for k in ("session", "checkpoint", "handoff")):
        return "sessions", "session_manager", "agent_reported"
    if any(k in et for k in ("agent",)):
        return "agents", "agent_runtime", "agent_reported"
    if any(k in et for k in ("file", "edit", "delete", "create", "modif")):
        return "files", "filesystem_watcher", "filesystem_observed"
    return "synchronization", "system", "system_generated"


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    src = row["src_table"]
    raw_id = row["raw_id"]
    event_id = f"{src}:{raw_id}"

    if src == "timeline_events":
        cat, subsys, origin = _classify_timeline_event(row["event_type"])
        details = _parse_json(row.get("meta_json"), {})
        if isinstance(details, dict) and details.get("origin"):
            origin = str(details["origin"])
        desc = details.get("description") if isinstance(details, dict) and details.get("description") else (
            f"Path: {row['relative_path']}" if row.get("relative_path") else row["title"]
        )
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": row["event_type"],
            "category": cat,
            "title": row["title"],
            "description": str(desc),
            "timestamp": row["ts"],
            "source_subsystem": subsys,
            "provenance_origin": origin,
            "entity_type": "file" if row.get("relative_path") else (cat.rstrip("s") or "project"),
            "entity_id": row.get("entity_id") or "",
            "relative_path": row.get("relative_path") or "",
            "agent_id": row.get("agent_id"),
            "severity": row.get("severity") or "info",
            "metadata": details if isinstance(details, dict) else {},
        }

    if src == "change_events":
        ctype = row["event_type"]
        added = _parse_json(row.get("extra_a"), [])
        removed = _parse_json(row.get("extra_b"), [])
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": f"file_{ctype}",
            "category": "files",
            "title": f"File {ctype}: {row['relative_path']}",
            "description": f"Filesystem change ({ctype}) detected on {row['relative_path']} (+{len(added)}/-{len(removed)} symbols)",
            "timestamp": row["ts"],
            "source_subsystem": "filesystem_watcher",
            "provenance_origin": "filesystem_observed",
            "entity_type": "file",
            "entity_id": row.get("entity_id") or "",
            "relative_path": row.get("relative_path") or "",
            "agent_id": None,
            "severity": "warning" if ctype == "deleted" else "info",
            "metadata": {
                "change_type": ctype,
                "old_hash": row.get("extra_c") or "",
                "new_hash": row.get("extra_d") or "",
                "added_symbols": added,
                "removed_symbols": removed,
            },
        }

    if src == "decision_history":
        from_s = row.get("extra_a") or ""
        to_s = row["event_type"]
        reason = row.get("extra_b") or ""
        rel_id = row.get("extra_c") or ""
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": "decision_transition",
            "category": "decisions",
            "title": f"Decision {from_s + ' → ' if from_s else ''}{to_s}: {row['title']}",
            "description": reason or f"Decision lifecycle transitioned to {to_s}",
            "timestamp": row["ts"],
            "source_subsystem": "decision_engine",
            "provenance_origin": "user_initiated",
            "entity_type": "decision",
            "entity_id": row.get("entity_id") or "",
            "relative_path": "",
            "agent_id": None,
            "severity": "warning" if to_s == "conflicting" else "info",
            "metadata": {"from_status": from_s, "to_status": to_s, "reason": reason, "related_decision_id": rel_id},
        }

    if src == "consistency_warnings":
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": row["event_type"],
            "category": "warnings",
            "title": f"Warning ({row['severity']}): {row['event_type']}",
            "description": row["title"],
            "timestamp": row["ts"],
            "source_subsystem": "consistency_engine",
            "provenance_origin": "system_generated",
            "entity_type": "warning",
            "entity_id": raw_id,
            "relative_path": "",
            "agent_id": None,
            "severity": row.get("severity") or "medium",
            "metadata": {"status": row.get("extra_a") or "open", "evidence": row.get("extra_b") or ""},
        }

    if src == "tasks":
        st = row.get("extra_a") or "pending"
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": f"task_{st}",
            "category": "tasks",
            "title": f"Task ({st}): {row['title']}",
            "description": row["title"],
            "timestamp": row["ts"],
            "source_subsystem": "task_manager",
            "provenance_origin": "agent_reported",
            "entity_type": "task",
            "entity_id": raw_id,
            "relative_path": "",
            "agent_id": row.get("agent_id"),
            "severity": "info",
            "metadata": {"status": st, "session_id": row.get("extra_b") or ""},
        }

    if src == "sessions":
        st = row.get("extra_a") or "active"
        return {
            "event_id": event_id,
            "project_id": row["project_id"],
            "event_type": f"session_{st}",
            "category": "sessions",
            "title": f"Session ({st}): {row['title']}",
            "description": f"Agent session '{row['title']}' ({st})",
            "timestamp": row["ts"],
            "source_subsystem": "session_manager",
            "provenance_origin": "agent_reported",
            "entity_type": "session",
            "entity_id": raw_id,
            "relative_path": "",
            "agent_id": row.get("agent_id"),
            "severity": "info",
            "metadata": {"status": st},
        }

    # memories (explicit/extracted creation or update)
    st_type = row.get("extra_a") or "agent"
    is_ext = st_type == "extracted"
    return {
        "event_id": event_id,
        "project_id": row["project_id"],
        "event_type": "knowledge_extracted" if is_ext else "memory_saved",
        "category": "knowledge",
        "title": f"{'Extracted' if is_ext else 'Memory'}: {row['title']}",
        "description": f"{row.get('extra_b') or 'Knowledge'} entry ({row.get('extra_c') or 'current'})",
        "timestamp": row["ts"],
        "source_subsystem": "knowledge_engine",
        "provenance_origin": "system_generated" if is_ext else "agent_reported",
        "entity_type": "memory",
        "entity_id": raw_id,
        "relative_path": "",
        "agent_id": None,
        "severity": "warning" if row.get("extra_c") == "stale" else "info",
        "metadata": {"source_type": st_type, "memory_category": row.get("extra_b") or "", "freshness": row.get("extra_c") or "current"},
    }


class TimelineRepository:
    """Unified read-model repository over all existing Context Memory event sources."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.db.read_only() as conn:
            tl = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN created_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(created_at) AS min_ts, MAX(created_at) AS max_ts
                FROM timeline_events WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            ce = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN created_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(created_at) AS min_ts, MAX(created_at) AS max_ts
                FROM change_events WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            dh = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN created_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(created_at) AS min_ts, MAX(created_at) AS max_ts
                FROM decision_history WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            cw = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN created_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(created_at) AS min_ts, MAX(created_at) AS max_ts
                FROM consistency_warnings WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            tk = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN updated_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       SUM(CASE WHEN status IN ('pending', 'in_progress', 'active') THEN 1 ELSE 0 END) AS active_cnt,
                       MIN(updated_at) AS min_ts, MAX(updated_at) AS max_ts
                FROM tasks WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            ss = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN started_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(started_at) AS min_ts, MAX(started_at) AS max_ts
                FROM sessions WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()
            mm = conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       SUM(CASE WHEN updated_at LIKE ? THEN 1 ELSE 0 END) AS today_cnt,
                       MIN(updated_at) AS min_ts, MAX(updated_at) AS max_ts
                FROM memories WHERE project_id = ?
                """,
                (f"{today_prefix}%", project_id),
            ).fetchone()

        total = sum(int(r["cnt"] or 0) for r in (tl, ce, dh, cw, tk, ss, mm))
        today = sum(int(r["today_cnt"] or 0) for r in (tl, ce, dh, cw, tk, ss, mm))
        mins = [r["min_ts"] for r in (tl, ce, dh, cw, tk, ss, mm) if r["min_ts"]]
        maxs = [r["max_ts"] for r in (tl, ce, dh, cw, tk, ss, mm) if r["max_ts"]]

        return {
            "total_events": total,
            "events_today": today,
            "file_changes": int(ce["cnt"] or 0),
            "knowledge_changes": int(mm["cnt"] or 0),
            "decision_events": int(dh["cnt"] or 0),
            "agent_activities": int(tk["cnt"] or 0) + int(ss["cnt"] or 0),
            "active_tasks": int(tk["active_cnt"] or 0),
            "warnings_count": int(cw["cnt"] or 0),
            "earliest_timestamp": min(mins) if mins else None,
            "latest_timestamp": max(maxs) if maxs else None,
        }

    def list_events(
        self,
        project_id: str,
        *,
        category: str | None = None,
        severity: str | None = None,
        source_subsystem: str | None = None,
        origin: str | None = None,
        file_path: str | None = None,
        agent_id: str | None = None,
        task_id: str | None = None,
        decision_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        query: str | None = None,
        sort: str = "newest",
        limit: int = 30,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Bounded UNION ALL read-model query pushing project_id and date filters into every branch."""
        # Select only relevant branches when category or entity filter narrows the scope
        include_all = not category and not file_path and not task_id and not decision_id
        want_tl = include_all or category in ("synchronization", "dependencies", "agents", "files", "knowledge", "decisions", "tasks", "sessions", "warnings") or bool(file_path)
        want_ce = include_all or category == "files" or bool(file_path)
        want_dh = include_all or category == "decisions" or bool(decision_id)
        want_cw = include_all or category == "warnings"
        want_tk = include_all or category in ("tasks", "agents") or bool(task_id) or bool(agent_id)
        want_ss = include_all or category in ("sessions", "agents") or bool(agent_id)
        want_mm = include_all or category == "knowledge"

        if task_id:
            want_ce = want_dh = want_cw = want_ss = want_mm = False
        if decision_id:
            want_ce = want_cw = want_tk = want_ss = want_mm = False

        branches: list[str] = []
        params: list[Any] = []

        def _date_clause(col: str) -> tuple[str, list[Any]]:
            c = []
            p: list[Any] = []
            if date_from:
                c.append(f"{col} >= ?")
                p.append(date_from)
            if date_to:
                c.append(f"{col} <= ?")
                p.append(date_to)
            return (" AND " + " AND ".join(c)) if c else "", p

        if want_tl:
            dc, dp = _date_clause("created_at")
            branches.append(
                f"""
                SELECT 'timeline_events' AS src_table, id AS raw_id, project_id, event_type,
                       title, relative_path, entity_id, agent_id, 'info' AS severity,
                       details AS meta_json, '' AS extra_a, '' AS extra_b, '' AS extra_c, '' AS extra_d,
                       created_at AS ts
                FROM timeline_events
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_ce:
            dc, dp = _date_clause("created_at")
            branches.append(
                f"""
                SELECT 'change_events' AS src_table, id AS raw_id, project_id, change_type AS event_type,
                       relative_path AS title, relative_path, COALESCE(file_id, '') AS entity_id,
                       NULL AS agent_id, CASE WHEN change_type = 'deleted' THEN 'warning' ELSE 'info' END AS severity,
                       '{{}}' AS meta_json, added_symbols AS extra_a, removed_symbols AS extra_b,
                       old_hash AS extra_c, new_hash AS extra_d, created_at AS ts
                FROM change_events
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_dh:
            dc, dp = _date_clause("dh.created_at")
            branches.append(
                f"""
                SELECT 'decision_history' AS src_table, dh.id AS raw_id, dh.project_id, dh.to_status AS event_type,
                       COALESCE(m.title, dh.memory_id) AS title, '' AS relative_path, dh.memory_id AS entity_id,
                       NULL AS agent_id, CASE WHEN dh.to_status = 'conflicting' THEN 'warning' ELSE 'info' END AS severity,
                       '{{}}' AS meta_json, dh.from_status AS extra_a, dh.reason AS extra_b,
                       COALESCE(dh.related_decision_id, '') AS extra_c, '' AS extra_d, dh.created_at AS ts
                FROM decision_history dh
                LEFT JOIN memories m ON m.id = dh.memory_id
                WHERE dh.project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_cw:
            dc, dp = _date_clause("created_at")
            branches.append(
                f"""
                SELECT 'consistency_warnings' AS src_table, id AS raw_id, project_id, warning_type AS event_type,
                       description AS title, '' AS relative_path, id AS entity_id,
                       NULL AS agent_id, severity, '{{}}' AS meta_json, status AS extra_a,
                       evidence AS extra_b, '' AS extra_c, '' AS extra_d, created_at AS ts
                FROM consistency_warnings
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_tk:
            dc, dp = _date_clause("updated_at")
            branches.append(
                f"""
                SELECT 'tasks' AS src_table, id AS raw_id, project_id, status AS event_type,
                       description AS title, '' AS relative_path, id AS entity_id,
                       agent_id, 'info' AS severity, '{{}}' AS meta_json, status AS extra_a,
                       COALESCE(session_id, '') AS extra_b, '' AS extra_c, '' AS extra_d, updated_at AS ts
                FROM tasks
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_ss:
            dc, dp = _date_clause("started_at")
            branches.append(
                f"""
                SELECT 'sessions' AS src_table, id AS raw_id, project_id, status AS event_type,
                       task_title AS title, '' AS relative_path, id AS entity_id,
                       agent_id, 'info' AS severity, '{{}}' AS meta_json, status AS extra_a,
                       '' AS extra_b, '' AS extra_c, '' AS extra_d, started_at AS ts
                FROM sessions
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if want_mm:
            dc, dp = _date_clause("updated_at")
            branches.append(
                f"""
                SELECT 'memories' AS src_table, id AS raw_id, project_id, source_type AS event_type,
                       title, '' AS relative_path, id AS entity_id,
                       NULL AS agent_id, CASE WHEN freshness != 'current' THEN 'warning' ELSE 'info' END AS severity,
                       '{{}}' AS meta_json, source_type AS extra_a, category AS extra_b,
                       freshness AS extra_c, '' AS extra_d, updated_at AS ts
                FROM memories
                WHERE project_id = ?{dc}
                """
            )
            params.extend([project_id, *dp])

        if not branches:
            return {"items": [], "total": 0, "has_more": False}

        order_dir = "ASC" if sort == "oldest" else "DESC"
        union_sql = " UNION ALL ".join(branches)
        # Bound internal scan window while allowing accurate filtering on normalized fields
        has_post_filters = any([category, severity, source_subsystem, origin, file_path, agent_id, task_id, decision_id, query])
        fetch_cap = 1500 if has_post_filters else (offset + limit + 1)

        with self.db.read_only() as conn:
            rows = conn.execute(
                f"SELECT * FROM ({union_sql}) ORDER BY ts {order_dir} LIMIT ?",
                [*params, fetch_cap],
            ).fetchall()

        q_lower = (query or "").strip().lower()
        fpath_lower = (file_path or "").strip().lower()

        normalized: list[dict[str, Any]] = []
        for r in rows:
            ev = _normalize_row(dict(r))
            if category and ev["category"] != category:
                continue
            if severity and ev["severity"].lower() != severity.lower():
                continue
            if source_subsystem and ev["source_subsystem"] != source_subsystem:
                continue
            if origin and ev["provenance_origin"] != origin:
                continue
            if fpath_lower and fpath_lower not in (ev["relative_path"] or "").lower():
                continue
            if agent_id and ev.get("agent_id") != agent_id:
                continue
            if task_id and ev.get("entity_id") != task_id:
                continue
            if decision_id and ev.get("entity_id") != decision_id:
                continue
            if q_lower:
                hay = f"{ev['title']} {ev['description']} {ev['event_type']} {ev['relative_path']} {ev['entity_id']} {ev.get('agent_id') or ''}".lower()
                if q_lower not in hay:
                    continue
            normalized.append(ev)

        if sort == "relevance" and q_lower:
            normalized.sort(
                key=lambda e: (
                    0 if q_lower in e["title"].lower() else 1,
                    e["timestamp"],
                ),
                reverse=False,
            )

        page = normalized[offset : offset + limit]
        has_more = len(normalized) > (offset + limit)
        return {"items": page, "total": len(normalized), "has_more": has_more}

    def get_filter_options(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            agents = conn.execute(
                "SELECT DISTINCT id, name FROM agents WHERE project_id = ? OR id IN (SELECT DISTINCT agent_id FROM sessions WHERE project_id = ? AND agent_id IS NOT NULL)",
                (project_id, project_id),
            ).fetchall()
            sevs = conn.execute(
                "SELECT DISTINCT severity FROM consistency_warnings WHERE project_id = ?",
                (project_id,),
            ).fetchall()
        return {
            "categories": list(VALID_TIMELINE_CATEGORIES),
            "severities": sorted({"info", "warning", *[r["severity"] for r in sevs if r["severity"]]}),
            "subsystems": [
                "filesystem_watcher",
                "indexer",
                "knowledge_engine",
                "decision_engine",
                "dependency_analyzer",
                "consistency_engine",
                "task_manager",
                "session_manager",
                "agent_runtime",
            ],
            "origins": ["filesystem_observed", "agent_reported", "system_generated", "user_initiated"],
            "agents": [{"id": r["id"], "name": r["name"]} for r in agents],
        }

    def get_event_detail(self, project_id: str, event_id: str) -> dict[str, Any] | None:
        if ":" not in event_id:
            return None
        src_table, raw_id = event_id.split(":", 1)
        query_map = {
            "timeline_events": (
                "SELECT 'timeline_events' AS src_table, id AS raw_id, project_id, event_type, title, relative_path, entity_id, agent_id, 'info' AS severity, details AS meta_json, '' AS extra_a, '' AS extra_b, '' AS extra_c, '' AS extra_d, created_at AS ts FROM timeline_events WHERE project_id = ? AND id = ?",
            ),
            "change_events": (
                "SELECT 'change_events' AS src_table, id AS raw_id, project_id, change_type AS event_type, relative_path AS title, relative_path, COALESCE(file_id, '') AS entity_id, NULL AS agent_id, CASE WHEN change_type = 'deleted' THEN 'warning' ELSE 'info' END AS severity, '{}' AS meta_json, added_symbols AS extra_a, removed_symbols AS extra_b, old_hash AS extra_c, new_hash AS extra_d, created_at AS ts FROM change_events WHERE project_id = ? AND id = ?",
            ),
            "decision_history": (
                "SELECT 'decision_history' AS src_table, dh.id AS raw_id, dh.project_id, dh.to_status AS event_type, COALESCE(m.title, dh.memory_id) AS title, '' AS relative_path, dh.memory_id AS entity_id, NULL AS agent_id, 'info' AS severity, '{}' AS meta_json, dh.from_status AS extra_a, dh.reason AS extra_b, COALESCE(dh.related_decision_id, '') AS extra_c, '' AS extra_d, dh.created_at AS ts FROM decision_history dh LEFT JOIN memories m ON m.id = dh.memory_id WHERE dh.project_id = ? AND dh.id = ?",
            ),
            "consistency_warnings": (
                "SELECT 'consistency_warnings' AS src_table, id AS raw_id, project_id, warning_type AS event_type, description AS title, '' AS relative_path, id AS entity_id, NULL AS agent_id, severity, '{}' AS meta_json, status AS extra_a, evidence AS extra_b, '' AS extra_c, '' AS extra_d, created_at AS ts FROM consistency_warnings WHERE project_id = ? AND id = ?",
            ),
            "tasks": (
                "SELECT 'tasks' AS src_table, id AS raw_id, project_id, status AS event_type, description AS title, '' AS relative_path, id AS entity_id, agent_id, 'info' AS severity, '{}' AS meta_json, status AS extra_a, COALESCE(session_id, '') AS extra_b, '' AS extra_c, '' AS extra_d, updated_at AS ts FROM tasks WHERE project_id = ? AND id = ?",
            ),
            "sessions": (
                "SELECT 'sessions' AS src_table, id AS raw_id, project_id, status AS event_type, task_title AS title, '' AS relative_path, id AS entity_id, agent_id, 'info' AS severity, '{}' AS meta_json, status AS extra_a, '' AS extra_b, '' AS extra_c, '' AS extra_d, started_at AS ts FROM sessions WHERE project_id = ? AND id = ?",
            ),
            "memories": (
                "SELECT 'memories' AS src_table, id AS raw_id, project_id, source_type AS event_type, title, '' AS relative_path, id AS entity_id, NULL AS agent_id, 'info' AS severity, '{}' AS meta_json, source_type AS extra_a, category AS extra_b, freshness AS extra_c, '' AS extra_d, updated_at AS ts FROM memories WHERE project_id = ? AND id = ?",
            ),
        }
        sql_tup = query_map.get(src_table)
        if not sql_tup:
            return None
        with self.db.read_only() as conn:
            row = conn.execute(sql_tup[0], (project_id, raw_id)).fetchone()
        if not row:
            return None
        return _normalize_row(dict(row))

    def get_entity_history(
        self,
        project_id: str,
        entity_type: str,
        entity_id: str,
        limit: int = 40,
        offset: int = 0,
    ) -> dict[str, Any]:
        if entity_type == "file":
            return self.list_events(project_id, file_path=entity_id if "/" in entity_id or "." in entity_id else None, limit=limit, offset=offset) if ("/" in entity_id or "." in entity_id) else self._history_by_entity_id(project_id, entity_id, limit, offset)
        if entity_type == "agent":
            return self.list_events(project_id, agent_id=entity_id, limit=limit, offset=offset)
        if entity_type == "task":
            return self.list_events(project_id, task_id=entity_id, limit=limit, offset=offset)
        if entity_type == "decision":
            return self.list_events(project_id, decision_id=entity_id, limit=limit, offset=offset)
        return self._history_by_entity_id(project_id, entity_id, limit, offset)

    def _history_by_entity_id(self, project_id: str, entity_id: str, limit: int, offset: int) -> dict[str, Any]:
        res = self.list_events(project_id, limit=1000, offset=0)
        matched = [e for e in res["items"] if e["entity_id"] == entity_id]
        page = matched[offset : offset + limit]
        return {"items": page, "total": len(matched), "has_more": len(matched) > offset + limit}
