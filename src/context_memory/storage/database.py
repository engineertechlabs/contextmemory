"""SQLite database connection pooling, initialization, migrations, and nested transactions."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe local SQLite database manager with thread-local connection reuse."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialized = False
        self._closed = False
        self._init_lock = threading.Lock()
        self._conns_lock = threading.Lock()
        self._conns: dict[int, sqlite3.Connection] = {}
        self._local = threading.local()

    def _get_thread_conn(self) -> sqlite3.Connection:
        """Return a reusable, configured SQLite connection for the current thread."""
        if self._closed:
            raise RuntimeError("Database is closed")
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        self._local.conn = conn
        self._local.tx_depth = 0
        with self._conns_lock:
            self._conns[threading.get_ident()] = conn
        return conn

    def close_thread_connection(self) -> None:
        """Close the SQLite connection bound to the current thread, if any."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            with self._conns_lock:
                self._conns.pop(threading.get_ident(), None)
            try:
                conn.close()
            finally:
                self._local.conn = None
                self._local.tx_depth = 0

    def close(self) -> None:
        """Close all tracked thread-local SQLite connections."""
        self._closed = True
        with self._conns_lock:
            conns = list(self._conns.values())
            self._conns.clear()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._local.conn = None
        self._local.tx_depth = 0

    def backup(self, dest_path: Path) -> Path:
        """Create an online consistent SQLite backup at dest_path."""
        if not self._initialized:
            self.initialize()
        dest = Path(dest_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        src_conn = self._get_thread_conn()
        dst_conn = sqlite3.connect(str(dest), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
        return dest

    def restore(self, backup_path: Path) -> None:
        """Validate a backup file and restore it into this database."""
        src = Path(backup_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Backup file not found: {src}")
        check_conn = sqlite3.connect(str(src), timeout=30.0)
        try:
            res = check_conn.execute("PRAGMA integrity_check;").fetchone()
            if not res or res[0] != "ok":
                raise RuntimeError(f"Backup failed integrity_check: {res}")
        finally:
            check_conn.close()

        self.close()
        self._closed = False
        self._initialized = False
        src_conn = sqlite3.connect(str(src), timeout=30.0)
        dst_conn = self.connect()
        try:
            src_conn.backup(dst_conn)
        finally:
            src_conn.close()
            dst_conn.close()
        self.initialize()

    def integrity_check(self) -> dict[str, object]:
        """Run SQLite integrity_check, WAL checkpoint, and FTS5 index verification."""
        if not self._initialized:
            self.initialize()
        conn = self._get_thread_conn()
        ic = conn.execute("PRAGMA integrity_check;").fetchone()
        wal = conn.execute("PRAGMA wal_checkpoint(PASSIVE);").fetchone()
        fts_ok = True
        try:
            conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('integrity-check');")
            conn.execute("INSERT INTO file_summaries_fts(file_summaries_fts) VALUES('integrity-check');")
        except sqlite3.Error:
            fts_ok = False
        return {
            "sqlite_integrity": ic[0] if ic else "unknown",
            "fts5_integrity": fts_ok,
            "wal_checkpoint": tuple(wal) if wal else None,
        }

    def connect(self) -> sqlite3.Connection:
        """Open a standalone configured SQLite connection (for external callers)."""
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def initialize(self) -> None:
        """Apply schema.sql and any pending migrations idempotently."""
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            conn = self.connect()
            try:
                conn.executescript(schema_sql)
                self._apply_migrations(conn)
            finally:
                conn.close()
            self._initialized = True

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )
        applied = {
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }

        if "001_dirty_queue_and_freshness" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS dirty_files (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        relative_path TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        first_detected_at TEXT NOT NULL,
                        last_detected_at TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        error TEXT NOT NULL DEFAULT '',
                        UNIQUE(project_id, relative_path)
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_dirty_files_project_status ON dirty_files(project_id, status)"
                )

                self._add_column_if_missing(conn, "file_summaries", "config_hash", "TEXT NOT NULL DEFAULT ''")
                self._add_column_if_missing(conn, "memories", "provenance_status", "TEXT NOT NULL DEFAULT 'unverified'")
                self._add_column_if_missing(conn, "context_usage", "total_indexed_tokens", "INTEGER NOT NULL DEFAULT 0")
                self._add_column_if_missing(conn, "context_usage", "actual_agent_input_tokens", "INTEGER")
                self._add_column_if_missing(conn, "context_usage", "source_tokens_read", "INTEGER")
                self._add_column_if_missing(conn, "context_usage", "latency_ms", "REAL NOT NULL DEFAULT 0.0")
                self._add_column_if_missing(conn, "context_usage", "cache_hits", "INTEGER NOT NULL DEFAULT 0")
                self._add_column_if_missing(conn, "context_usage", "cache_misses", "INTEGER NOT NULL DEFAULT 0")

                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("001_dirty_queue_and_freshness", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "002_retrieval_intelligence" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_files_project_hash ON files(project_id, file_hash)"
                )
                self._add_column_if_missing(conn, "memories", "content_hash", "TEXT NOT NULL DEFAULT ''")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("002_retrieval_intelligence", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "003_universal_agent_lifecycle" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._add_column_if_missing(conn, "agents", "agent_type", "TEXT NOT NULL DEFAULT 'generic'")
                self._add_column_if_missing(conn, "agents", "adapter_type", "TEXT NOT NULL DEFAULT 'generic_mcp'")
                self._add_column_if_missing(conn, "agents", "project_id", "TEXT")
                self._add_column_if_missing(conn, "agents", "capabilities", "TEXT NOT NULL DEFAULT '{}'")
                self._add_column_if_missing(conn, "agents", "metadata", "TEXT NOT NULL DEFAULT '{}'")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
                        session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
                        description TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        started_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        completed_at TEXT,
                        related_files TEXT NOT NULL DEFAULT '[]',
                        decisions_made TEXT NOT NULL DEFAULT '[]',
                        checkpoint_ids TEXT NOT NULL DEFAULT '[]'
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(project_id, status)")

                self._add_column_if_missing(conn, "task_checkpoints", "task_id", "TEXT")
                self._add_column_if_missing(conn, "task_checkpoints", "agent_id", "TEXT")
                self._add_column_if_missing(conn, "task_checkpoints", "task_objective", "TEXT NOT NULL DEFAULT ''")
                self._add_column_if_missing(conn, "task_checkpoints", "checkpoint_status", "TEXT NOT NULL DEFAULT 'paused'")
                self._add_column_if_missing(conn, "task_checkpoints", "implementation_state", "TEXT NOT NULL DEFAULT ''")
                self._add_column_if_missing(conn, "task_checkpoints", "problems_encountered", "TEXT NOT NULL DEFAULT '[]'")
                self._add_column_if_missing(conn, "task_checkpoints", "unresolved_issues", "TEXT NOT NULL DEFAULT '[]'")
                self._add_column_if_missing(conn, "task_checkpoints", "next_actions", "TEXT NOT NULL DEFAULT '[]'")
                self._add_column_if_missing(conn, "task_checkpoints", "source_references", "TEXT NOT NULL DEFAULT '[]'")
                self._add_column_if_missing(conn, "task_checkpoints", "file_hashes", "TEXT NOT NULL DEFAULT '{}'")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS context_packages (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        session_id TEXT,
                        agent_id TEXT,
                        fingerprint TEXT NOT NULL,
                        task_description TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'prepared',
                        estimated_tokens INTEGER NOT NULL DEFAULT 0,
                        actual_tokens INTEGER,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_context_packages_fp ON context_packages(project_id, fingerprint)"
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS handoffs (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        from_session_id TEXT,
                        to_session_id TEXT,
                        from_agent_id TEXT,
                        to_agent_id TEXT,
                        checkpoint_id TEXT,
                        created_at TEXT NOT NULL
                    )
                    """
                )

                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("003_universal_agent_lifecycle", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "004_autonomous_intelligence" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS file_symbols (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                        symbol_name TEXT NOT NULL,
                        symbol_kind TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_file_symbols_file ON file_symbols(file_id)")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS dependencies (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        source_file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                        target_path TEXT NOT NULL,
                        target_file_id TEXT REFERENCES files(id) ON DELETE SET NULL,
                        relation_type TEXT NOT NULL,
                        symbol_name TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_deps_source ON dependencies(source_file_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_deps_target ON dependencies(target_file_id)")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS change_events (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        file_id TEXT REFERENCES files(id) ON DELETE SET NULL,
                        relative_path TEXT NOT NULL,
                        change_type TEXT NOT NULL,
                        old_hash TEXT NOT NULL DEFAULT '',
                        new_hash TEXT NOT NULL DEFAULT '',
                        added_symbols TEXT NOT NULL DEFAULT '[]',
                        removed_symbols TEXT NOT NULL DEFAULT '[]',
                        affected_dependents TEXT NOT NULL DEFAULT '[]',
                        affected_memories TEXT NOT NULL DEFAULT '[]',
                        affected_tasks TEXT NOT NULL DEFAULT '[]',
                        affected_checkpoints TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_change_events_project ON change_events(project_id, created_at DESC)"
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS timeline_events (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        event_type TEXT NOT NULL,
                        entity_id TEXT NOT NULL DEFAULT '',
                        relative_path TEXT NOT NULL DEFAULT '',
                        agent_id TEXT,
                        title TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '{}',
                        git_commit TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_timeline_project ON timeline_events(project_id, created_at DESC)"
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS consistency_warnings (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        warning_type TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        description TEXT NOT NULL,
                        affected_sources TEXT NOT NULL DEFAULT '[]',
                        evidence TEXT NOT NULL DEFAULT '',
                        confidence REAL NOT NULL DEFAULT 0.8,
                        suggested_investigation TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'open',
                        created_at TEXT NOT NULL
                    )
                    """
                )

                self._add_column_if_missing(conn, "context_packages", "dependency_hashes", "TEXT NOT NULL DEFAULT '{}'")
                self._add_column_if_missing(conn, "context_packages", "invalidated", "INTEGER NOT NULL DEFAULT 0")
                self._add_column_if_missing(conn, "context_packages", "package_payload", "TEXT NOT NULL DEFAULT '{}'")

                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("004_autonomous_intelligence", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "005_scale_and_concurrency" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._add_column_if_missing(conn, "files", "latest_summary_tokens", "INTEGER NOT NULL DEFAULT 0")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_memories_proj_cat_imp ON memories(project_id, category, importance DESC, updated_at DESC)"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("005_scale_and_concurrency", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "006_project_indexed_fts5" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute("DROP TABLE IF EXISTS memories_fts;")
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE memories_fts USING fts5(
                        memory_id UNINDEXED,
                        project_id,
                        category UNINDEXED,
                        title,
                        content
                    );
                    """
                )
                conn.execute(
                    """
                    INSERT INTO memories_fts (memory_id, project_id, category, title, content)
                    SELECT id, project_id, category, title, content FROM memories;
                    """
                )

                conn.execute("DROP TABLE IF EXISTS file_summaries_fts;")
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE file_summaries_fts USING fts5(
                        file_id UNINDEXED,
                        project_id,
                        relative_path,
                        summary
                    );
                    """
                )
                conn.execute(
                    """
                    INSERT INTO file_summaries_fts (file_id, project_id, relative_path, summary)
                    SELECT f.id, f.project_id, f.relative_path, fs.summary
                    FROM files f
                    JOIN file_summaries fs ON fs.file_id = f.id
                    WHERE f.status = 'indexed'
                      AND fs.summary_version = (
                          SELECT MAX(fs2.summary_version) FROM file_summaries fs2 WHERE fs2.file_id = f.id
                      );
                    """
                )

                conn.execute("DROP TABLE IF EXISTS checkpoints_fts;")
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE checkpoints_fts USING fts5(
                        checkpoint_id UNINDEXED,
                        project_id,
                        summary
                    );
                    """
                )
                conn.execute(
                    """
                    INSERT INTO checkpoints_fts (checkpoint_id, project_id, summary)
                    SELECT tc.id, s.project_id, tc.summary
                    FROM task_checkpoints tc
                    JOIN sessions s ON s.id = tc.session_id;
                    """
                )

                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("006_project_indexed_fts5", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "007_decisions_explorer" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS decision_details (
                        memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        decision_category TEXT NOT NULL DEFAULT 'Architecture',
                        status TEXT NOT NULL DEFAULT 'active',
                        decision_statement TEXT NOT NULL DEFAULT '',
                        problem_context TEXT NOT NULL DEFAULT '',
                        rationale TEXT NOT NULL DEFAULT '',
                        constraints_text TEXT NOT NULL DEFAULT '',
                        alternatives_json TEXT NOT NULL DEFAULT '[]',
                        consequences_json TEXT NOT NULL DEFAULT '{}',
                        superseded_by_id TEXT REFERENCES memories(id) ON DELETE SET NULL,
                        decided_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_decision_details_proj_status ON decision_details(project_id, status, decision_category)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS decision_history (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                        from_status TEXT NOT NULL DEFAULT '',
                        to_status TEXT NOT NULL,
                        reason TEXT NOT NULL DEFAULT '',
                        related_decision_id TEXT,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_decision_history_mem ON decision_history(memory_id, created_at ASC)"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("007_decisions_explorer", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "008_timeline_indexes" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_decision_history_proj_ts ON decision_history(project_id, created_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_warnings_proj_ts ON consistency_warnings(project_id, created_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_proj_ts ON tasks(project_id, updated_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_proj_ts ON sessions(project_id, started_at DESC)"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("008_timeline_indexes", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "009_agent_session_indexes" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for stmt in (
                    "CREATE INDEX IF NOT EXISTS idx_agents_project_seen ON agents(project_id, last_seen DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_sessions_agent_proj ON sessions(agent_id, project_id, started_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id)",
                    "CREATE INDEX IF NOT EXISTS idx_tasks_agent ON tasks(agent_id)",
                    "CREATE INDEX IF NOT EXISTS idx_checkpoints_session_ts ON task_checkpoints(session_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_checkpoints_task_ts ON task_checkpoints(task_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_checkpoints_agent_ts ON task_checkpoints(agent_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_handoffs_proj_ts ON handoffs(project_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_handoffs_from_agent ON handoffs(from_agent_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_handoffs_to_agent ON handoffs(to_agent_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_ctx_pkg_session_ts ON context_packages(session_id, created_at DESC)",
                    "CREATE INDEX IF NOT EXISTS idx_ctx_pkg_agent_ts ON context_packages(agent_id, created_at DESC)",
                ):
                    conn.execute(stmt)
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("009_agent_session_indexes", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "010_consistency_lifecycle" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for col, defn in (
                    ("warning_key", "TEXT NOT NULL DEFAULT ''"),
                    ("updated_at", "TEXT NOT NULL DEFAULT ''"),
                    ("last_seen_at", "TEXT NOT NULL DEFAULT ''"),
                    ("acknowledged_at", "TEXT"),
                    ("resolved_at", "TEXT"),
                    ("dismissed_at", "TEXT"),
                    ("reopened_at", "TEXT"),
                    ("resolution_note", "TEXT NOT NULL DEFAULT ''"),
                    ("dismissal_reason", "TEXT NOT NULL DEFAULT ''"),
                    ("status_history", "TEXT NOT NULL DEFAULT '[]'"),
                ):
                    self._add_column_if_missing(conn, "consistency_warnings", col, defn)

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS health_assessments (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        health_status TEXT NOT NULL,
                        explanation TEXT NOT NULL DEFAULT '',
                        total_warnings INTEGER NOT NULL DEFAULT 0,
                        open_warnings INTEGER NOT NULL DEFAULT 0,
                        critical_warnings INTEGER NOT NULL DEFAULT 0,
                        high_warnings INTEGER NOT NULL DEFAULT 0,
                        medium_warnings INTEGER NOT NULL DEFAULT 0,
                        low_warnings INTEGER NOT NULL DEFAULT 0,
                        stale_memories INTEGER NOT NULL DEFAULT 0,
                        broken_dependencies INTEGER NOT NULL DEFAULT 0,
                        outdated_checkpoints INTEGER NOT NULL DEFAULT 0,
                        conflicting_decisions INTEGER NOT NULL DEFAULT 0,
                        documentation_code_drift INTEGER NOT NULL DEFAULT 0,
                        unverified_evidence INTEGER NOT NULL DEFAULT 0,
                        newly_detected INTEGER NOT NULL DEFAULT 0,
                        resolved_count INTEGER NOT NULL DEFAULT 0,
                        reopened_count INTEGER NOT NULL DEFAULT 0,
                        dependency_coverage REAL NOT NULL DEFAULT 0.0,
                        metrics_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_warnings_proj_status_sev ON consistency_warnings(project_id, status, severity)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_warnings_proj_key ON consistency_warnings(project_id, warning_key)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_health_assess_proj_ts ON health_assessments(project_id, created_at DESC)")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("010_consistency_lifecycle", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "011_search_analytics_observatory" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS retrieval_events (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        agent_id TEXT,
                        session_id TEXT,
                        task_id TEXT,
                        query_fingerprint TEXT NOT NULL DEFAULT '',
                        query_preview TEXT NOT NULL DEFAULT '',
                        normalized_query TEXT NOT NULL DEFAULT '',
                        intent TEXT NOT NULL DEFAULT '',
                        outcome TEXT NOT NULL DEFAULT 'success',
                        error_classification TEXT NOT NULL DEFAULT '',
                        cache_status TEXT NOT NULL DEFAULT 'miss',
                        duration_ms REAL NOT NULL DEFAULT 0.0,
                        fts_ms REAL NOT NULL DEFAULT 0.0,
                        ranking_ms REAL NOT NULL DEFAULT 0.0,
                        assembly_ms REAL NOT NULL DEFAULT 0.0,
                        candidate_count INTEGER NOT NULL DEFAULT 0,
                        selected_count INTEGER NOT NULL DEFAULT 0,
                        excluded_count INTEGER NOT NULL DEFAULT 0,
                        memory_count INTEGER NOT NULL DEFAULT 0,
                        file_count INTEGER NOT NULL DEFAULT 0,
                        duplicates_suppressed INTEGER NOT NULL DEFAULT 0,
                        context_budget INTEGER NOT NULL DEFAULT 0,
                        estimated_tokens INTEGER NOT NULL DEFAULT 0,
                        measured_tokens INTEGER,
                        pipeline_stages_json TEXT NOT NULL DEFAULT '[]',
                        selected_items_json TEXT NOT NULL DEFAULT '[]',
                        excluded_items_json TEXT NOT NULL DEFAULT '[]',
                        feedback_rating TEXT NOT NULL DEFAULT '',
                        feedback_note TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL,
                        completed_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_retrieval_events_proj_ts ON retrieval_events(project_id, completed_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_retrieval_events_outcome ON retrieval_events(project_id, outcome, cache_status)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_retrieval_events_agent ON retrieval_events(project_id, agent_id, completed_at DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_retrieval_events_fp ON retrieval_events(project_id, query_fingerprint)"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("011_search_analytics_observatory", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "012_system_operations" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS system_config_history (
                        id TEXT PRIMARY KEY,
                        section TEXT NOT NULL,
                        changes_json TEXT NOT NULL DEFAULT '{}',
                        source TEXT NOT NULL DEFAULT 'dashboard',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS maintenance_audit (
                        id TEXT PRIMARY KEY,
                        operation TEXT NOT NULL,
                        status TEXT NOT NULL,
                        affected_records INTEGER NOT NULL DEFAULT 0,
                        details_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_maint_audit_op_ts ON maintenance_audit(operation, created_at DESC)"
                )
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("012_system_operations", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

        if "013_universal_code_intelligence" not in applied:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS project_technologies (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        confidence REAL NOT NULL DEFAULT 0.8,
                        evidence_json TEXT NOT NULL DEFAULT '[]',
                        updated_at TEXT NOT NULL,
                        UNIQUE(project_id, name, category)
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_proj_tech_proj ON project_technologies(project_id, category)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS arch_symbols (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                        parent_id TEXT NOT NULL DEFAULT '',
                        file_path TEXT NOT NULL,
                        symbol_name TEXT NOT NULL,
                        symbol_type TEXT NOT NULL,
                        language TEXT NOT NULL,
                        framework TEXT NOT NULL DEFAULT '',
                        line_start INTEGER,
                        line_end INTEGER,
                        col_start INTEGER,
                        col_end INTEGER,
                        signature TEXT NOT NULL DEFAULT '',
                        visibility TEXT NOT NULL DEFAULT 'public',
                        documentation TEXT NOT NULL DEFAULT '',
                        extraction_status TEXT NOT NULL DEFAULT 'ok',
                        source_hash TEXT NOT NULL DEFAULT '',
                        parser_version TEXT NOT NULL DEFAULT '1.0.0',
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_arch_sym_proj ON arch_symbols(project_id, language, symbol_type)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_arch_sym_file ON arch_symbols(file_id)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS arch_relationships (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                        source_id TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        relationship_type TEXT NOT NULL,
                        confidence_kind TEXT NOT NULL DEFAULT 'verified',
                        evidence TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_arch_rel_proj ON arch_relationships(project_id, relationship_type)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_arch_rel_file ON arch_relationships(file_id)")
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    ("013_universal_code_intelligence", utc_now_iso()),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    @staticmethod
    def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide an atomic transaction context with nested savepoints and busy-retry."""
        if not self._initialized:
            self.initialize()
        conn = self._get_thread_conn()
        depth = int(getattr(self._local, "tx_depth", 0))
        if depth == 0:
            for attempt in range(6):
                try:
                    conn.execute("BEGIN IMMEDIATE;")
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                        if attempt == 5:
                            raise
                        time.sleep(0.01 * (2**attempt))
                    else:
                        raise
        else:
            conn.execute(f"SAVEPOINT sp_{depth};")
        self._local.tx_depth = depth + 1
        try:
            yield conn
        except Exception:
            self._local.tx_depth = depth
            if depth == 0:
                conn.execute("ROLLBACK;")
            else:
                conn.execute(f"ROLLBACK TO SAVEPOINT sp_{depth};")
            raise
        else:
            self._local.tx_depth = depth
            if depth == 0:
                conn.execute("COMMIT;")
            else:
                conn.execute(f"RELEASE SAVEPOINT sp_{depth};")

    @contextmanager
    def read_only(self) -> Iterator[sqlite3.Connection]:
        """Provide a reusable thread-local read connection."""
        if not self._initialized:
            self.initialize()
        yield self._get_thread_conn()
