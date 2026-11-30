"""Memory repository for persistent memories, sources, feedback, and FTS5 sync."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


def compute_content_hash(category: str, title: str, content: str) -> str:
    """Compute a deterministic SHA-256 hash over canonical memory fields."""
    canonical = json.dumps(
        {
            "category": category.strip(),
            "title": title.strip(),
            "content": content.strip(),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MemoryRepository:
    """CRUD and query operations for memories, sources, and feedback."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._token_cache: dict[str, int] = {}

    def create(
        self,
        project_id: str,
        category: str,
        title: str,
        content: str,
        source_type: str = "agent",
        confidence: float = 0.85,
        importance: int = 3,
        source_references: list[dict[str, str]] | None = None,
        provenance_status: str | None = None,
    ) -> dict[str, Any]:
        """Persist a new memory, its canonical content_hash, and its source references atomically."""
        now = utc_now_iso()
        memory_id = str(uuid.uuid4())
        content_hash = compute_content_hash(category, title, content)
        self._token_cache.pop(project_id, None)
        with self.db.transaction() as conn:
            resolved_refs: list[tuple[str | None, str, str, bool]] = []
            for ref in source_references or []:
                file_id = ref.get("file_id")
                source_hash = ref.get("source_hash", "")
                source_location = ref.get("source_location", "")
                matched = False
                if file_id:
                    frow = conn.execute(
                        "SELECT id, project_id, file_hash FROM files WHERE id = ?",
                        (file_id,),
                    ).fetchone()
                    if not frow or frow["project_id"] != project_id:
                        raise ValueError(f"Source file_id '{file_id}' does not belong to project '{project_id}'")
                    if not source_hash:
                        source_hash = frow["file_hash"]
                    matched = bool(source_hash and source_hash == frow["file_hash"])
                elif ref.get("relative_path"):
                    frow = conn.execute(
                        "SELECT id, file_hash FROM files WHERE project_id = ? AND relative_path = ?",
                        (project_id, ref["relative_path"]),
                    ).fetchone()
                    if frow:
                        file_id = frow["id"]
                        if not source_hash:
                            source_hash = frow["file_hash"]
                        matched = bool(source_hash and source_hash == frow["file_hash"])
                resolved_refs.append((file_id, source_hash, source_location, matched))

            if provenance_status is None:
                if not resolved_refs:
                    eff_prov = "unverified"
                elif all(m for _, _, _, m in resolved_refs):
                    eff_prov = "verified"
                elif any(fid is None for fid, _, _, _ in resolved_refs):
                    eff_prov = "missing"
                else:
                    eff_prov = "unverified"
            else:
                eff_prov = provenance_status

            conn.execute(
                """
                INSERT INTO memories (
                    id, project_id, category, title, content, content_hash, source_type,
                    confidence, importance, freshness, provenance_status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?)
                """,
                (
                    memory_id,
                    project_id,
                    category,
                    title,
                    content,
                    content_hash,
                    source_type,
                    confidence,
                    importance,
                    eff_prov,
                    now,
                    now,
                ),
            )

            for file_id, source_hash, source_location, _ in resolved_refs:
                conn.execute(
                    """
                    INSERT INTO memory_sources (id, memory_id, file_id, source_hash, source_location)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), memory_id, file_id, source_hash, source_location),
                )

            conn.execute(
                """
                INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                VALUES (?, ?, ?, ?, ?)
                """,
                (memory_id, project_id, category, title, content),
            )
            src_snapshot = [
                {"file_id": fid, "source_hash": sh, "source_location": sl}
                for fid, sh, sl, _ in resolved_refs
            ]
            conn.execute(
                """
                INSERT INTO memory_versions (
                    id, memory_id, project_id, version_number, title, category, content,
                    content_hash, previous_content_hash, previous_title, previous_category,
                    source_references_json, update_origin, change_reason, status, created_at
                )
                VALUES (?, ?, ?, 1, ?, ?, ?, ?, '', '', '', ?, ?, 'initial_save', 'current', ?)
                """,
                (
                    str(uuid.uuid4()),
                    memory_id,
                    project_id,
                    title,
                    category,
                    content,
                    content_hash,
                    json.dumps(src_snapshot),
                    source_type,
                    now,
                ),
            )

        created = self.get_by_id(memory_id)
        assert created is not None
        return created

    @staticmethod
    def _verify_memory_integrity_and_provenance(memory: dict[str, Any]) -> dict[str, Any]:
        """Compute non-mutating content_integrity and per-source provenance_status."""
        stored_hash = memory.get("content_hash") or ""
        if not stored_hash:
            memory["content_integrity"] = "missing"
        else:
            expected_hash = compute_content_hash(
                memory.get("category", ""),
                memory.get("title", ""),
                memory.get("content", ""),
            )
            memory["content_integrity"] = "verified" if stored_hash == expected_hash else "mismatch"

        sources = memory.get("sources") or []
        verifications: list[dict[str, Any]] = []
        counts = {"verified": 0, "stale": 0, "missing": 0, "unverified": 0}
        for s in sources:
            rec_hash = s.get("source_hash") or ""
            cur_hash = s.get("current_file_hash")
            fid = s.get("file_id")
            rel = s.get("relative_path")
            fstatus = s.get("file_status")
            if not fid or not rel or (fstatus is not None and fstatus != "indexed"):
                st = "missing" if (fid or rel) else "unverified"
            elif not cur_hash:
                st = "missing"
            elif not rec_hash:
                st = "unverified"
            elif rec_hash == cur_hash:
                st = "verified"
            else:
                st = "stale"
            counts[st] += 1
            verifications.append(
                {
                    "relative_path": rel,
                    "file_id": fid,
                    "recorded_hash": rec_hash,
                    "current_hash": cur_hash,
                    "status": st,
                }
            )

        memory["source_verification"] = verifications
        stored_prov = memory.get("provenance_status") or "unverified"
        if stored_prov in ("superseded", "conflicting", "historical_decision", "outdated"):
            agg_prov = stored_prov
        elif stored_prov == "stale_evidence" and counts["missing"] == 0:
            agg_prov = stored_prov
        elif not verifications:
            agg_prov = "unverified"
        elif counts["stale"] > 0:
            agg_prov = "stale"
        elif counts["missing"] > 0:
            agg_prov = "missing"
        elif counts["unverified"] > 0:
            agg_prov = "unverified"
        else:
            agg_prov = "verified"
        memory["provenance_status"] = agg_prov
        memory["provenance_summary"] = {
            "status": agg_prov,
            "total_sources": len(verifications),
            **counts,
        }
        return memory

    def get_by_id(self, memory_id: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            memory = dict(row)
            memory["sources"] = self._get_sources(conn, memory_id)
            memory["feedback"] = self._get_feedback(conn, memory_id)
            return self._verify_memory_integrity_and_provenance(memory)

    def get_by_ids(self, memory_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Batch-fetch memories and their sources in 2 queries."""
        uniq = list(dict.fromkeys(mid for mid in memory_ids if mid))
        if not uniq:
            return {}
        placeholders = ",".join("?" for _ in uniq)
        with self.db.read_only() as conn:
            rows = conn.execute(f"SELECT * FROM memories WHERE id IN ({placeholders})", uniq).fetchall()
            src_rows = conn.execute(
                f"""
                SELECT ms.*, f.relative_path, f.file_hash AS current_file_hash, f.status AS file_status
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id IN ({placeholders})
                """,
                uniq,
            ).fetchall()
        sources_by_mem: dict[str, list[dict[str, Any]]] = {}
        for sr in src_rows:
            sources_by_mem.setdefault(sr["memory_id"], []).append(dict(sr))
        result: dict[str, dict[str, Any]] = {}
        for r in rows:
            m = dict(r)
            m["sources"] = sources_by_mem.get(m["id"], [])
            result[m["id"]] = self._verify_memory_integrity_and_provenance(m)
        return result

    def get_memory_ids_for_files(self, file_ids: list[str]) -> list[str]:
        """Return distinct memory IDs linked to any of the given file IDs via indexed lookup."""
        uniq = list(dict.fromkeys(fid for fid in file_ids if fid))
        if not uniq:
            return []
        placeholders = ",".join("?" for _ in uniq)
        with self.db.read_only() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT memory_id FROM memory_sources WHERE file_id IN ({placeholders})",
                uniq,
            ).fetchall()
            return [r["memory_id"] for r in rows]

    def get_updated_at_map(self, memory_ids: list[str]) -> dict[str, str]:
        """Batch-fetch updated_at timestamps for cache validation."""
        uniq = list(dict.fromkeys(mid for mid in memory_ids if mid))
        if not uniq:
            return {}
        placeholders = ",".join("?" for _ in uniq)
        with self.db.read_only() as conn:
            rows = conn.execute(f"SELECT id, updated_at FROM memories WHERE id IN ({placeholders})", uniq).fetchall()
            return {r["id"]: r["updated_at"] for r in rows}

    def estimate_total_memory_tokens(self, project_id: str) -> int:
        """Compute total memory tokens in SQLite with write-invalidated cache."""
        cached = self._token_cache.get(project_id)
        if cached is not None:
            return cached
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM((LENGTH(title) + LENGTH(content) + 5) / 4), 0) AS total FROM memories WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            val = int(row["total"]) if row else 0
            self._token_cache[project_id] = val
            return val

    def list_by_project(
        self,
        project_id: str,
        category: str | None = None,
        freshness: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            clauses = ["project_id = ?"]
            params: list[Any] = [project_id]
            if category:
                clauses.append("category = ?")
                params.append(category)
            if freshness:
                clauses.append("freshness = ?")
                params.append(freshness)
            sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY importance DESC, updated_at DESC"
            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)
            rows = conn.execute(sql, params).fetchall()
            if not rows:
                return []
            mem_ids = [r["id"] for r in rows]
            placeholders = ",".join("?" for _ in mem_ids)
            src_rows = conn.execute(
                f"""
                SELECT ms.*, f.relative_path, f.file_hash AS current_file_hash, f.status AS file_status
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id IN ({placeholders})
                """,
                mem_ids,
            ).fetchall()
            sources_by_mem: dict[str, list[dict[str, Any]]] = {}
            for sr in src_rows:
                sources_by_mem.setdefault(sr["memory_id"], []).append(dict(sr))
            results = []
            for row in rows:
                m = dict(row)
                m["sources"] = sources_by_mem.get(m["id"], [])
                results.append(self._verify_memory_integrity_and_provenance(m))
            return results

    @staticmethod
    def _record_version_in_tx(
        conn: Any,
        *,
        memory_id: str,
        project_id: str,
        prev_row: Any,
        new_title: str,
        new_category: str,
        new_content: str,
        new_hash: str,
        update_origin: str,
        change_reason: str,
        now: str,
    ) -> str:
        """Append a sequential version row in memory_versions, backfilling legacy v1 if needed."""
        max_row = conn.execute(
            "SELECT MAX(version_number) AS max_v FROM memory_versions WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        max_v = int(max_row["max_v"]) if max_row and max_row["max_v"] is not None else 0

        src_rows = conn.execute(
            "SELECT file_id, source_hash, source_location FROM memory_sources WHERE memory_id = ?",
            (memory_id,),
        ).fetchall()
        src_json = json.dumps([dict(r) for r in src_rows])

        if max_v == 0:
            # Backfill pre-M8.4 memory state as Version 1 (superseded) so history is never lost
            conn.execute(
                """
                INSERT INTO memory_versions (
                    id, memory_id, project_id, version_number, title, category, content,
                    content_hash, previous_content_hash, previous_title, previous_category,
                    source_references_json, update_origin, change_reason, status, created_at
                )
                VALUES (?, ?, ?, 1, ?, ?, ?, ?, '', '', '', ?, ?, 'legacy_baseline', 'superseded', ?)
                """,
                (
                    str(uuid.uuid4()),
                    memory_id,
                    project_id,
                    prev_row["title"],
                    prev_row["category"],
                    prev_row["content"],
                    prev_row["content_hash"] or "",
                    src_json,
                    prev_row["source_type"] or "agent",
                    prev_row["created_at"] or now,
                ),
            )
            max_v = 1
        else:
            conn.execute(
                "UPDATE memory_versions SET status = 'superseded' WHERE memory_id = ? AND status = 'current'",
                (memory_id,),
            )

        vid = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO memory_versions (
                id, memory_id, project_id, version_number, title, category, content,
                content_hash, previous_content_hash, previous_title, previous_category,
                source_references_json, update_origin, change_reason, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?)
            """,
            (
                vid,
                memory_id,
                project_id,
                max_v + 1,
                new_title,
                new_category,
                new_content,
                new_hash,
                prev_row["content_hash"] or "",
                prev_row["title"],
                prev_row["category"],
                src_json,
                update_origin,
                change_reason,
                now,
            ),
        )
        return vid

    def update(self, memory_id: str, updated_content: str, update_reason: str = "") -> dict[str, Any] | None:
        now = utc_now_iso()
        self._token_cache.clear()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            new_hash = compute_content_hash(row["category"], row["title"], updated_content)
            conn.execute(
                """
                UPDATE memory_sources
                SET source_hash = COALESCE(
                    (SELECT f.file_hash FROM files f WHERE f.id = memory_sources.file_id),
                    source_hash
                )
                WHERE memory_id = ? AND file_id IS NOT NULL
                """,
                (memory_id,),
            )
            conn.execute(
                "UPDATE memories SET content = ?, content_hash = ?, freshness = 'current', provenance_status = 'verified', updated_at = ? WHERE id = ?",
                (updated_content, new_hash, now, memory_id),
            )
            self._record_version_in_tx(
                conn,
                memory_id=memory_id,
                project_id=row["project_id"],
                prev_row=row,
                new_title=row["title"],
                new_category=row["category"],
                new_content=updated_content,
                new_hash=new_hash,
                update_origin="agent",
                change_reason=update_reason,
                now=now,
            )
            if update_reason:
                conn.execute(
                    """
                    INSERT INTO memory_feedback (id, memory_id, feedback_type, explanation, created_at)
                    VALUES (?, ?, 'updated', ?, ?)
                    """,
                    (str(uuid.uuid4()), memory_id, update_reason, now),
                )
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            conn.execute(
                """
                INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                VALUES (?, ?, ?, ?, ?)
                """,
                (memory_id, row["project_id"], row["category"], row["title"], updated_content),
            )
        return self.get_by_id(memory_id)

    def add_feedback(self, memory_id: str, feedback_type: str, explanation: str = "") -> dict[str, Any] | None:
        now = utc_now_iso()
        self._token_cache.clear()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                """
                INSERT INTO memory_feedback (id, memory_id, feedback_type, explanation, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), memory_id, feedback_type, explanation, now),
            )
            if feedback_type in ("outdated", "incorrect", "conflicting"):
                new_freshness = "stale" if feedback_type == "outdated" else "uncertain"
                conn.execute(
                    "UPDATE memories SET freshness = ?, provenance_status = 'outdated', updated_at = ? WHERE id = ?",
                    (new_freshness, now, memory_id),
                )
            elif feedback_type == "useful":
                new_conf = min(1.0, float(row["confidence"]) + 0.05)
                conn.execute(
                    "UPDATE memories SET confidence = ?, updated_at = ? WHERE id = ?",
                    (new_conf, now, memory_id),
                )
        return self.get_by_id(memory_id)

    def mark_stale_for_file(self, file_id: str) -> int:
        """Mark non-extracted memories linked to a modified/deleted file as stale, preserving historical decisions."""
        now = utc_now_iso()
        self._token_cache.clear()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE memories
                SET freshness = 'stale',
                    provenance_status = CASE WHEN category = 'Decisions' THEN 'historical_decision' ELSE 'stale_evidence' END,
                    updated_at = ?
                WHERE id IN (SELECT memory_id FROM memory_sources WHERE file_id = ?)
                  AND source_type != 'extracted'
                  AND freshness = 'current'
                """,
                (now, file_id),
            )
            return cur.rowcount

    def replace_extracted_for_file(
        self,
        project_id: str,
        file_id: str,
        file_hash: str,
        items: list[dict[str, Any]],
        is_new: bool = False,
    ) -> int:
        """Replace extracted memories for a specific file while preserving explicit memories."""
        import hashlib

        now = utc_now_iso()
        self._token_cache.clear()
        with self.db.transaction() as conn:
            if not is_new:
                old_rows = conn.execute(
                    """
                    SELECT m.id
                    FROM memories m
                    JOIN memory_sources ms ON ms.memory_id = m.id
                    WHERE m.project_id = ? AND m.source_type = 'extracted' AND ms.file_id = ?
                    """,
                    (project_id, file_id),
                ).fetchall()
                old_ids = [r["id"] for r in old_rows]
                if old_ids:
                    placeholders = ",".join("?" for _ in old_ids)
                    conn.execute(f"DELETE FROM memories_fts WHERE memory_id IN ({placeholders})", old_ids)
                    conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", old_ids)

            inserted = 0
            for item in items:
                memory_id = str(uuid.uuid4())
                content_hash = compute_content_hash(
                    item["category"],
                    item["title"],
                    item["content"],
                )
                conn.execute(
                    """
                    INSERT INTO memories (
                        id, project_id, category, title, content, source_type,
                        confidence, importance, freshness, provenance_status, content_hash, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'extracted', 0.9, ?, 'current', 'extracted', ?, ?, ?)
                    """,
                    (
                        memory_id,
                        project_id,
                        item["category"],
                        item["title"],
                        item["content"],
                        int(item.get("importance", 3)),
                        content_hash,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO memory_sources (id, memory_id, file_id, source_hash, source_location)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), memory_id, file_id, file_hash, item.get("source_location", "")),
                )
                conn.execute(
                    """
                    INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (memory_id, project_id, item["category"], item["title"], item["content"]),
                )
                inserted += 1
            return inserted

    def count_stale(self, project_id: str) -> int:
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM memories WHERE project_id = ? AND freshness != 'current'",
                (project_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def count_by_source_and_category(self, project_id: str | None = None) -> dict[str, Any]:
        with self.db.read_only() as conn:
            if project_id:
                s_rows = conn.execute(
                    "SELECT source_type, COUNT(*) AS cnt FROM memories WHERE project_id = ? GROUP BY source_type",
                    (project_id,),
                ).fetchall()
                c_rows = conn.execute(
                    "SELECT category, COUNT(*) AS cnt FROM memories WHERE project_id = ? GROUP BY category",
                    (project_id,),
                ).fetchall()
            else:
                s_rows = conn.execute(
                    "SELECT source_type, COUNT(*) AS cnt FROM memories GROUP BY source_type"
                ).fetchall()
                c_rows = conn.execute(
                    "SELECT category, COUNT(*) AS cnt FROM memories GROUP BY category"
                ).fetchall()
        return {
            "by_source_type": {r["source_type"]: int(r["cnt"]) for r in s_rows},
            "by_category": {r["category"]: int(r["cnt"]) for r in c_rows},
        }

    def update_explicit(
        self,
        project_id: str,
        memory_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        category: str | None = None,
        importance: int | None = None,
        confidence: float | None = None,
        source_references: list[dict[str, str]] | None = None,
        update_reason: str = "",
    ) -> dict[str, Any] | None:
        """Update an explicit (non-extracted) memory scoped to project_id."""
        now = utc_now_iso()
        self._token_cache.pop(project_id, None)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE id = ? AND project_id = ?",
                (memory_id, project_id),
            ).fetchone()
            if not row:
                return None
            if row["source_type"] == "extracted":
                raise PermissionError("Extracted knowledge cannot be edited as an explicit memory.")

            new_title = title.strip() if title is not None else row["title"]
            new_content = content.strip() if content is not None else row["content"]
            new_cat = category if category is not None else row["category"]
            new_imp = max(1, min(5, int(importance))) if importance is not None else int(row["importance"])
            new_conf = max(0.0, min(1.0, float(confidence))) if confidence is not None else float(row["confidence"])
            new_hash = compute_content_hash(new_cat, new_title, new_content)

            if source_references is not None:
                conn.execute("DELETE FROM memory_sources WHERE memory_id = ?", (memory_id,))
                for ref in source_references:
                    file_id = ref.get("file_id")
                    source_hash = ref.get("source_hash", "")
                    source_location = ref.get("source_location", "")
                    if file_id:
                        frow = conn.execute(
                            "SELECT id, project_id, file_hash FROM files WHERE id = ?",
                            (file_id,),
                        ).fetchone()
                        if not frow or frow["project_id"] != project_id:
                            raise ValueError(f"Source file_id '{file_id}' does not belong to project '{project_id}'")
                        if not source_hash:
                            source_hash = frow["file_hash"]
                    elif ref.get("relative_path"):
                        frow = conn.execute(
                            "SELECT id, file_hash FROM files WHERE project_id = ? AND relative_path = ?",
                            (project_id, ref["relative_path"]),
                        ).fetchone()
                        if frow:
                            file_id = frow["id"]
                            if not source_hash:
                                source_hash = frow["file_hash"]
                    conn.execute(
                        """
                        INSERT INTO memory_sources (id, memory_id, file_id, source_hash, source_location)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (str(uuid.uuid4()), memory_id, file_id, source_hash, source_location),
                    )

            conn.execute(
                """
                UPDATE memories
                SET title = ?, content = ?, content_hash = ?, category = ?, importance = ?, confidence = ?,
                    freshness = 'current', provenance_status = 'verified', updated_at = ?
                WHERE id = ? AND project_id = ?
                """,
                (new_title, new_content, new_hash, new_cat, new_imp, new_conf, now, memory_id, project_id),
            )
            self._record_version_in_tx(
                conn,
                memory_id=memory_id,
                project_id=project_id,
                prev_row=row,
                new_title=new_title,
                new_category=new_cat,
                new_content=new_content,
                new_hash=new_hash,
                update_origin="agent",
                change_reason=update_reason,
                now=now,
            )
            if update_reason:
                conn.execute(
                    """
                    INSERT INTO memory_feedback (id, memory_id, feedback_type, explanation, created_at)
                    VALUES (?, ?, 'updated', ?, ?)
                    """,
                    (str(uuid.uuid4()), memory_id, update_reason, now),
                )
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            conn.execute(
                """
                INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                VALUES (?, ?, ?, ?, ?)
                """,
                (memory_id, project_id, new_cat, new_title, new_content),
            )
        return self.get_by_id(memory_id)

    def delete_explicit(self, project_id: str, memory_id: str) -> bool:
        """Safely delete an explicit (non-extracted) memory scoped to project_id."""
        self._token_cache.pop(project_id, None)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT source_type FROM memories WHERE id = ? AND project_id = ?",
                (memory_id, project_id),
            ).fetchone()
            if not row:
                return False
            if row["source_type"] == "extracted":
                raise PermissionError("Extracted knowledge cannot be deleted via explicit memory management.")
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            cur = conn.execute(
                "DELETE FROM memories WHERE id = ? AND project_id = ?",
                (memory_id, project_id),
            )
            return cur.rowcount > 0

    def get_knowledge_statistics(self, project_id: str) -> dict[str, Any]:
        """Return project-scoped knowledge counts, category breakdown, and last_updated."""
        with self.db.read_only() as conn:
            summary = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_entries,
                    SUM(CASE WHEN source_type = 'extracted' THEN 1 ELSE 0 END) AS extracted_count,
                    SUM(CASE WHEN source_type != 'extracted' THEN 1 ELSE 0 END) AS explicit_count,
                    SUM(CASE WHEN freshness != 'current' THEN 1 ELSE 0 END) AS stale_count,
                    MAX(updated_at) AS last_updated
                FROM memories
                WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()
            cat_rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt
                FROM memories
                WHERE project_id = ?
                GROUP BY category
                ORDER BY cnt DESC, category ASC
                """,
                (project_id,),
            ).fetchall()

        return {
            "total_entries": int(summary["total_entries"] or 0),
            "extracted_count": int(summary["extracted_count"] or 0),
            "explicit_count": int(summary["explicit_count"] or 0),
            "stale_count": int(summary["stale_count"] or 0),
            "last_updated": summary["last_updated"],
            "by_category": {r["category"]: int(r["cnt"]) for r in cat_rows},
        }

    def query_knowledge(
        self,
        project_id: str,
        *,
        origin: str = "all",
        category: str | None = None,
        status: str | None = None,
        file_id: str | None = None,
        source_path: str | None = None,
        query: str | None = None,
        sort: str = "updated_desc",
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Server-side filtered, sorted, paginated knowledge query with batch-loaded sources."""
        clauses = ["m.project_id = ?"]
        params: list[Any] = [project_id]

        if origin == "extracted":
            clauses.append("m.source_type = 'extracted'")
        elif origin == "explicit":
            clauses.append("m.source_type != 'extracted'")

        if category:
            clauses.append("m.category = ?")
            params.append(category)

        if status == "current":
            clauses.append("m.freshness = 'current'")
        elif status == "stale":
            clauses.append("m.freshness != 'current'")
        elif status == "historical_decision":
            clauses.append("(m.provenance_status = 'historical_decision' OR (m.category = 'Decisions' AND m.freshness = 'stale'))")
        elif status == "stale_evidence":
            clauses.append("(m.provenance_status = 'stale_evidence' OR (m.category != 'Decisions' AND m.freshness = 'stale'))")

        if file_id:
            clauses.append("EXISTS (SELECT 1 FROM memory_sources ms WHERE ms.memory_id = m.id AND ms.file_id = ?)")
            params.append(file_id)

        if source_path and source_path.strip():
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM memory_sources ms
                    JOIN files f ON f.id = ms.file_id
                    WHERE ms.memory_id = m.id AND f.relative_path LIKE ?
                )
                """
            )
            params.append(f"%{source_path.strip()}%")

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
            "created_desc": "m.created_at DESC, m.importance DESC",
            "importance_desc": "m.importance DESC, m.updated_at DESC",
            "relevance": "rank_score ASC, m.importance DESC, m.updated_at DESC" if q_clean else "m.importance DESC, m.updated_at DESC",
        }
        order_sql = order_map.get(sort, order_map["updated_desc"])

        with self.db.read_only() as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM memories m {join_fts} WHERE {where_sql}",
                    params,
                ).fetchone()["cnt"]
            )
            rows = conn.execute(
                f"""
                SELECT m.*, {rank_select}
                FROM memories m
                {join_fts}
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

            if not rows:
                return {"items": [], "total": total}

            mem_ids = [r["id"] for r in rows]
            ph = ",".join("?" for _ in mem_ids)
            src_rows = conn.execute(
                f"""
                SELECT ms.*, f.relative_path, f.file_hash AS current_file_hash, f.modified_at AS file_modified_at
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id IN ({ph})
                """,
                mem_ids,
            ).fetchall()

        sources_by_mem: dict[str, list[dict[str, Any]]] = {}
        for sr in src_rows:
            sources_by_mem.setdefault(sr["memory_id"], []).append(dict(sr))

        items = []
        for r in rows:
            m = dict(r)
            m["sources"] = sources_by_mem.get(m["id"], [])
            items.append(m)
        return {"items": items, "total": total}

    def get_knowledge_relationships(self, project_id: str, memory_id: str) -> dict[str, Any] | None:
        """Return explicit relations, shared-source related memories, and linked source files."""
        with self.db.read_only() as conn:
            mem = conn.execute(
                "SELECT id, project_id, category, title FROM memories WHERE id = ? AND project_id = ?",
                (memory_id, project_id),
            ).fetchone()
            if not mem:
                return None

            src_files = conn.execute(
                """
                SELECT f.id AS file_id, f.relative_path, f.language, f.file_hash, f.modified_at, ms.source_hash, ms.source_location
                FROM memory_sources ms
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE ms.memory_id = ?
                """,
                (memory_id,),
            ).fetchall()

            explicit_rels = conn.execute(
                """
                SELECT mr.relation_type, m.id, m.title, m.category, m.source_type, m.freshness, m.provenance_status
                FROM memory_relations mr
                JOIN memories m ON m.id = CASE
                    WHEN mr.source_memory_id = ? THEN mr.target_memory_id
                    ELSE mr.source_memory_id
                END
                WHERE (mr.source_memory_id = ? OR mr.target_memory_id = ?) AND m.project_id = ?
                LIMIT 25
                """,
                (memory_id, memory_id, memory_id, project_id),
            ).fetchall()

            file_ids = [r["file_id"] for r in src_files if r["file_id"]]
            shared_source_mems: list[Any] = []
            if file_ids:
                ph = ",".join("?" for _ in file_ids)
                shared_source_mems = conn.execute(
                    f"""
                    SELECT DISTINCT m.id, m.title, m.category, m.source_type, m.freshness, m.provenance_status
                    FROM memory_sources ms
                    JOIN memories m ON m.id = ms.memory_id
                    WHERE ms.file_id IN ({ph}) AND m.project_id = ? AND m.id != ?
                    ORDER BY m.importance DESC, m.updated_at DESC
                    LIMIT 25
                    """,
                    [*file_ids, project_id, memory_id],
                ).fetchall()

        return {
            "memory_id": memory_id,
            "source_files": [dict(r) for r in src_files],
            "explicit_relations": [dict(r) for r in explicit_rels],
            "shared_source_memories": [dict(r) for r in shared_source_mems],
        }

    def get_knowledge_by_source_file(self, project_id: str, file_id: str) -> dict[str, Any] | None:
        """Return source file info and all knowledge/memories linked to it."""
        with self.db.read_only() as conn:
            frow = conn.execute(
                "SELECT id, relative_path, language, file_hash, modified_at, indexed_at FROM files WHERE id = ? AND project_id = ?",
                (file_id, project_id),
            ).fetchone()
            if not frow:
                return None
            rows = conn.execute(
                """
                SELECT m.*
                FROM memories m
                JOIN memory_sources ms ON ms.memory_id = m.id
                WHERE m.project_id = ? AND ms.file_id = ?
                ORDER BY m.importance DESC, m.updated_at DESC
                """,
                (project_id, file_id),
            ).fetchall()
        return {"file": dict(frow), "items": [dict(r) for r in rows]}

    @staticmethod
    def _get_sources(conn: Any, memory_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT ms.*, f.relative_path, f.file_hash AS current_file_hash, f.status AS file_status, f.modified_at AS file_modified_at
            FROM memory_sources ms
            LEFT JOIN files f ON f.id = ms.file_id
            WHERE ms.memory_id = ?
            """,
            (memory_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _get_feedback(conn: Any, memory_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM memory_feedback WHERE memory_id = ? ORDER BY created_at DESC",
            (memory_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_knowledge_graph(
        self,
        project_id: str,
        *,
        limit: int = 5000,
    ) -> dict[str, Any]:
        """Batch-load all project knowledge nodes and real evidence-backed edges."""
        bounded_limit = max(1, min(5000, limit))
        with self.db.read_only() as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM memories WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            total_count = int(total_row["cnt"]) if total_row else 0

            mem_rows = conn.execute(
                """
                SELECT id, project_id, category, title, source_type, freshness,
                       provenance_status, confidence, importance, created_at, updated_at
                FROM memories
                WHERE project_id = ?
                ORDER BY importance DESC, updated_at DESC
                LIMIT ?
                """,
                (project_id, bounded_limit),
            ).fetchall()

            nodes_by_id: dict[str, dict[str, Any]] = {}
            for r in mem_rows:
                d = dict(r)
                d["source_files"] = []
                d["source_file_ids"] = []
                nodes_by_id[d["id"]] = d

            if not nodes_by_id:
                return {"nodes": [], "edges": [], "total_count": total_count, "truncated": False}

            src_rows = conn.execute(
                """
                SELECT ms.memory_id, ms.file_id, f.relative_path
                FROM memory_sources ms
                JOIN memories m ON m.id = ms.memory_id
                LEFT JOIN files f ON f.id = ms.file_id
                WHERE m.project_id = ?
                """,
                (project_id,),
            ).fetchall()

            by_file_key: dict[str, tuple[str, list[str]]] = {}
            for sr in src_rows:
                mid = sr["memory_id"]
                if mid not in nodes_by_id:
                    continue
                fid = sr["file_id"]
                rel = sr["relative_path"]
                if rel and rel not in nodes_by_id[mid]["source_files"]:
                    nodes_by_id[mid]["source_files"].append(rel)
                if fid and fid not in nodes_by_id[mid]["source_file_ids"]:
                    nodes_by_id[mid]["source_file_ids"].append(fid)
                fkey = fid or (f"path:{rel}" if rel else None)
                if fkey:
                    if fkey not in by_file_key:
                        by_file_key[fkey] = (rel or fid or "", [])
                    if mid not in by_file_key[fkey][1]:
                        by_file_key[fkey][1].append(mid)

            rel_rows = conn.execute(
                """
                SELECT mr.source_memory_id, mr.target_memory_id, mr.relation_type
                FROM memory_relations mr
                JOIN memories m1 ON m1.id = mr.source_memory_id
                JOIN memories m2 ON m2.id = mr.target_memory_id
                WHERE m1.project_id = ? AND m2.project_id = ?
                """,
                (project_id, project_id),
            ).fetchall()

        edges: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str, str]] = set()

        for rr in rel_rows:
            s_id = rr["source_memory_id"]
            t_id = rr["target_memory_id"]
            if s_id not in nodes_by_id or t_id not in nodes_by_id or s_id == t_id:
                continue
            rtype = rr["relation_type"] or "related"
            key = (s_id, t_id, rtype)
            if key not in seen_pairs:
                seen_pairs.add(key)
                edges.append(
                    {
                        "source": s_id,
                        "target": t_id,
                        "relation_type": rtype,
                        "origin": "explicit_relation",
                        "evidence": "",
                    }
                )

        seen_shared: set[tuple[str, str]] = set()
        for _fkey, (label, mids) in by_file_key.items():
            if len(mids) < 2:
                continue
            if len(mids) <= 15:
                for i in range(len(mids)):
                    for j in range(i + 1, len(mids)):
                        a, b = (mids[i], mids[j]) if mids[i] < mids[j] else (mids[j], mids[i])
                        if (a, b) in seen_shared:
                            continue
                        seen_shared.add((a, b))
                        edges.append(
                            {
                                "source": a,
                                "target": b,
                                "relation_type": "shared_source",
                                "origin": "shared_source",
                                "evidence": label,
                            }
                        )
            else:
                hub = mids[0]
                for other in mids[1:]:
                    a, b = (hub, other) if hub < other else (other, hub)
                    if (a, b) not in seen_shared:
                        seen_shared.add((a, b))
                        edges.append(
                            {
                                "source": a,
                                "target": b,
                                "relation_type": "shared_source",
                                "origin": "shared_source",
                                "evidence": label,
                            }
                        )

        return {
            "nodes": list(nodes_by_id.values()),
            "edges": edges,
            "total_count": total_count,
            "truncated": total_count > len(nodes_by_id),
        }

    # ------------------------------------------------------------------
    # M8.4 Phase 2: Memory Version History
    # ------------------------------------------------------------------

    def list_versions(self, project_id: str, memory_id: str) -> list[dict[str, Any]]:
        """List all recorded versions of a project-scoped memory."""
        with self.db.read_only() as conn:
            mem = conn.execute(
                "SELECT id FROM memories WHERE id = ? AND project_id = ?",
                (memory_id, project_id),
            ).fetchone()
            if not mem:
                return []
            rows = conn.execute(
                "SELECT * FROM memory_versions WHERE memory_id = ? AND project_id = ? ORDER BY version_number ASC",
                (memory_id, project_id),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["source_references"] = json.loads(d.pop("source_references_json", "[]") or "[]")
            out.append(d)
        return out

    def get_version(self, project_id: str, memory_id: str, version_number: int) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT * FROM memory_versions
                WHERE memory_id = ? AND project_id = ? AND version_number = ?
                """,
                (memory_id, project_id, version_number),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["source_references"] = json.loads(d.pop("source_references_json", "[]") or "[]")
        return d

    def compare_versions(
        self,
        project_id: str,
        memory_id: str,
        version_a: int,
        version_b: int,
    ) -> dict[str, Any]:
        va = self.get_version(project_id, memory_id, version_a)
        vb = self.get_version(project_id, memory_id, version_b)
        if not va or not vb:
            raise ValueError(f"Version {version_a} or {version_b} not found for memory '{memory_id}'")
        return {
            "memory_id": memory_id,
            "project_id": project_id,
            "version_a": va,
            "version_b": vb,
            "changes": {
                "title_changed": va["title"] != vb["title"],
                "category_changed": va["category"] != vb["category"],
                "content_changed": va["content"] != vb["content"],
                "hash_changed": va["content_hash"] != vb["content_hash"],
                "sources_changed": va["source_references"] != vb["source_references"],
            },
        }

    def get_version_at_time(self, project_id: str, memory_id: str, timestamp: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                """
                SELECT * FROM memory_versions
                WHERE memory_id = ? AND project_id = ? AND created_at <= ?
                ORDER BY version_number DESC
                LIMIT 1
                """,
                (memory_id, project_id, timestamp),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["source_references"] = json.loads(d.pop("source_references_json", "[]") or "[]")
        return d

    # ------------------------------------------------------------------
    # M8.4 Phase 3: Explicit Stale-Memory Revalidation
    # ------------------------------------------------------------------

    def revalidate_memory(
        self,
        project_id: str,
        memory_id: str,
        *,
        outcome: str,
        rationale: str = "",
        actor: str = "agent",
        updated_content: str | None = None,
        superseding_memory_id: str | None = None,
    ) -> dict[str, Any]:
        """Explicitly revalidate a memory without silently overwriting historical evidence."""
        allowed = {"confirmed", "updated", "superseded", "archived", "unresolved"}
        if outcome not in allowed:
            raise ValueError(f"Invalid revalidation outcome '{outcome}'. Allowed: {sorted(allowed)}")

        current = self.get_by_id(memory_id)
        if not current or current.get("project_id") != project_id:
            raise ValueError(f"Memory '{memory_id}' not found in project '{project_id}'")

        prev_prov = current.get("provenance_status", "unverified")
        evidence = current.get("source_verification", [])
        now = utc_now_iso()

        if outcome == "updated":
            if not updated_content or not updated_content.strip():
                raise ValueError("updated_content is required when outcome='updated'")
            self.update_explicit(
                project_id,
                memory_id,
                content=updated_content.strip(),
                update_reason=rationale or "Revalidated and updated",
            )
        elif outcome == "confirmed":
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE memory_sources
                    SET source_hash = COALESCE(
                        (SELECT f.file_hash FROM files f WHERE f.id = memory_sources.file_id),
                        source_hash
                    )
                    WHERE memory_id = ? AND file_id IS NOT NULL
                    """,
                    (memory_id,),
                )
                conn.execute(
                    "UPDATE memories SET freshness = 'current', provenance_status = 'verified', updated_at = ? WHERE id = ? AND project_id = ?",
                    (now, memory_id, project_id),
                )
        elif outcome == "superseded":
            if superseding_memory_id:
                self.supersede_memory(project_id, memory_id, superseding_memory_id, rationale=rationale)
            else:
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE memories SET freshness = 'stale', provenance_status = 'superseded', updated_at = ? WHERE id = ? AND project_id = ?",
                        (now, memory_id, project_id),
                    )
        elif outcome == "archived":
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE memories SET freshness = 'archived', provenance_status = 'archived', updated_at = ? WHERE id = ? AND project_id = ?",
                    (now, memory_id, project_id),
                )

        versions = self.list_versions(project_id, memory_id)
        cur_vid = versions[-1]["id"] if versions else None
        rev_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO memory_revalidations (
                    id, memory_id, project_id, version_id, previous_provenance_status,
                    outcome, rationale, actor, evidence_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rev_id,
                    memory_id,
                    project_id,
                    cur_vid,
                    prev_prov,
                    outcome,
                    rationale,
                    actor,
                    json.dumps(evidence),
                    now,
                ),
            )
        return {
            "revalidation_id": rev_id,
            "memory_id": memory_id,
            "version_id": cur_vid,
            "previous_provenance_status": prev_prov,
            "outcome": outcome,
            "rationale": rationale,
            "actor": actor,
            "evidence": evidence,
            "revalidated_at": now,
        }

    # ------------------------------------------------------------------
    # M8.4 Phase 4: Decision Supersession & Conflict Detection
    # ------------------------------------------------------------------

    def supersede_memory(
        self,
        project_id: str,
        old_memory_id: str,
        new_memory_id: str,
        *,
        rationale: str = "",
    ) -> dict[str, Any]:
        if old_memory_id == new_memory_id:
            raise ValueError("A memory cannot supersede itself.")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            old_m = conn.execute("SELECT id, project_id FROM memories WHERE id = ?", (old_memory_id,)).fetchone()
            new_m = conn.execute("SELECT id, project_id FROM memories WHERE id = ?", (new_memory_id,)).fetchone()
            if not old_m or old_m["project_id"] != project_id:
                raise ValueError(f"Old memory '{old_memory_id}' not found in project '{project_id}'")
            if not new_m or new_m["project_id"] != project_id:
                raise ValueError(f"New memory '{new_memory_id}' not found in project '{project_id}'")

            conn.execute(
                "UPDATE memories SET freshness = 'stale', provenance_status = 'superseded', updated_at = ? WHERE id = ?",
                (now, old_memory_id),
            )
            conn.execute(
                "INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type) VALUES (?, ?, ?, 'supersedes')",
                (str(uuid.uuid4()), new_memory_id, old_memory_id),
            )
            conn.execute(
                "INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type) VALUES (?, ?, ?, 'superseded_by')",
                (str(uuid.uuid4()), old_memory_id, new_memory_id),
            )
            if rationale:
                conn.execute(
                    "INSERT INTO memory_feedback (id, memory_id, feedback_type, explanation, created_at) VALUES (?, ?, 'outdated', ?, ?)",
                    (str(uuid.uuid4()), old_memory_id, rationale, now),
                )
        return {
            "project_id": project_id,
            "old_memory_id": old_memory_id,
            "new_memory_id": new_memory_id,
            "status": "superseded",
            "rationale": rationale,
        }

    def fast_conflicts_for_memories(self, project_id: str, memory_ids: list[str]) -> list[dict[str, Any]]:
        """Fast conflict lookup for retrieved memories: O(k) explicit edges + O(k^2) heuristic contradictions on the retrieved slice."""
        uniq = list(dict.fromkeys(mid for mid in memory_ids if mid))
        if not uniq:
            return []
        ph = ",".join("?" for _ in uniq)
        with self.db.read_only() as conn:
            rows = conn.execute(
                f"""
                SELECT mr.source_memory_id, mr.target_memory_id,
                       m1.title AS title_a, m1.category AS cat_a,
                       m2.title AS title_b, m2.category AS cat_b
                FROM memory_relations mr
                JOIN memories m1 ON m1.id = mr.source_memory_id
                JOIN memories m2 ON m2.id = mr.target_memory_id
                WHERE m1.project_id = ? AND m2.project_id = ?
                  AND mr.relation_type = 'conflicts_with'
                  AND m1.provenance_status NOT IN ('superseded', 'archived')
                  AND m2.provenance_status NOT IN ('superseded', 'archived')
                  AND m1.freshness != 'archived' AND m2.freshness != 'archived'
                  AND (mr.source_memory_id IN ({ph}) OR mr.target_memory_id IN ({ph}))
                """,
                [project_id, project_id, *uniq, *uniq],
            ).fetchall()
            active_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT id, title, content, category, content_hash
                    FROM memories
                    WHERE project_id = ? AND id IN ({ph})
                      AND provenance_status NOT IN ('superseded', 'archived')
                      AND freshness != 'archived'
                      AND source_type != 'extracted'
                    """,
                    [project_id, *uniq],
                ).fetchall()
            ]

        conflicts: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()
        for r in rows:
            pair = tuple(sorted((r["source_memory_id"], r["target_memory_id"])))
            seen_pairs.add(pair)
            conflicts.append(
                {
                    "conflict_type": "direct_contradiction",
                    "source": "explicit_relation",
                    "memory_a": {"id": r["source_memory_id"], "title": r["title_a"], "category": r["cat_a"]},
                    "memory_b": {"id": r["target_memory_id"], "title": r["title_b"], "category": r["cat_b"]},
                    "reason": "Explicit conflicts_with relation recorded.",
                }
            )

        if len(active_rows) > 1:
            import re
            contradiction_pairs = [
                ({"sqlite"}, {"postgresql", "postgres", "mysql", "mongodb"}),
                ({"rest"}, {"graphql", "grpc"}),
                ({"sync", "synchronous"}, {"async", "asynchronous"}),
                ({"enable", "enabled", "required", "must"}, {"disable", "disabled", "forbidden", "never"}),
            ]

            def _tokens(text: str) -> set[str]:
                return {t for t in re.findall(r"[a-z0-9_]{3,}", text.lower()) if t not in {"the", "and", "for", "with", "that", "this", "from", "use"}}

            token_cache = [_tokens(f"{r['title']} {r['content']}") for r in active_rows]
            for i in range(len(active_rows)):
                for j in range(i + 1, len(active_rows)):
                    a, b = active_rows[i], active_rows[j]
                    pair = tuple(sorted((a["id"], b["id"])))
                    if pair in seen_pairs:
                        continue
                    ta, tb = token_cache[i], token_cache[j]
                    if not ta or not tb:
                        continue
                    jaccard = len(ta & tb) / len(ta | tb)
                    if a["category"] == b["category"] and jaccard >= 0.3:
                        contra = any(
                            ((ta & s1) and (tb & s2)) or ((ta & s2) and (tb & s1))
                            for s1, s2 in contradiction_pairs
                        )
                        if contra:
                            seen_pairs.add(pair)
                            conflicts.append(
                                {
                                    "conflict_type": "direct_contradiction",
                                    "source": "heuristic_detector",
                                    "memory_a": {"id": a["id"], "title": a["title"], "category": a["category"]},
                                    "memory_b": {"id": b["id"], "title": b["title"], "category": b["category"]},
                                    "reason": "Incompatible technical/policy terms within the same category and overlapping scope.",
                                }
                            )
        return conflicts

    def detect_conflicts(self, project_id: str) -> dict[str, Any]:
        """Detect exact duplicates, direct contradictions, semantically similar pairs, and explicit conflicts."""
        contradiction_pairs = [
            ({"sqlite"}, {"postgresql", "postgres", "mysql", "mongodb"}),
            ({"rest"}, {"graphql", "grpc"}),
            ({"sync", "synchronous"}, {"async", "asynchronous"}),
            ({"enable", "enabled", "required", "must"}, {"disable", "disabled", "forbidden", "never"}),
        ]
        with self.db.read_only() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM memories WHERE project_id = ? AND provenance_status NOT IN ('superseded', 'archived') AND freshness != 'archived' ORDER BY updated_at DESC",
                    (project_id,),
                ).fetchall()
            ]
            rel_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT mr.source_memory_id, mr.target_memory_id, mr.relation_type
                    FROM memory_relations mr
                    JOIN memories m1 ON m1.id = mr.source_memory_id
                    JOIN memories m2 ON m2.id = mr.target_memory_id
                    WHERE m1.project_id = ? AND m2.project_id = ? AND mr.relation_type = 'conflicts_with'
                    """,
                    (project_id, project_id),
                ).fetchall()
            ]

        explicit_pairs = {tuple(sorted((r["source_memory_id"], r["target_memory_id"]))) for r in rel_rows}
        by_id = {r["id"]: r for r in rows}

        def _tokens(text: str) -> set[str]:
            import re
            return {t for t in re.findall(r"[a-z0-9_]{3,}", text.lower()) if t not in {"the", "and", "for", "with", "that", "this", "from", "use"}}

        conflicts: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()

        for a_id, b_id in explicit_pairs:
            if a_id in by_id and b_id in by_id:
                seen_pairs.add((a_id, b_id))
                conflicts.append(
                    {
                        "conflict_type": "direct_contradiction",
                        "source": "explicit_relation",
                        "memory_a": {"id": a_id, "title": by_id[a_id]["title"], "category": by_id[a_id]["category"]},
                        "memory_b": {"id": b_id, "title": by_id[b_id]["title"], "category": by_id[b_id]["category"]},
                        "reason": "Explicit conflicts_with relation recorded.",
                    }
                )

        active = [r for r in rows if r.get("source_type") != "extracted"]
        for i in range(len(active)):
            for j in range(i + 1, len(active)):
                a, b = active[i], active[j]
                pair = tuple(sorted((a["id"], b["id"])))
                if pair in seen_pairs:
                    continue
                if a.get("content_hash") and a.get("content_hash") == b.get("content_hash"):
                    seen_pairs.add(pair)
                    conflicts.append(
                        {
                            "conflict_type": "exact_duplicate",
                            "source": "content_hash",
                            "memory_a": {"id": a["id"], "title": a["title"], "category": a["category"]},
                            "memory_b": {"id": b["id"], "title": b["title"], "category": b["category"]},
                            "reason": "Identical canonical content_hash.",
                        }
                    )
                    continue
                ta = _tokens(f"{a['title']} {a['content']}")
                tb = _tokens(f"{b['title']} {b['content']}")
                if not ta or not tb:
                    continue
                jaccard = len(ta & tb) / len(ta | tb)
                if a["category"] == b["category"] and jaccard >= 0.3:
                    contra = any(
                        ((ta & s1) and (tb & s2)) or ((ta & s2) and (tb & s1))
                        for s1, s2 in contradiction_pairs
                    )
                    if contra:
                        seen_pairs.add(pair)
                        conflicts.append(
                            {
                                "conflict_type": "direct_contradiction",
                                "source": "heuristic_detector",
                                "memory_a": {"id": a["id"], "title": a["title"], "category": a["category"]},
                                "memory_b": {"id": b["id"], "title": b["title"], "category": b["category"]},
                                "reason": "Incompatible technical/policy terms within the same category and overlapping scope.",
                            }
                        )
                    elif jaccard >= 0.65:
                        seen_pairs.add(pair)
                        conflicts.append(
                            {
                                "conflict_type": "semantically_similar",
                                "source": "heuristic_detector",
                                "memory_a": {"id": a["id"], "title": a["title"], "category": a["category"]},
                                "memory_b": {"id": b["id"], "title": b["title"], "category": b["category"]},
                                "reason": f"High lexical overlap (jaccard={jaccard:.2f}); review for consolidation.",
                            }
                        )

        return {
            "project_id": project_id,
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        }

    def resolve_memory_conflict(
        self,
        project_id: str,
        memory_a_id: str,
        memory_b_id: str,
        *,
        resolution: str,
        winning_memory_id: str | None = None,
        rationale: str = "",
    ) -> dict[str, Any]:
        allowed = {"confirm_both", "supersede", "archive_one", "leave_unresolved"}
        if resolution not in allowed:
            raise ValueError(f"Invalid conflict resolution '{resolution}'. Allowed: {sorted(allowed)}")

        ma = self.get_by_id(memory_a_id)
        mb = self.get_by_id(memory_b_id)
        if not ma or ma.get("project_id") != project_id or not mb or mb.get("project_id") != project_id:
            raise ValueError("Both memories must exist in the specified project.")

        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM memory_relations WHERE relation_type = 'conflicts_with' AND ((source_memory_id = ? AND target_memory_id = ?) OR (source_memory_id = ? AND target_memory_id = ?))",
                (memory_a_id, memory_b_id, memory_b_id, memory_a_id),
            )
            if resolution == "leave_unresolved":
                conn.execute(
                    "INSERT INTO memory_relations (id, source_memory_id, target_memory_id, relation_type) VALUES (?, ?, ?, 'conflicts_with')",
                    (str(uuid.uuid4()), memory_a_id, memory_b_id),
                )
                conn.execute(
                    "UPDATE memories SET provenance_status = 'conflicting' WHERE id IN (?, ?)",
                    (memory_a_id, memory_b_id),
                )

        if resolution == "supersede":
            if winning_memory_id not in (memory_a_id, memory_b_id):
                raise ValueError("winning_memory_id must be either memory_a_id or memory_b_id for supersede.")
            loser = memory_b_id if winning_memory_id == memory_a_id else memory_a_id
            self.supersede_memory(project_id, loser, winning_memory_id, rationale=rationale)
        elif resolution == "archive_one":
            loser = memory_b_id if winning_memory_id == memory_a_id else memory_a_id
            self.revalidate_memory(project_id, loser, outcome="archived", rationale=rationale)
        elif resolution == "confirm_both":
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE memories SET provenance_status = 'verified' WHERE id IN (?, ?) AND provenance_status = 'conflicting'",
                    (memory_a_id, memory_b_id),
                )

        return {
            "project_id": project_id,
            "memory_a_id": memory_a_id,
            "memory_b_id": memory_b_id,
            "resolution": resolution,
            "winning_memory_id": winning_memory_id,
            "rationale": rationale,
        }

    # ------------------------------------------------------------------
    # M8.5 Phase 5 & 7: Safe Legacy Hash Migration & Lifecycle Automation
    # ------------------------------------------------------------------

    def migrate_legacy_hashes(
        self,
        project_id: str,
        *,
        dry_run: bool = True,
        migration_version: str = "m8.5-v1",
    ) -> dict[str, Any]:
        """Inspect or migrate legacy content_hash records without overwriting mismatches."""
        rows = self.list_by_project(project_id)
        now = utc_now_iso()

        report = {
            "project_id": project_id,
            "dry_run": dry_run,
            "migration_version": migration_version,
            "total_inspected": len(rows),
            "already_canonical": 0,
            "legacy_hashes_detected": 0,
            "canonical_hashes_migrated": 0,
            "content_mismatches": 0,
            "stale_provenance": 0,
            "missing_evidence": 0,
            "unresolved_records": 0,
            "migration_failures": 0,
            "eligible_ids": [],
            "mismatch_ids": [],
        }

        to_migrate: list[tuple[str, str, str, str]] = []
        for m in rows:
            mid = m["id"]
            stored = m.get("content_hash") or ""
            canonical = compute_content_hash(m.get("category", ""), m.get("title", ""), m.get("content", ""))
            legacy_extracted = hashlib.sha256(f"{m.get('category', '')}|{m.get('content', '')}".encode("utf-8")).hexdigest()

            prov = m.get("provenance_status", "unverified")
            if prov in ("stale", "stale_evidence"):
                report["stale_provenance"] += 1
            elif prov == "missing":
                report["missing_evidence"] += 1
            elif prov == "unverified":
                report["unresolved_records"] += 1

            if stored == canonical:
                report["already_canonical"] += 1
            elif stored == "" or stored == legacy_extracted:
                report["legacy_hashes_detected"] += 1
                report["eligible_ids"].append(mid)
                to_migrate.append((mid, stored, canonical, prov))
            else:
                report["content_mismatches"] += 1
                report["mismatch_ids"].append(mid)

        if not dry_run and to_migrate:
            with self.db.transaction() as conn:
                for mid, orig_h, new_h, prov in to_migrate:
                    conn.execute(
                        "UPDATE memories SET content_hash = ? WHERE id = ? AND project_id = ?",
                        (new_h, mid, project_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO memory_hash_migrations (
                            id, memory_id, project_id, original_hash, new_hash,
                            migration_version, status, provenance_status, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, 'migrated', ?, ?)
                        """,
                        (str(uuid.uuid4()), mid, project_id, orig_h, new_h, migration_version, prov, now),
                    )
                report["canonical_hashes_migrated"] = len(to_migrate)

        return report

    def get_knowledge_health_report(self, project_id: str) -> dict[str, Any]:
        """Generate non-destructive maintenance recommendations for project knowledge."""
        mems = self.list_by_project(project_id)
        conflicts_res = self.detect_conflicts(project_id)
        conflict_ids = {
            c["memory_a"]["id"] for c in conflicts_res["conflicts"]
        } | {
            c["memory_b"]["id"] for c in conflicts_res["conflicts"]
        }

        recommendations: list[dict[str, Any]] = []
        counts = {"revalidate": 0, "update": 0, "supersede": 0, "archive": 0, "review": 0, "retain": 0}

        for m in mems:
            mid = m["id"]
            prov = m.get("provenance_status", "unverified")
            integ = m.get("content_integrity", "missing")
            fresh = m.get("freshness", "current")
            action = "retain"
            reasons: list[str] = []

            if mid in conflict_ids:
                action = "review"
                reasons.append("Involved in duplicate or contradictory memory pair.")
            elif prov in ("stale", "stale_evidence") or fresh == "stale":
                action = "revalidate"
                reasons.append("Source evidence has changed since memory was recorded.")
            elif prov == "missing":
                action = "archive" if m.get("source_type") == "extracted" else "revalidate"
                reasons.append("Referenced source file is missing from indexed project.")
            elif prov == "superseded":
                action = "retain"
                reasons.append("Historical superseded decision; retain for audit trail.")
            elif integ in ("missing", "mismatch"):
                action = "review"
                reasons.append(f"Content integrity status is '{integ}'.")

            counts[action] += 1
            if action != "retain":
                recommendations.append(
                    {
                        "memory_id": mid,
                        "title": m["title"],
                        "category": m["category"],
                        "recommended_action": action,
                        "reasons": reasons,
                        "provenance_status": prov,
                        "content_integrity": integ,
                    }
                )

        return {
            "project_id": project_id,
            "total_memories": len(mems),
            "non_destructive": True,
            "summary": counts,
            "recommendations": recommendations,
        }
