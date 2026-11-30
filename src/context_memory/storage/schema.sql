PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,
    project_type TEXT NOT NULL DEFAULT 'unknown',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    configuration TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    client_id TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL DEFAULT 'unknown',
    last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    task_title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    started_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_id, status);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'text',
    file_size INTEGER NOT NULL DEFAULT 0,
    modified_at TEXT NOT NULL,
    indexed_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'indexed',
    UNIQUE(project_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_files_project_status ON files(project_id, status);

CREATE TABLE IF NOT EXISTS file_summaries (
    id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    summary_version INTEGER NOT NULL DEFAULT 1,
    source_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_file_summaries_file ON file_summaries(file_id, summary_version DESC);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'agent',
    confidence REAL NOT NULL DEFAULT 0.8,
    importance INTEGER NOT NULL DEFAULT 3,
    freshness TEXT NOT NULL DEFAULT 'current',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_project_cat ON memories(project_id, category, freshness);

CREATE TABLE IF NOT EXISTS memory_sources (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    file_id TEXT REFERENCES files(id) ON DELETE SET NULL,
    source_hash TEXT NOT NULL DEFAULT '',
    source_location TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_memory_sources_memory ON memory_sources(memory_id);
CREATE INDEX IF NOT EXISTS idx_memory_sources_file ON memory_sources(file_id);

CREATE TABLE IF NOT EXISTS memory_relations (
    id TEXT PRIMARY KEY,
    source_memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    target_memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_feedback (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    feedback_type TEXT NOT NULL,
    explanation TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_feedback_memory ON memory_feedback(memory_id);

CREATE TABLE IF NOT EXISTS task_checkpoints (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    completed_work TEXT NOT NULL DEFAULT '[]',
    pending_work TEXT NOT NULL DEFAULT '[]',
    modified_files TEXT NOT NULL DEFAULT '[]',
    important_decisions TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_session ON task_checkpoints(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS indexing_jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    file_id TEXT REFERENCES files(id) ON DELETE SET NULL,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS context_usage (
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    retrieved_memories TEXT NOT NULL DEFAULT '[]',
    input_tokens_estimated INTEGER NOT NULL DEFAULT 0,
    baseline_tokens_estimated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_context_usage_project ON context_usage(project_id, created_at DESC);

-- Full-text search indexes (SQLite FTS5)
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    memory_id UNINDEXED,
    project_id,
    category UNINDEXED,
    title,
    content
);

CREATE VIRTUAL TABLE IF NOT EXISTS file_summaries_fts USING fts5(
    file_id UNINDEXED,
    project_id,
    relative_path,
    summary
);

CREATE VIRTUAL TABLE IF NOT EXISTS checkpoints_fts USING fts5(
    checkpoint_id UNINDEXED,
    project_id,
    summary
);

CREATE TABLE IF NOT EXISTS exploration_telemetry (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    session_id TEXT,
    agent_id TEXT,
    task_id TEXT,
    event_kind TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    target_path TEXT,
    already_indexed_valid INTEGER NOT NULL DEFAULT 0,
    sufficiency_status TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exploration_project_time
    ON exploration_telemetry(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS memory_versions (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL DEFAULT '',
    previous_content_hash TEXT NOT NULL DEFAULT '',
    previous_title TEXT NOT NULL DEFAULT '',
    previous_category TEXT NOT NULL DEFAULT '',
    source_references_json TEXT NOT NULL DEFAULT '[]',
    update_origin TEXT NOT NULL DEFAULT 'agent',
    change_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'current',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_versions_mem
    ON memory_versions(memory_id, version_number DESC);

CREATE TABLE IF NOT EXISTS memory_revalidations (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version_id TEXT,
    previous_provenance_status TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'agent',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_revalidations_mem
    ON memory_revalidations(memory_id, created_at DESC);

CREATE TABLE IF NOT EXISTS memory_hash_migrations (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    original_hash TEXT NOT NULL DEFAULT '',
    new_hash TEXT NOT NULL DEFAULT '',
    migration_version TEXT NOT NULL,
    status TEXT NOT NULL,
    provenance_status TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_hash_migrations_proj
    ON memory_hash_migrations(project_id, created_at DESC);
