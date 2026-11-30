# Context Memory MCP

Local-first, freshness-aware persistent memory infrastructure for AI-powered software development agents via the Model Context Protocol (MCP).

## Features

- **Local SQLite + FTS5 Storage**: Zero cloud dependencies, WAL-mode concurrency, idempotent schema migrations, and full-text search.
- **Project Registry & Isolation**: Multiple projects isolated by unique project IDs; symlink-escape protection in project scanning.
- **Automatic File Monitoring & Dirty Queue**: Watchdog filesystem observer with debounced event coalescing into a persistent `dirty_files` queue, bounded background `SyncWorker`, and periodic hash reconciliation.
- **Single-Read Incremental Indexing**: Reads changed files once to compute SHA-256 fingerprints, decode text, generate deterministic summaries, and invalidate linked memories on change.
- **Freshness-Aware Context Retrieval**: Synchronizes pending dirty files before retrieval, verifies file summary hashes and config hashes (`strict` / `balanced` / `cached` policies), ranks memories with freshness and provenance status, and enforces token budgets.
- **Explicit Token Analytics**: Distinguishes `total_indexed_knowledge_tokens`, `retrieved_context_tokens`, and `estimated_knowledge_reduction_tokens` (compression) from `actual_agent_input_tokens` and `source_tokens_read_by_agent` when supplied.
- **Session Checkpoints & Lifecycle Hooks**: Preserves task progress across sessions and provides a capability-declared `LifecycleManager` (`on_session_start`, `on_task_start`, `on_file_change`, `on_task_complete`, `on_session_end`).
- **MCP Server & Typer CLI**: Universal MCP stdio server (logging strictly to `stderr`) plus `context-memory` CLI.

## Quick Start

```bash
uv sync --extra dev
uv run pytest -v
```

### CLI Usage

```bash
uv run context-memory init /path/to/project
uv run context-memory status /path/to/project
uv run context-memory sync /path/to/project
uv run context-memory watch /path/to/project
uv run context-memory retrieve /path/to/project "implement authentication"
uv run context-memory metrics /path/to/project
uv run context-memory diagnostics /path/to/project
uv run context-memory serve
```

## Token Analytics Methodology

- `total_indexed_knowledge_tokens`: Sum of estimated tokens (`~4 chars/token`) across all active file summaries and memories in the project.
- `retrieved_context_tokens`: Estimated tokens in the budgeted context package returned by `context_retrieve`.
- `estimated_knowledge_reduction_tokens`: `total_indexed_knowledge_tokens - retrieved_context_tokens`. This measures **knowledge compression**, not guaranteed real-world LLM token savings, because agents may independently read source files outside MCP.
- `actual_agent_input_tokens` & `source_tokens_read_by_agent`: Recorded only when explicitly supplied by an integration.

## Agent Integration Limitations

- Standard MCP does not push lifecycle events from arbitrary clients to the server; fully automatic `on_task_complete` or `on_session_end` capture requires an agent/IDE adapter that invokes those hooks or calls MCP tools.
- `context_retrieve` synchronizes dirty files and verifies summary hashes, but agents should still inspect source files before editing code.

## Content Integrity, Provenance, Adoption & Token Telemetry (M8.3)

### Content Integrity Statuses
Every saved/updated memory computes a deterministic SHA-256 hash (`content_hash`) over canonical `{category, title, content}` JSON:
- `verified`: Stored `content_hash` matches the canonical content hash.
- `mismatch`: Stored `content_hash` differs from current content (never silently repaired).
- `missing`: Legacy memory without a stored `content_hash`.

### Source Provenance Statuses
Each entry in `memory_sources` is independently verified against the project's indexed `files` table:
- `verified`: Source file exists in the project and `recorded_hash == current_hash`.
- `stale`: Source file exists, but `recorded_hash != current_hash`.
- `missing`: Source file or indexed evidence cannot be found in the project.
- `unverified`: No `recorded_hash` or unlinked reference; verification could not be completed.

### MCP Tools & CLI Diagnostics
- **MCP**: `memory_verify`, `memory_delete`, `memory_update` (supports `title`, `category`, `source_references`), `context_bootstrap`, `exploration_record`, `adoption_report`, `token_report`.
- **CLI**: `context-memory verify-agent-connection <root> --agent antigravity`, `context-memory verify-memory <project> <memory_id>`, `context-memory adoption-report <project>`, `context-memory token-report <project>`.

## Memory Evolution, Revalidation & Retrieval Optimization (M8.4)
- **Version History (`memory_versions`)**: Updates preserve sequential versions (`version_number`, `previous_content_hash`, `previous_title`, `previous_category`, `change_reason`, `status`: `current` | `superseded`) with stable `memory_id`s.
- **Explicit Stale Revalidation (`memory_revalidations`)**: `revalidate-memory` / `memory_revalidate` records `confirmed`, `updated`, `superseded`, `archived`, or `unresolved` outcomes with evidence and actor metadata without silently overwriting stale memories.
- **Supersession & Conflict Detection**: `memory_supersede`, `memory_conflicts`, and `memory_resolve_conflict` detect `exact_duplicate`, `direct_contradiction`, and `semantically_similar` pairs and surface unresolved `active_conflicts` during retrieval.
- **Context-Budget & Ranking Optimization**: `RankingEngine` scores identifier matches, provenance, freshness, and supersession; `ContextBuilder` enforces diversity-aware allocation and reports `assembly_diagnostics` and `excluded_evidence`.
- **Additional CLI Commands**: `context-memory memory-history`, `revalidate-memory`, `memory-conflicts`, `memory-utility-report`, `context-diagnostics`.

## Adaptive Retrieval & Knowledge Lifecycle Automation (M8.5)
- **Query-Intent Classification**: `analyze_query()` deterministically classifies `architecture`, `implementation`, `dependency`, `constraint`, `decision`, `historical`, `error_resolution`, `task_continuation`, and `general` intents and records `retrieval_strategy` in `query_plan`.
- **Ranking (`RANKING_VERSION = "m8.5-v1"`)**: Incorporates BM25, bounded identifier boosts, intent-category alignment, freshness, provenance, and supersession weights.
- **Deduplication & Context Assembly**: `ContextBuilder` groups `content_hash` and normalized-text duplicates (`grouped_duplicates`) while preserving original IDs and provenance.
- **Legacy Hash Migration**: `migrate-memory-hashes --dry-run / --execute` audits and migrates `""` and legacy `sha256(cat|content)` hashes into `memory_hash_migrations` without silently repairing mismatches.
- **Knowledge-Health Automation**: `knowledge-health` / `knowledge_health` provides non-destructive `revalidate`, `archive`, `review`, and `retain` recommendations.
- **Additional CLI Commands**: `context-memory retrieval-explain`, `knowledge-health`, `migrate-memory-hashes`, `cache-report`.

### Benchmarks & Legacy Migration Safety (M8.5 Closure)
- **594-Item / 54-Query Retrieval Benchmark** (`k=5`, `budget=1800`, 9 intents × 6 queries, 420 overlapping decoys):
  - M8.4 Baseline: `Precision@5: 0.1778`, `Recall@5: 0.8889`, `MRR: 0.8924`, `NDCG@5: 0.8889`, `median_latency: 6.75ms`.
  - M8.5 Optimized: `Precision@5: 0.2000`, `Recall@5: 1.0000`, `MRR: 0.9185`, `NDCG@5: 0.9380`, `median_latency: 6.19ms` (including `historical` intent `Recall@5: 0.0 -> 1.0`).
- **Multi-Scale Benchmarks** (`100 / 1K / 5K / 10K / 50K` mixed-language files):
  - `50,000` files: `init=24,023.8ms`, `unchanged_sync=2,856.5ms`, `retrieve_median=2.56ms` (`p95=138.77ms`), `cache_hit=1.02ms`, `concurrent_4x=146.2ms`, `db=67.31MB`, `max_rss=133.9MB`.
- **Legacy Hash Migration**: Transactional, idempotent, preserves original IDs/sources/stale/missing provenance, logs `original_hash` -> `new_hash` in `memory_hash_migrations`, and never silently repairs content mismatches.
