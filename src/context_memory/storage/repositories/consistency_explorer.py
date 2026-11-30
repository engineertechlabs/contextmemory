"""Read-model and lifecycle repository for Milestone 7.7 Consistency & Project Health Explorer."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso

_SEVERITY_ORDER = "CASE severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END"
_VALID_STATUSES = {"open", "acknowledged", "resolved", "dismissed", "reopened"}
_VALID_TRANSITIONS: dict[str, set[str]] = {
    "open": {"acknowledged", "resolved", "dismissed"},
    "reopened": {"acknowledged", "resolved", "dismissed"},
    "acknowledged": {"resolved", "dismissed", "reopened"},
    "resolved": {"reopened"},
    "dismissed": {"reopened"},
}


class InvalidWarningTransitionError(ValueError):
    """Raised when a warning lifecycle state transition is invalid."""


class ConsistencyExplorerRepository:
    """Paginated warning queries, lifecycle transitions, health snapshots, and evidence lookup."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def list_warnings(
        self,
        project_id: str,
        *,
        severity: str | None = None,
        warning_type: str | None = None,
        status: str | None = None,
        search: str | None = None,
        sort_by: str = "severity",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]

        if severity:
            clauses.append("LOWER(severity) = ?")
            params.append(severity.strip().lower())
        if warning_type:
            clauses.append("LOWER(warning_type) = ?")
            params.append(warning_type.strip().lower())
        if status:
            if status == "active":
                clauses.append("status IN ('open', 'acknowledged', 'reopened')")
            else:
                clauses.append("LOWER(status) = ?")
                params.append(status.strip().lower())
        if search:
            q = f"%{search.strip().lower()}%"
            clauses.append("(LOWER(description) LIKE ? OR LOWER(evidence) LIKE ? OR LOWER(affected_sources) LIKE ? OR LOWER(warning_type) LIKE ?)")
            params.extend([q, q, q, q])

        where_sql = " AND ".join(clauses)
        order_sql = {
            "severity": f"{_SEVERITY_ORDER} ASC, created_at DESC",
            "confidence": "confidence DESC, created_at DESC",
            "newest": "created_at DESC",
            "oldest": "created_at ASC",
        }.get(sort_by, f"{_SEVERITY_ORDER} ASC, created_at DESC")

        with self.db.read_only() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) AS cnt FROM consistency_warnings WHERE {where_sql}", params).fetchone()["cnt"])
            rows = conn.execute(
                f"SELECT * FROM consistency_warnings WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()

        items = [self._format_warning(dict(r)) for r in rows]
        return {
            "project_id": project_id,
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < total,
        }

    def get_warning(self, project_id: str, warning_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT * FROM consistency_warnings WHERE id = ? AND project_id = ?",
                (warning_id, project_id),
            ).fetchone()
            return self._format_warning(dict(row)) if row else None

    def get_warning_related_entities(self, project_id: str, warning: dict[str, Any]) -> dict[str, Any]:
        sources = [str(s) for s in warning.get("affected_sources", []) if s]
        with self.db.read_only() as conn:
            files: list[dict[str, Any]] = []
            symbols: list[dict[str, Any]] = []
            memories: list[dict[str, Any]] = []
            decisions: list[dict[str, Any]] = []
            dependencies: list[dict[str, Any]] = []

            if sources:
                ph = ",".join("?" for _ in sources)
                files = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT id, relative_path, language, file_hash, status, indexed_at FROM files WHERE project_id = ? AND relative_path IN ({ph})",
                        [project_id, *sources],
                    ).fetchall()
                ]
                file_ids = [f["id"] for f in files]
                if file_ids:
                    fph = ",".join("?" for _ in file_ids)
                    symbols = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM file_symbols WHERE project_id = ? AND file_id IN ({fph}) LIMIT 40",
                            [project_id, *file_ids],
                        ).fetchall()
                    ]
                    dependencies = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM dependencies WHERE project_id = ? AND (source_file_id IN ({fph}) OR target_file_id IN ({fph}) OR target_path IN ({ph})) LIMIT 40",
                            [project_id, *file_ids, *file_ids, *sources],
                        ).fetchall()
                    ]
                else:
                    dependencies = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM dependencies WHERE project_id = ? AND target_path IN ({ph}) LIMIT 40",
                            [project_id, *sources],
                        ).fetchall()
                    ]
                memories = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT id, title, category, freshness, source_type, provenance_status, updated_at FROM memories WHERE project_id = ? AND id IN ({ph}) LIMIT 20",
                        [project_id, *sources],
                    ).fetchall()
                ]
                decisions = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT m.id, m.title, dd.status, m.freshness, m.created_at FROM memories m LEFT JOIN decision_details dd ON dd.memory_id = m.id WHERE m.project_id = ? AND m.category = 'Decisions' AND m.id IN ({ph}) LIMIT 20",
                        [project_id, *sources],
                    ).fetchall()
                ]

        return {
            "project_id": project_id,
            "warning_id": warning["id"],
            "files": files,
            "symbols": symbols,
            "memories": memories,
            "decisions": decisions,
            "dependencies": dependencies,
        }

    def transition_warning(
        self,
        project_id: str,
        warning_id: str,
        target_status: str,
        *,
        note: str = "",
    ) -> dict[str, Any] | None:
        if target_status not in _VALID_STATUSES:
            raise InvalidWarningTransitionError(f"Unsupported warning status: {target_status}")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM consistency_warnings WHERE id = ? AND project_id = ?",
                (warning_id, project_id),
            ).fetchone()
            if not row:
                return None
            cur = (row["status"] or "open").lower()
            if cur == target_status:
                return self._format_warning(dict(row))
            allowed = _VALID_TRANSITIONS.get(cur, set())
            if target_status not in allowed:
                raise InvalidWarningTransitionError(f"Cannot transition warning from '{cur}' to '{target_status}'")

            hist = json.loads(row["status_history"] or "[]")
            hist.append({"from": cur, "to": target_status, "at": now, "reason": note.strip()})

            ack_at = now if target_status == "acknowledged" else row["acknowledged_at"]
            res_at = now if target_status == "resolved" else row["resolved_at"]
            dis_at = now if target_status == "dismissed" else row["dismissed_at"]
            reo_at = now if target_status == "reopened" else row["reopened_at"]
            res_note = note.strip() if target_status == "resolved" and note.strip() else row["resolution_note"]
            dis_reason = note.strip() if target_status == "dismissed" and note.strip() else row["dismissal_reason"]

            conn.execute(
                """
                UPDATE consistency_warnings
                SET status = ?, updated_at = ?, acknowledged_at = ?, resolved_at = ?,
                    dismissed_at = ?, reopened_at = ?, resolution_note = ?,
                    dismissal_reason = ?, status_history = ?
                WHERE id = ? AND project_id = ?
                """,
                (
                    target_status,
                    now,
                    ack_at,
                    res_at,
                    dis_at,
                    reo_at,
                    res_note,
                    dis_reason,
                    json.dumps(hist),
                    warning_id,
                    project_id,
                ),
            )
            updated = conn.execute("SELECT * FROM consistency_warnings WHERE id = ?", (warning_id,)).fetchone()
            return self._format_warning(dict(updated))

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            sev_rows = conn.execute(
                """
                SELECT LOWER(severity) AS sev, COUNT(*) AS cnt
                FROM consistency_warnings
                WHERE project_id = ? AND status IN ('open', 'acknowledged', 'reopened')
                GROUP BY LOWER(severity)
                """,
                (project_id,),
            ).fetchall()
            type_rows = conn.execute(
                """
                SELECT LOWER(warning_type) AS wtype, COUNT(*) AS cnt
                FROM consistency_warnings
                WHERE project_id = ? AND status IN ('open', 'acknowledged', 'reopened')
                GROUP BY LOWER(warning_type)
                """,
                (project_id,),
            ).fetchall()
            status_rows = conn.execute(
                "SELECT LOWER(status) AS st, COUNT(*) AS cnt FROM consistency_warnings WHERE project_id = ? GROUP BY LOWER(status)",
                (project_id,),
            ).fetchall()
            stale_memories = int(
                conn.execute("SELECT COUNT(*) AS cnt FROM memories WHERE project_id = ? AND freshness = 'stale'", (project_id,)).fetchone()["cnt"]
            )
            unverified_mems = int(
                conn.execute("SELECT COUNT(*) AS cnt FROM memories WHERE project_id = ? AND provenance_status = 'unverified'", (project_id,)).fetchone()["cnt"]
            )
            total_files = int(
                conn.execute("SELECT COUNT(*) AS cnt FROM files WHERE project_id = ? AND status = 'indexed'", (project_id,)).fetchone()["cnt"]
            )
            analyzed_files = int(
                conn.execute("SELECT COUNT(DISTINCT source_file_id) AS cnt FROM dependencies WHERE project_id = ?", (project_id,)).fetchone()["cnt"]
            )
            unresolved_ext = int(
                conn.execute(
                    "SELECT COUNT(*) AS cnt FROM dependencies WHERE project_id = ? AND target_file_id IS NULL AND target_path NOT LIKE '.%'",
                    (project_id,),
                ).fetchone()["cnt"]
            )

        by_sev = {r["sev"]: int(r["cnt"]) for r in sev_rows}
        by_type = {r["wtype"]: int(r["cnt"]) for r in type_rows}
        by_status = {r["st"]: int(r["cnt"]) for r in status_rows}
        active_total = sum(by_sev.values())
        dep_coverage = round((analyzed_files / total_files) * 100.0, 1) if total_files > 0 else 0.0

        return {
            "project_id": project_id,
            "total_warnings": sum(by_status.values()),
            "active_warnings": active_total,
            "critical_warnings": by_sev.get("critical", 0),
            "high_warnings": by_sev.get("high", 0),
            "medium_warnings": by_sev.get("medium", 0),
            "low_warnings": by_sev.get("low", 0),
            "by_type": by_type,
            "by_status": by_status,
            "stale_knowledge": stale_memories,
            "conflicting_decisions": by_type.get("conflicting_decisions", 0),
            "broken_dependencies": by_type.get("broken_dependency", 0),
            "documentation_code_drift": by_type.get("documentation_code_drift", 0),
            "outdated_checkpoints": by_type.get("outdated_checkpoint", 0),
            "unverified_evidence": unverified_mems + by_type.get("unverified_evidence", 0),
            "external_unresolved_imports": unresolved_ext,
            "dependency_coverage_percent": dep_coverage,
        }

    def record_health_assessment(
        self,
        project_id: str,
        *,
        health_status: str,
        explanation: str,
        stats: dict[str, Any],
        newly_detected: int = 0,
        resolved_count: int = 0,
        reopened_count: int = 0,
    ) -> dict[str, Any]:
        aid = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO health_assessments (
                    id, project_id, health_status, explanation, total_warnings, open_warnings,
                    critical_warnings, high_warnings, medium_warnings, low_warnings,
                    stale_memories, broken_dependencies, outdated_checkpoints,
                    conflicting_decisions, documentation_code_drift, unverified_evidence,
                    newly_detected, resolved_count, reopened_count, dependency_coverage,
                    metrics_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    project_id,
                    health_status,
                    explanation,
                    stats["total_warnings"],
                    stats["active_warnings"],
                    stats["critical_warnings"],
                    stats["high_warnings"],
                    stats["medium_warnings"],
                    stats["low_warnings"],
                    stats["stale_knowledge"],
                    stats["broken_dependencies"],
                    stats["outdated_checkpoints"],
                    stats["conflicting_decisions"],
                    stats["documentation_code_drift"],
                    stats["unverified_evidence"],
                    newly_detected,
                    resolved_count,
                    reopened_count,
                    stats["dependency_coverage_percent"],
                    json.dumps(stats),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM health_assessments WHERE id = ?", (aid,)).fetchone()
            assert row is not None
            return self._format_assessment(dict(row))

    def list_health_history(self, project_id: str, *, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        with self.db.read_only() as conn:
            total = int(conn.execute("SELECT COUNT(*) AS cnt FROM health_assessments WHERE project_id = ?", (project_id,)).fetchone()["cnt"])
            rows = conn.execute(
                "SELECT * FROM health_assessments WHERE project_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (project_id, limit, offset),
            ).fetchall()
        items = [self._format_assessment(dict(r)) for r in rows]
        return {
            "project_id": project_id,
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < total,
        }

    def list_knowledge_consistency(self, project_id: str, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """Inspect stale, unverified, or conflicting knowledge/decision entries without rewriting them."""
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.title, m.category, m.freshness, m.source_type, m.provenance_status,
                       m.updated_at, dd.status AS decision_status
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.project_id = ?
                  AND (m.freshness != 'current' OR m.provenance_status = 'unverified' OR dd.status IN ('conflicting', 'superseded'))
                ORDER BY m.updated_at DESC
                LIMIT ? OFFSET ?
                """,
                (project_id, limit, offset),
            ).fetchall()
            total = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM memories m
                    LEFT JOIN decision_details dd ON dd.memory_id = m.id
                    WHERE m.project_id = ?
                      AND (m.freshness != 'current' OR m.provenance_status = 'unverified' OR dd.status IN ('conflicting', 'superseded'))
                    """,
                    (project_id,),
                ).fetchone()["cnt"]
            )
        items = [dict(r) for r in rows]
        return {"project_id": project_id, "items": items, "total": total, "limit": limit, "offset": offset, "has_more": offset + len(items) < total}

    @staticmethod
    def _format_warning(d: dict[str, Any]) -> dict[str, Any]:
        d["affected_sources"] = json.loads(d["affected_sources"]) if isinstance(d.get("affected_sources"), str) else (d.get("affected_sources") or [])
        d["status_history"] = json.loads(d["status_history"]) if isinstance(d.get("status_history"), str) else (d.get("status_history") or [])
        return d

    @staticmethod
    def _format_assessment(d: dict[str, Any]) -> dict[str, Any]:
        d["metrics"] = json.loads(d.pop("metrics_json", "{}") or "{}")
        return d
