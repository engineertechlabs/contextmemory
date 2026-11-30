# Agent Instructions — Context Memory MCP

When working on a project with Context Memory MCP configured:

1. **Initialize & Retrieve First**: Call `project_initialize` and `context_retrieve` before scanning the codebase from scratch.
2. **Verify Against Source**: Memory is supplementary. Always inspect actual source files before editing code.
3. **Save Verified Decisions**: Use `memory_save` for architectural decisions, conventions, constraints, and resolved errors with `source_references`.
4. **Report Outdated Memory**: Use `memory_feedback` (`outdated`, `incorrect`, `conflicting`) when stored knowledge diverges from source code.
5. **Checkpoint Sessions**: Call `session_start` at the beginning of a task, `session_checkpoint` during long tasks, and `session_complete` when done.

<!-- CONTEXT_MEMORY_INTEGRATION_START -->
### Context Memory MCP — Antigravity Context-First Workflow

Consult Context Memory MCP **before** performing project-wide directory scans or broad file reads.

1. **Task Initialization**:
   - Call `context_bootstrap` (or `project_initialize` / `project_status`, `agent_register`, `session_initialize` / `session_restore`, `context_prepare` / `context_retrieve`).
   - Check `context_sufficiency.status` (`sufficient`, `partially_sufficient`, `insufficient`, `stale_evidence`).
2. **Implementation**:
   - Reuse retrieved architecture, constraints, and decisions instead of re-scanning the codebase.
   - Inspect only missing or `stale_evidence` source files selectively.
   - Report missing evidence rather than assuming unverified behavior.
3. **Task Completion**:
   - Sync modified files (`project_sync`), record new decisions (`memory_save`), and checkpoint (`task_checkpoint` / `session_checkpoint`).
4. **When MCP Is Unavailable**:
   - Explicitly report that Context Memory MCP is unavailable (never claim context was retrieved).
   - Fall back to normal selective project exploration so development is never blocked.
   - Record the failed attempt when possible (e.g., via `exploration_record` once available).
<!-- CONTEXT_MEMORY_INTEGRATION_END -->
