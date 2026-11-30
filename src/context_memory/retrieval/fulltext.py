"""Two-stage query-aware SQLite FTS5 full-text search scoped by project_id."""

from __future__ import annotations

from typing import Any

from context_memory.retrieval.query_planner import QueryPlan, analyze_query
from context_memory.storage.database import Database


def build_fts_query(raw_query: str, operator: str = "OR") -> str:
    """Convert arbitrary text into a safe FTS5 query of alphanumeric tokens."""
    plan = analyze_query(raw_query)
    if not plan.tokens:
        return ""
    sep = f" {operator} "
    return sep.join(f'"{tok}"' for tok in plan.tokens)


class FullTextSearch:
    """Query-aware, two-stage SQLite FTS5 search across memories and file summaries."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def search_memories(
        self,
        project_id: str,
        query: str,
        category: str | None = None,
        limit: int = 20,
        plan: QueryPlan | None = None,
    ) -> list[dict[str, Any]]:
        qplan = plan or analyze_query(query)
        if not qplan.tokens:
            return []

        hits: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _collect(fts_q: str, cap: int) -> None:
            for row in self._run_memories_fts(project_id, fts_q, category, cap):
                mid = row["id"]
                if mid not in seen:
                    seen.add(mid)
                    hits.append(row)

        # Stage 1: Multi-term AND intersection
        if len(qplan.tokens) >= 2:
            and_q = " AND ".join(f'"{t}"' for t in qplan.tokens[:8])
            _collect(and_q, limit)
            if len(hits) >= 5:
                return hits[:limit]

        # Stage 2: Identifier priority (prevents common words from drowning code symbols)
        if qplan.identifiers:
            id_q = " OR ".join(f'"{t}"' for t in qplan.identifiers)
            _collect(id_q, limit)
            if len(hits) >= 5 or qplan.intent == "identifier":
                return hits[:limit]

        # Stage 3: Controlled OR fallback over non-stopword terms
        if qplan.identifiers and hits:
            or_tokens = qplan.keywords
            rem = max(0, min(10, limit - len(hits)))
        else:
            or_tokens = qplan.tokens
            rem = limit
        if or_tokens and rem > 0:
            or_q = " OR ".join(f'"{t}"' for t in or_tokens[:8])
            _collect(or_q, rem)

        return hits[:limit]

    def _run_memories_fts(
        self,
        project_id: str,
        fts_query: str,
        category: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        scoped_query = f'project_id : "{project_id}" AND ({fts_query})'
        with self.db.read_only() as conn:
            if category:
                fts_rows = conn.execute(
                    """
                    SELECT memory_id, bm25(memories_fts) AS bm25_score
                    FROM memories_fts
                    WHERE memories_fts MATCH ?
                      AND project_id = ?
                      AND category = ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (scoped_query, project_id, category, limit),
                ).fetchall()
            else:
                fts_rows = conn.execute(
                    """
                    SELECT memory_id, bm25(memories_fts) AS bm25_score
                    FROM memories_fts
                    WHERE memories_fts MATCH ?
                      AND project_id = ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (scoped_query, project_id, limit),
                ).fetchall()

            if not fts_rows:
                return []

            score_by_id = {r["memory_id"]: float(r["bm25_score"]) for r in fts_rows}
            ids = list(score_by_id.keys())
            placeholders = ",".join("?" for _ in ids)
            mem_rows = conn.execute(
                f"SELECT * FROM memories WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
            mem_map = {r["id"]: dict(r) for r in mem_rows}
            ordered: list[dict[str, Any]] = []
            for mid in ids:
                if mid in mem_map:
                    item = mem_map[mid]
                    item["bm25_score"] = score_by_id[mid]
                    ordered.append(item)
            return ordered

    def search_file_summaries(
        self,
        project_id: str,
        query: str,
        limit: int = 20,
        plan: QueryPlan | None = None,
    ) -> list[dict[str, Any]]:
        qplan = plan or analyze_query(query)
        if not qplan.tokens:
            return []

        hits: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _collect(fts_q: str, cap: int) -> None:
            for row in self._run_files_fts(project_id, fts_q, cap):
                fid = row["file_id"]
                if fid not in seen:
                    seen.add(fid)
                    hits.append(row)

        # Stage 1: Multi-term AND intersection
        if len(qplan.tokens) >= 2:
            and_q = " AND ".join(f'"{t}"' for t in qplan.tokens[:8])
            _collect(and_q, limit)
            if len(hits) >= 5:
                return hits[:limit]

        # Stage 2: Identifier priority
        if qplan.identifiers:
            id_q = " OR ".join(f'"{t}"' for t in qplan.identifiers)
            _collect(id_q, limit)
            if len(hits) >= 5 or qplan.intent == "identifier":
                return hits[:limit]

        # Stage 3: Controlled OR fallback
        if qplan.identifiers and hits:
            or_tokens = qplan.keywords
            rem = max(0, min(10, limit - len(hits)))
        else:
            or_tokens = qplan.tokens
            rem = limit
        if or_tokens and rem > 0:
            or_q = " OR ".join(f'"{t}"' for t in or_tokens[:8])
            _collect(or_q, rem)

        return hits[:limit]

    def _run_files_fts(self, project_id: str, fts_query: str, limit: int) -> list[dict[str, Any]]:
        scoped_query = f'project_id : "{project_id}" AND ({fts_query})'
        with self.db.read_only() as conn:
            fts_rows = conn.execute(
                """
                SELECT file_id, summary, bm25(file_summaries_fts) AS bm25_score
                FROM file_summaries_fts
                WHERE file_summaries_fts MATCH ?
                  AND project_id = ?
                ORDER BY rank
                LIMIT ?
                """,
                (scoped_query, project_id, limit),
            ).fetchall()

            if not fts_rows:
                return []

            by_id = {r["file_id"]: r for r in fts_rows}
            ids = list(by_id.keys())
            placeholders = ",".join("?" for _ in ids)
            file_rows = conn.execute(
                f"""
                SELECT id, relative_path, language, file_hash, modified_at
                FROM files
                WHERE id IN ({placeholders}) AND status = 'indexed'
                """,
                ids,
            ).fetchall()
            fmap = {r["id"]: r for r in file_rows}
            ordered: list[dict[str, Any]] = []
            for fid in ids:
                frow = fmap.get(fid)
                if frow is not None:
                    fts_r = by_id[fid]
                    ordered.append(
                        {
                            "file_id": fid,
                            "relative_path": frow["relative_path"],
                            "language": frow["language"],
                            "file_hash": frow["file_hash"],
                            "source_hash": frow["file_hash"],
                            "modified_at": frow["modified_at"],
                            "summary": fts_r["summary"],
                            "bm25_score": float(fts_r["bm25_score"]),
                        }
                    )
            return ordered
