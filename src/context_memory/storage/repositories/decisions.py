"""Decision Explorer repository backed by memories, decision_details, and decision_history."""

from __future__ import annotations

import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso

VALID_DECISION_STATUSES = (
    "proposed",
    "active",
    "historical",
    "superseded",
    "conflicting",
    "unverified",
    "rejected",
)

VALID_DECISION_CATEGORIES = (
    "Architecture",
    "Technology Selection",
    "Database Design",
    "Security",
    "API Design",
    "Performance",
    "Infrastructure",
    "UI/UX",
    "Development Process",
    "Other",
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"active", "rejected", "historical"},
    "unverified": {"active", "rejected", "historical", "conflicting"},
    "active": {"historical", "superseded", "conflicting"},
    "conflicting": {"active", "superseded", "historical"},
    "historical": {"superseded"},
    "superseded": set(),
    "rejected": {"proposed"},
}

STATUS_TO_PROVENANCE = {
    "proposed": "unverified",
    "unverified": "unverified",
    "active": "verified",
    "historical": "historical_decision",
    "superseded": "superseded",
    "conflicting": "conflicting",
    "rejected": "outdated",
}


class InvalidDecisionTransitionError(ValueError):
    """Raised when a requested decision lifecycle transition is not permitted."""


def _infer_status(row: dict[str, Any]) -> str:
    explicit = row.get("dd_status")
    if explicit in VALID_DECISION_STATUSES:
        return explicit
    prov = row.get("provenance_status", "")
    if prov == "superseded":
        return "superseded"
    if prov == "conflicting":
        return "conflicting"
    if prov == "historical_decision" or row.get("freshness") == "stale":
        return "historical"
    if prov in ("verified", "extracted"):
        return "active"
    return "unverified"


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


class DecisionRepository:
    """Project-scoped repository for decision records, lifecycle transitions, and supersession."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_statistics(self, project_id: str) -> dict[str, Any]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.source_type, m.freshness, m.provenance_status,
                       dd.status AS dd_status, dd.decision_category
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.project_id = ? AND m.category = 'Decisions'
                """,
                (project_id,),
            ).fetchall()

        counts = {s: 0 for s in VALID_DECISION_STATUSES}
        by_cat: dict[str, int] = {}
        for r in rows:
            d = dict(r)
            st = _infer_status(d)
            counts[st] = counts.get(st, 0) + 1
            cat = d.get("decision_category") or "Architecture"
            by_cat[cat] = by_cat.get(cat, 0) + 1

        return {
            "total_decisions": len(rows),
            "active_count": counts["active"],
            "proposed_count": counts["proposed"],
            "historical_count": counts["historical"],
            "superseded_count": counts["superseded"],
            "conflicting_count": counts["conflicting"],
            "unverified_count": counts["unverified"],
            "rejected_count": counts["rejected"],
            "by_category": by_cat,
        }

    def list_decisions(
        self,
        project_id: str,
        *,
        category: str | None = None,
        status: str | None = None,
        query: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        sort: str = "updated_desc",
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["m.project_id = ?", "m.category = 'Decisions'"]
        params: list[Any] = [project_id]

        if category:
            clauses.append("COALESCE(dd.decision_category, 'Architecture') = ?")
            params.append(category)

        if date_from:
            clauses.append("COALESCE(dd.decided_at, m.created_at) >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("COALESCE(dd.decided_at, m.created_at) <= ?")
            params.append(date_to)

        q_clean = (query or "").strip()
        join_fts = ""
        rank_select = "0.0 AS rank_score"
        if q_clean:
            tokens = [t.strip('"*') for t in q_clean.split() if t.strip('"*')]
            if tokens:
                fts_expr = " AND ".join(f'"{t}"*' for t in tokens[:8])
                join_fts = "JOIN memories_fts ON memories_fts.memory_id = m.id"
                clauses.append("memories_fts MATCH ?")
                params.append(fts_expr)
                rank_select = "bm25(memories_fts) AS rank_score"

        where_sql = " AND ".join(clauses)
        order_map = {
            "updated_desc": "m.updated_at DESC, m.importance DESC",
            "decided_desc": "COALESCE(dd.decided_at, m.created_at) DESC, m.importance DESC",
            "importance_desc": "m.importance DESC, m.updated_at DESC",
            "relevance": "rank_score ASC, m.importance DESC, m.updated_at DESC" if q_clean else "m.importance DESC, m.updated_at DESC",
        }
        order_sql = order_map.get(sort, order_map["updated_desc"])

        with self.db.read_only() as conn:
            rows = conn.execute(
                f"""
                SELECT m.*, {rank_select},
                       dd.decision_category, dd.status AS dd_status, dd.decision_statement,
                       dd.superseded_by_id, dd.decided_at
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                {join_fts}
                WHERE {where_sql}
                ORDER BY {order_sql}
                """,
                params,
            ).fetchall()

            # Filter by inferred lifecycle status consistently across both explicit and extracted decisions
            filtered = []
            for r in rows:
                d = dict(r)
                d["status"] = _infer_status(d)
                d["decision_category"] = d.get("decision_category") or "Architecture"
                if status and d["status"] != status:
                    continue
                filtered.append(d)

            total = len(filtered)
            page = filtered[offset : offset + limit]
            if not page:
                return {"items": [], "total": total}

            ids = [d["id"] for d in page]
            ph = ",".join("?" for _ in ids)
            src_rows = conn.execute(
                f"""
                SELECT ms.memory_id, ms.file_id, f.relative_path
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id IN ({ph})
                """,
                ids,
            ).fetchall()

        src_by_mem: dict[str, list[dict[str, Any]]] = {}
        for sr in src_rows:
            src_by_mem.setdefault(sr["memory_id"], []).append(dict(sr))

        for d in page:
            d["sources"] = src_by_mem.get(d["id"], [])
        return {"items": page, "total": total}

    def get_detail(self, project_id: str, decision_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT m.*, dd.decision_category, dd.status AS dd_status,
                       dd.decision_statement, dd.problem_context, dd.rationale,
                       dd.constraints_text, dd.alternatives_json, dd.consequences_json,
                       dd.superseded_by_id, dd.decided_at
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            if not row:
                return None

            d = dict(row)
            d["status"] = _infer_status(d)
            d["decision_category"] = d.get("decision_category") or "Architecture"
            d["alternatives"] = _parse_json(d.get("alternatives_json"), [])
            d["consequences"] = _parse_json(d.get("consequences_json"), {})

            sources = conn.execute(
                """
                SELECT ms.*, f.relative_path, f.language, f.file_hash AS current_file_hash, f.modified_at AS file_modified_at
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id = ?
                """,
                (decision_id,),
            ).fetchall()
            d["sources"] = [dict(s) for s in sources]

            file_ids = [s["file_id"] for s in d["sources"] if s["file_id"]]
            supporting: list[dict[str, Any]] = []
            if file_ids:
                ph = ",".join("?" for _ in file_ids)
                sup_rows = conn.execute(
                    f"""
                    SELECT DISTINCT m.id, m.title, m.category, m.source_type, m.freshness
                    FROM memory_sources ms
                    JOIN memories m ON m.id = ms.memory_id
                    WHERE ms.file_id IN ({ph}) AND m.project_id = ? AND m.id != ?
                    ORDER BY m.importance DESC, m.updated_at DESC
                    LIMIT 20
                    """,
                    [*file_ids, project_id, decision_id],
                ).fetchall()
                supporting = [dict(sr) for sr in sup_rows]
            d["supporting_records"] = supporting
            return d

    def get_relationships(self, project_id: str, decision_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            exists = conn.execute(
                "SELECT id FROM memories WHERE id = ? AND project_id = ? AND category = 'Decisions'",
                (decision_id, project_id),
            ).fetchone()
            if not exists:
                return None

            rels = conn.execute(
                """
                SELECT mr.id AS relation_id, mr.relation_type, mr.source_memory_id, mr.target_memory_id,
                       m.id AS other_id, m.title, m.freshness, m.provenance_status,
                       dd.status AS dd_status, dd.decision_category
                FROM memory_relations mr
                JOIN memories m ON m.id = CASE
                    WHEN mr.source_memory_id = ? THEN mr.target_memory_id
                    ELSE mr.source_memory_id
                END
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE (mr.source_memory_id = ? OR mr.target_memory_id = ?) AND m.project_id = ?
                """,
                (decision_id, decision_id, decision_id, project_id),
            ).fetchall()

            src_files = conn.execute(
                """
                SELECT f.id AS file_id, f.relative_path, f.language
                FROM memory_sources ms
                JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id = ? AND f.project_id = ?
                """,
                (decision_id, project_id),
            ).fetchall()

        supersedes: list[dict[str, Any]] = []
        superseded_by: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        related: list[dict[str, Any]] = []

        for r in rels:
            d = dict(r)
            item = {
                "id": d["other_id"],
                "title": d["title"],
                "category": d.get("decision_category") or "Architecture",
                "status": _infer_status(d),
                "relation_type": d["relation_type"],
            }
            if d["relation_type"] == "supersedes":
                if d["source_memory_id"] == decision_id:
                    supersedes.append(item)
                else:
                    superseded_by.append(item)
            elif d["relation_type"] == "conflicts_with":
                conflicts.append(item)
            else:
                related.append(item)

        return {
            "decision_id": decision_id,
            "supersedes": supersedes,
            "superseded_by": superseded_by,
            "conflicts": conflicts,
            "related": related,
            "affected_components": [dict(f) for f in src_files],
        }

    def get_history(self, project_id: str, decision_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            cur = conn.execute(
                """
                SELECT m.id, m.title, m.created_at, m.updated_at, m.freshness, m.provenance_status,
                       dd.status AS dd_status, dd.decided_at, dd.superseded_by_id
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            if not cur:
                return None

            events = conn.execute(
                """
                SELECT * FROM decision_history
                WHERE project_id = ? AND memory_id = ?
                ORDER BY created_at ASC
                """,
                (project_id, decision_id),
            ).fetchall()

            # Build full supersession chain (ancestors <- current -> descendants)
            chain_rows = conn.execute(
                """
                SELECT mr.source_memory_id AS newer_id, mr.target_memory_id AS older_id
                FROM memory_relations mr
                JOIN memories m1 ON m1.id = mr.source_memory_id
                JOIN memories m2 ON m2.id = mr.target_memory_id
                WHERE mr.relation_type = 'supersedes' AND m1.project_id = ? AND m2.project_id = ?
                """,
                (project_id, project_id),
            ).fetchall()

            older_of: dict[str, str] = {r["newer_id"]: r["older_id"] for r in chain_rows}
            newer_of: dict[str, str] = {r["older_id"]: r["newer_id"] for r in chain_rows}

            chain_ids: list[str] = [decision_id]
            seen = {decision_id}
            # Walk backwards to oldest ancestor
            ptr = decision_id
            while ptr in older_of and older_of[ptr] not in seen:
                ptr = older_of[ptr]
                seen.add(ptr)
                chain_ids.insert(0, ptr)
            # Walk forwards to newest descendant
            ptr = decision_id
            while ptr in newer_of and newer_of[ptr] not in seen:
                ptr = newer_of[ptr]
                seen.add(ptr)
                chain_ids.append(ptr)

            ph = ",".join("?" for _ in chain_ids)
            node_rows = conn.execute(
                f"""
                SELECT m.id, m.title, m.created_at, m.freshness, m.provenance_status,
                       dd.status AS dd_status, dd.decided_at
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id IN ({ph})
                """,
                chain_ids,
            ).fetchall()
            node_map = {r["id"]: dict(r) for r in node_rows}

        chain = []
        for cid in chain_ids:
            nd = node_map.get(cid)
            if nd:
                chain.append(
                    {
                        "id": cid,
                        "title": nd["title"],
                        "status": _infer_status(nd),
                        "decided_at": nd.get("decided_at") or nd["created_at"],
                        "is_current": cid == decision_id,
                    }
                )

        return {
            "decision_id": decision_id,
            "events": [dict(e) for e in events],
            "supersession_chain": chain,
        }

    def create_decision(
        self,
        project_id: str,
        *,
        title: str,
        statement: str,
        decision_category: str = "Architecture",
        status: str = "active",
        problem_context: str = "",
        rationale: str = "",
        constraints_text: str = "",
        alternatives: list[dict[str, Any]] | None = None,
        consequences: dict[str, Any] | None = None,
        importance: int = 4,
        confidence: float = 0.9,
        source_paths: list[str] | None = None,
        related_decision_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        if status not in VALID_DECISION_STATUSES:
            raise ValueError(f"Invalid decision status '{status}'")
        if decision_category not in VALID_DECISION_CATEGORIES:
            raise ValueError(f"Invalid decision category '{decision_category}'")

        now = utc_now_iso()
        mem_id = str(uuid.uuid4())
        prov = STATUS_TO_PROVENANCE.get(status, "verified")
        content_parts = [statement.strip()]
        if rationale.strip():
            content_parts.append(f"Rationale: {rationale.strip()}")
        if problem_context.strip():
            content_parts.append(f"Context: {problem_context.strip()}")
        full_content = "\n\n".join(content_parts)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, project_id, category, title, content, source_type,
                    confidence, importance, freshness, provenance_status, created_at, updated_at
                )
                VALUES (?, ?, 'Decisions', ?, ?, 'decision', ?, ?, 'current', ?, ?, ?)
                """,
                (mem_id, project_id, title.strip(), full_content, confidence, importance, prov, now, now),
            )
            conn.execute(
                """
                INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                VALUES (?, ?, 'Decisions', ?, ?)
                """,
                (mem_id, project_id, title.strip(), full_content),
            )
            conn.execute(
                """
                INSERT INTO decision_details (
                    memory_id, project_id, decision_category, status, decision_statement,
                    problem_context, rationale, constraints_text, alternatives_json,
                    consequences_json, decided_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mem_id,
                    project_id,
                    decision_category,
                    status,
                    statement.strip(),
                    problem_context.strip(),
                    rationale.strip(),
                    constraints_text.strip(),
                    json.dumps(alternatives or []),
                    json.dumps(consequences or {}),
                    now,
                ),
            )

            for rel_path in source_paths or []:
                p = rel_path.strip()
                if not p:
                    continue
                frow = conn.execute(
                    "SELECT id, file_hash FROM files WHERE project_id = ? AND relative_path = ?",
                    (project_id, p),
                ).fetchone()
                conn.execute(
                    """
                    INSERT INTO memory_sources (id, memory_id, file_id, source_hash, source_location)
                    VALUES (?, ?, ?, ?, '')
                    """,
                    (str(uuid.uuid4()), mem_id, frow["id"] if frow else None, frow["file_hash"] if frow else ""),
                )

            for rel_id in related_decision_ids or []:
                if rel_id == mem_id:
                    continue
                target = conn.execute(
                    "SELECT id FROM memories WHERE id = ? AND project_id = ? AND category = 'Decisions'",
                    (rel_id, project_id),
                ).fetchone()
                if target:
                    conn.execute(
                        """
                        INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type)
                        VALUES (?, ?, ?, 'related_to')
                        """,
                        (str(uuid.uuid4()), mem_id, rel_id),
                    )

            conn.execute(
                """
                INSERT INTO decision_history (id, project_id, memory_id, from_status, to_status, reason, created_at)
                VALUES (?, ?, ?, '', ?, 'Decision created', ?)
                """,
                (str(uuid.uuid4()), project_id, mem_id, status, now),
            )

        res = self.get_detail(project_id, mem_id)
        assert res is not None
        return res

    def update_decision(
        self,
        project_id: str,
        decision_id: str,
        *,
        title: str | None = None,
        statement: str | None = None,
        decision_category: str | None = None,
        problem_context: str | None = None,
        rationale: str | None = None,
        constraints_text: str | None = None,
        alternatives: list[dict[str, Any]] | None = None,
        consequences: dict[str, Any] | None = None,
        importance: int | None = None,
    ) -> dict[str, Any] | None:
        if decision_category is not None and decision_category not in VALID_DECISION_CATEGORIES:
            raise ValueError(f"Invalid decision category '{decision_category}'")

        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT m.*, dd.decision_category, dd.status AS dd_status, dd.decision_statement,
                       dd.problem_context, dd.rationale, dd.constraints_text,
                       dd.alternatives_json, dd.consequences_json
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            if not row:
                return None
            if row["source_type"] == "extracted":
                raise PermissionError("Extracted decision knowledge cannot be edited directly.")
            cur_status = _infer_status(dict(row))
            if cur_status in ("historical", "superseded"):
                raise InvalidDecisionTransitionError(
                    f"Cannot overwrite a {cur_status} decision; create a new superseding decision instead."
                )

            new_title = title.strip() if title is not None else row["title"]
            new_stmt = statement.strip() if statement is not None else (row["decision_statement"] or row["content"])
            new_cat = decision_category or row["decision_category"] or "Architecture"
            new_ctx = problem_context.strip() if problem_context is not None else (row["problem_context"] or "")
            new_rat = rationale.strip() if rationale is not None else (row["rationale"] or "")
            new_con = constraints_text.strip() if constraints_text is not None else (row["constraints_text"] or "")
            new_alt = json.dumps(alternatives) if alternatives is not None else (row["alternatives_json"] or "[]")
            new_csq = json.dumps(consequences) if consequences is not None else (row["consequences_json"] or "{}")
            new_imp = max(1, min(5, int(importance))) if importance is not None else int(row["importance"])

            parts = [new_stmt]
            if new_rat:
                parts.append(f"Rationale: {new_rat}")
            if new_ctx:
                parts.append(f"Context: {new_ctx}")
            full_content = "\n\n".join(parts)

            conn.execute(
                "UPDATE memories SET title = ?, content = ?, importance = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                (new_title, full_content, new_imp, now, decision_id, project_id),
            )
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (decision_id,))
            conn.execute(
                "INSERT INTO memories_fts (memory_id, project_id, category, title, content) VALUES (?, ?, 'Decisions', ?, ?)",
                (decision_id, project_id, new_title, full_content),
            )
            conn.execute(
                """
                INSERT INTO decision_details (
                    memory_id, project_id, decision_category, status, decision_statement,
                    problem_context, rationale, constraints_text, alternatives_json,
                    consequences_json, decided_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    decision_category = excluded.decision_category,
                    decision_statement = excluded.decision_statement,
                    problem_context = excluded.problem_context,
                    rationale = excluded.rationale,
                    constraints_text = excluded.constraints_text,
                    alternatives_json = excluded.alternatives_json,
                    consequences_json = excluded.consequences_json
                """,
                (decision_id, project_id, new_cat, cur_status, new_stmt, new_ctx, new_rat, new_con, new_alt, new_csq, row["created_at"]),
            )
        return self.get_detail(project_id, decision_id)

    def transition_status(
        self,
        project_id: str,
        decision_id: str,
        to_status: str,
        reason: str = "",
    ) -> dict[str, Any] | None:
        if to_status not in VALID_DECISION_STATUSES:
            raise ValueError(f"Invalid target status '{to_status}'")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT m.*, dd.status AS dd_status, dd.decision_category, dd.decision_statement
                FROM memories m
                LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            if not row:
                return None

            cur_status = _infer_status(dict(row))
            allowed = ALLOWED_TRANSITIONS.get(cur_status, set())
            if to_status not in allowed:
                raise InvalidDecisionTransitionError(
                    f"Transition '{cur_status}' -> '{to_status}' is not allowed."
                )

            prov = STATUS_TO_PROVENANCE[to_status]
            conn.execute(
                "UPDATE memories SET provenance_status = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                (prov, now, decision_id, project_id),
            )
            conn.execute(
                """
                INSERT INTO decision_details (memory_id, project_id, decision_category, status, decision_statement, decided_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET status = excluded.status
                """,
                (decision_id, project_id, row["decision_category"] or "Architecture", to_status, row["decision_statement"] or row["content"], row["created_at"]),
            )
            conn.execute(
                """
                INSERT INTO decision_history (id, project_id, memory_id, from_status, to_status, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), project_id, decision_id, cur_status, to_status, reason.strip(), now),
            )
        return self.get_detail(project_id, decision_id)

    def supersede_decision(
        self,
        project_id: str,
        decision_id: str,
        superseding_decision_id: str,
        reason: str = "",
    ) -> dict[str, Any] | None:
        if decision_id == superseding_decision_id:
            raise ValueError("A decision cannot supersede itself.")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            old_row = conn.execute(
                """
                SELECT m.*, dd.status AS dd_status, dd.decision_category, dd.decision_statement
                FROM memories m LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            new_row = conn.execute(
                "SELECT id FROM memories WHERE id = ? AND project_id = ? AND category = 'Decisions'",
                (superseding_decision_id, project_id),
            ).fetchone()
            if not old_row or not new_row:
                return None

            cur_status = _infer_status(dict(old_row))
            if "superseded" not in ALLOWED_TRANSITIONS.get(cur_status, set()):
                raise InvalidDecisionTransitionError(
                    f"Decision in status '{cur_status}' cannot be superseded."
                )

            conn.execute(
                "UPDATE memories SET provenance_status = 'superseded', updated_at = ? WHERE id = ? AND project_id = ?",
                (now, decision_id, project_id),
            )
            conn.execute(
                """
                INSERT INTO decision_details (memory_id, project_id, decision_category, status, decision_statement, superseded_by_id, decided_at)
                VALUES (?, ?, ?, 'superseded', ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET status = 'superseded', superseded_by_id = excluded.superseded_by_id
                """,
                (
                    decision_id,
                    project_id,
                    old_row["decision_category"] or "Architecture",
                    old_row["decision_statement"] or old_row["content"],
                    superseding_decision_id,
                    old_row["created_at"],
                ),
            )
            conn.execute(
                """
                INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type)
                VALUES (?, ?, ?, 'supersedes')
                """,
                (str(uuid.uuid4()), superseding_decision_id, decision_id),
            )
            conn.execute(
                """
                INSERT INTO decision_history (id, project_id, memory_id, from_status, to_status, reason, related_decision_id, created_at)
                VALUES (?, ?, ?, ?, 'superseded', ?, ?, ?)
                """,
                (str(uuid.uuid4()), project_id, decision_id, cur_status, reason.strip() or "Superseded by newer decision", superseding_decision_id, now),
            )
        return self.get_detail(project_id, decision_id)

    def link_conflict(
        self,
        project_id: str,
        decision_id: str,
        conflicting_decision_id: str,
        reason: str = "",
    ) -> dict[str, Any] | None:
        if decision_id == conflicting_decision_id:
            raise ValueError("A decision cannot conflict with itself.")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            r1 = conn.execute(
                """
                SELECT m.*, dd.status AS dd_status, dd.decision_category, dd.decision_statement
                FROM memories m LEFT JOIN decision_details dd ON dd.memory_id = m.id
                WHERE m.id = ? AND m.project_id = ? AND m.category = 'Decisions'
                """,
                (decision_id, project_id),
            ).fetchone()
            r2 = conn.execute(
                "SELECT id FROM memories WHERE id = ? AND project_id = ? AND category = 'Decisions'",
                (conflicting_decision_id, project_id),
            ).fetchone()
            if not r1 or not r2:
                return None

            cur_status = _infer_status(dict(r1))
            if "conflicting" not in ALLOWED_TRANSITIONS.get(cur_status, set()):
                raise InvalidDecisionTransitionError(
                    f"Decision in status '{cur_status}' cannot enter conflicting state."
                )

            conn.execute(
                "UPDATE memories SET provenance_status = 'conflicting', updated_at = ? WHERE id = ? AND project_id = ?",
                (now, decision_id, project_id),
            )
            conn.execute(
                """
                INSERT INTO decision_details (memory_id, project_id, decision_category, status, decision_statement, decided_at)
                VALUES (?, ?, ?, 'conflicting', ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET status = 'conflicting'
                """,
                (decision_id, project_id, r1["decision_category"] or "Architecture", r1["decision_statement"] or r1["content"], r1["created_at"]),
            )
            conn.execute(
                """
                INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type)
                VALUES (?, ?, ?, 'conflicts_with')
                """,
                (str(uuid.uuid4()), decision_id, conflicting_decision_id),
            )
            conn.execute(
                """
                INSERT INTO decision_history (id, project_id, memory_id, from_status, to_status, reason, related_decision_id, created_at)
                VALUES (?, ?, ?, ?, 'conflicting', ?, ?, ?)
                """,
                (str(uuid.uuid4()), project_id, decision_id, cur_status, reason.strip() or "Conflict linked", conflicting_decision_id, now),
            )
        return self.get_detail(project_id, decision_id)

    def resolve_conflict(
        self,
        project_id: str,
        decision_id: str,
        resolution_status: str,
        reason: str = "",
        winning_decision_id: str | None = None,
    ) -> dict[str, Any] | None:
        if resolution_status not in ("active", "superseded", "historical"):
            raise ValueError("Conflict resolution status must be 'active', 'superseded', or 'historical'.")
        if resolution_status == "superseded" and winning_decision_id:
            return self.supersede_decision(project_id, decision_id, winning_decision_id, reason or "Resolved conflict via supersession")
        return self.transition_status(project_id, decision_id, resolution_status, reason or "Conflict resolved")
