"""File and file summary repository with FTS5 index synchronization."""

from __future__ import annotations

import uuid
from typing import Any

from context_memory.storage.database import Database, utc_now_iso


class FileRepository:
    """Manages indexed files, summaries, and FTS5 file summary search."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._token_cache: dict[str, int] = {}

    def get_by_project(self, project_id: str, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self.db.read_only() as conn:
            if include_deleted:
                rows = conn.execute(
                    "SELECT * FROM files WHERE project_id = ? ORDER BY relative_path",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM files WHERE project_id = ? AND status != 'deleted' ORDER BY relative_path",
                    (project_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_by_relative_path(self, project_id: str, relative_path: str) -> dict[str, Any] | None:
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE project_id = ? AND relative_path = ?",
                (project_id, relative_path),
            ).fetchone()
            return dict(row) if row else None

    def get_ids_by_relative_paths(self, project_id: str, relative_paths: list[str]) -> dict[str, str]:
        """Targeted indexed lookup of file IDs for a list of relative paths."""
        uniq = list(dict.fromkeys(p for p in relative_paths if p))
        if not uniq:
            return {}
        result: dict[str, str] = {}
        with self.db.read_only() as conn:
            for i in range(0, len(uniq), 500):
                chunk = uniq[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT id, relative_path
                    FROM files
                    WHERE project_id = ? AND status = 'indexed' AND relative_path IN ({placeholders})
                    """,
                    [project_id, *chunk],
                ).fetchall()
                for r in rows:
                    result[r["relative_path"]] = r["id"]
        return result

    def upsert_file_and_summary(
        self,
        project_id: str,
        relative_path: str,
        file_hash: str,
        language: str,
        file_size: int,
        modified_at: str,
        summary: str,
        config_hash: str = "",
        is_new: bool | None = None,
    ) -> dict[str, Any]:
        """Insert or update a file record, its summary, and its FTS5 entry atomically."""
        now = utc_now_iso()
        summary_tokens = max(1, (len(summary) + 3) // 4) if summary else 0
        self._token_cache.pop(project_id, None)
        with self.db.transaction() as conn:
            existing = None
            if is_new is not True:
                existing = conn.execute(
                    "SELECT id FROM files WHERE project_id = ? AND relative_path = ?",
                    (project_id, relative_path),
                ).fetchone()

            if existing:
                file_id = existing["id"]
                conn.execute(
                    """
                    UPDATE files
                    SET file_hash = ?, language = ?, file_size = ?, modified_at = ?,
                        indexed_at = ?, status = 'indexed', latest_summary_tokens = ?
                    WHERE id = ?
                    """,
                    (file_hash, language, file_size, modified_at, now, summary_tokens, file_id),
                )
                ver_row = conn.execute(
                    "SELECT COALESCE(MAX(summary_version), 0) AS max_ver FROM file_summaries WHERE file_id = ?",
                    (file_id,),
                ).fetchone()
                next_ver = int(ver_row["max_ver"]) + 1
            else:
                file_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO files (
                        id, project_id, relative_path, file_hash, language,
                        file_size, modified_at, indexed_at, status, latest_summary_tokens
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'indexed', ?)
                    """,
                    (file_id, project_id, relative_path, file_hash, language, file_size, modified_at, now, summary_tokens),
                )
                next_ver = 1

            summary_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO file_summaries (id, file_id, summary, summary_version, source_hash, config_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (summary_id, file_id, summary, next_ver, file_hash, config_hash, now),
            )

            if existing is not None:
                conn.execute("DELETE FROM file_summaries_fts WHERE file_id = ?", (file_id,))
            conn.execute(
                """
                INSERT INTO file_summaries_fts (file_id, project_id, relative_path, summary)
                VALUES (?, ?, ?, ?)
                """,
                (file_id, project_id, relative_path, summary),
            )

            return {
                "id": file_id,
                "project_id": project_id,
                "relative_path": relative_path,
                "file_hash": file_hash,
                "language": language,
                "file_size": file_size,
                "modified_at": modified_at,
                "indexed_at": now,
                "status": "indexed",
                "latest_summary_tokens": summary_tokens,
            }

    def mark_deleted(self, project_id: str, relative_path: str) -> str | None:
        """Mark a file as deleted and remove its FTS5 summary entry. Returns file_id if found."""
        now = utc_now_iso()
        self._token_cache.pop(project_id, None)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM files WHERE project_id = ? AND relative_path = ?",
                (project_id, relative_path),
            ).fetchone()
            if not row:
                return None
            file_id = row["id"]
            conn.execute(
                "UPDATE files SET status = 'deleted', indexed_at = ? WHERE id = ?",
                (now, file_id),
            )
            conn.execute("DELETE FROM file_summaries_fts WHERE file_id = ?", (file_id,))
            return str(file_id)

    def get_latest_summaries(self, project_id: str, file_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Return latest summary for active files in a project."""
        with self.db.read_only() as conn:
            if file_ids is not None:
                if not file_ids:
                    return []
                placeholders = ",".join("?" for _ in file_ids)
                query = f"""
                    SELECT f.id AS file_id, f.relative_path, f.language, f.file_hash, f.modified_at,
                           fs.summary, fs.summary_version, fs.source_hash, fs.config_hash,
                           fs.created_at AS summary_created_at
                    FROM files f
                    JOIN file_summaries fs ON fs.file_id = f.id
                    WHERE f.project_id = ? AND f.status = 'indexed'
                      AND f.id IN ({placeholders})
                      AND fs.summary_version = (
                          SELECT MAX(fs2.summary_version) FROM file_summaries fs2 WHERE fs2.file_id = f.id
                      )
                """
                rows = conn.execute(query, [project_id, *file_ids]).fetchall()
            else:
                query = """
                    SELECT f.id AS file_id, f.relative_path, f.language, f.file_hash, f.modified_at,
                           fs.summary, fs.summary_version, fs.source_hash, fs.config_hash,
                           fs.created_at AS summary_created_at
                    FROM files f
                    JOIN file_summaries fs ON fs.file_id = f.id
                    WHERE f.project_id = ? AND f.status = 'indexed'
                      AND fs.summary_version = (
                          SELECT MAX(fs2.summary_version) FROM file_summaries fs2 WHERE fs2.file_id = f.id
                      )
                    ORDER BY f.relative_path
                """
                rows = conn.execute(query, (project_id,)).fetchall()
            return [dict(r) for r in rows]

    def count_by_status(self, project_id: str) -> dict[str, int]:
        with self.db.read_only() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM files WHERE project_id = ? GROUP BY status",
                (project_id,),
            ).fetchall()
            return {row["status"]: int(row["cnt"]) for row in rows}

    def count_by_language(self, project_id: str) -> list[dict[str, Any]]:
        """Return indexed file counts grouped by language, descending."""
        with self.db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT language, COUNT(*) AS cnt
                FROM files
                WHERE project_id = ? AND status = 'indexed'
                GROUP BY language
                ORDER BY cnt DESC, language ASC
                """,
                (project_id,),
            ).fetchall()
            return [{"language": r["language"], "count": int(r["cnt"])} for r in rows]

    def count_failed_jobs(self, project_id: str) -> int:
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM indexing_jobs WHERE project_id = ? AND status = 'failed'",
                (project_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def estimate_total_summary_tokens(self, project_id: str) -> int:
        """Compute total indexed summary tokens in SQLite with write-invalidated cache."""
        cached = self._token_cache.get(project_id)
        if cached is not None:
            return cached
        with self.db.read_only() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(latest_summary_tokens), 0) AS total FROM files WHERE project_id = ? AND status = 'indexed'",
                (project_id,),
            ).fetchone()
            val = int(row["total"]) if row else 0
            self._token_cache[project_id] = val
            return val

    def get_duplicate_paths_map(self, project_id: str, file_hashes: list[str]) -> dict[str, list[str]]:
        """Return mapping of file_hash -> all active relative_paths in project with that hash."""
        uniq = list(dict.fromkeys(h for h in file_hashes if h))
        if not uniq:
            return {}
        placeholders = ",".join("?" for _ in uniq)
        with self.db.read_only() as conn:
            rows = conn.execute(
                f"""
                SELECT file_hash, relative_path
                FROM files
                WHERE project_id = ? AND status = 'indexed' AND file_hash IN ({placeholders})
                ORDER BY relative_path
                """,
                [project_id, *uniq],
            ).fetchall()
        mapping: dict[str, list[str]] = {}
        for r in rows:
            mapping.setdefault(r["file_hash"], []).append(r["relative_path"])
        return mapping
