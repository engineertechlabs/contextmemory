# Universal Agent Integrations

Context Memory MCP operates as a local-first shared context service across multiple AI coding agents, IDEs, and terminal tools.

## 1. Generic MCP-Compatible Agents

Baseline integration using explicit MCP tool calls over stdio:

```json
{
  "mcpServers": {
    "context-memory": {
      "command": "uv",
      "args": ["--directory", "/path/to/contextmemory", "run", "context-memory-mcp"]
    }
  }
}
```

Recommended explicit workflow:
1. Call `session_initialize(root_path, task_description, agent_name, client_id)`
2. Call `task_start(project_id, description, session_id, agent_id)`
3. Inspect source files before editing; save confirmed decisions via `memory_save`
4. Call `task_checkpoint(...)` before pausing or ending work
5. Call `task_complete(...)` and `session_complete(session_id)`

> Generic MCP clients without lifecycle hooks do not trigger automatic context injection or checkpointing; explicit MCP tool calls are required.

## 2. Claude Code

Claude Code supports both MCP servers and documented lifecycle hooks (`SessionStart`, `PreToolUse`, `PostToolUse`, `Stop`) in `.claude/settings.json`:

- **SessionStart**: Run `context-memory session-init "$PWD" "Interactive session" --agent claude-code --adapter claude_code`
- **PostToolUse** (after file edits): Background Watchdog or `context-memory sync "$PWD"`
- **Stop**: Create a checkpoint or complete the active session via `context-memory` CLI or MCP tools.

## 3. Antigravity

Antigravity integrates via:
1. **MCP Server Configuration**: Register `context-memory-mcp` as an MCP server (stdio transport).
2. **Workspace Instructions (`AGENTS.md`)**: Instruct the agent to call `project_initialize` / `session_initialize` and `context_retrieve` before scanning the codebase, `memory_save` for verified decisions, `memory_feedback` for outdated entries, and `session_checkpoint` / `session_complete` for task continuity.

> Antigravity's `AGENTS.md` + MCP workflow does not rely on undocumented IDE lifecycle hooks and does not modify global IDE configuration automatically.

## 4. Terminal Agents

Terminal-based agents without an IDE can use the `context-memory` CLI directly:

```bash
context-memory session-init /path/to/project "Implement feature X"
context-memory task-start /path/to/project "Implement feature X" --session <SESSION_ID>
context-memory task-checkpoint <TASK_ID> "Implemented service layer" --file src/service.py --decision "Keep logic in service layer"
context-memory session-handoff /path/to/project --to-agent reviewer --to-client cli-reviewer
context-memory task-complete <TASK_ID> --summary "Completed feature X"
```

## 5. Local Dashboard & Operations Console

Start the local dashboard (bound to `127.0.0.1:8765` by default):

```bash
uv run context-memory dashboard
```

Modules:
- **Overview** & **Architecture**: Project summary, AST/TS/JS dependency graph, circular dependency & coverage diagnostics.
- **Knowledge** & **Decisions**: Extracted knowledge, explicit memories, decision history, supersession, and conflict tracking.
- **Timeline**: Unified chronological activity stream across files, knowledge, decisions, tasks, sessions, and warnings.
- **Agents**: Registered agents (with activity vs unverified transport connectivity), sessions, tasks, checkpoints, and cross-agent handoffs.
- **Consistency**: Deterministic health assessment (`healthy`, `attention_needed`, `degraded`), warning lifecycle (`open`, `acknowledged`, `resolved`, `dismissed`, `reopened`), and historical snapshots.
- **Search Analytics**: Retrieval history, FTS5/RankingEngine explainability, unrecorded diagnostic queries, context package cache hit/miss metrics, and estimated vs agent-reported tokens.
- **System Settings**: Runtime service status, validated settings (`CONTEXT_MEMORY_*` env vars > `dashboard_settings.json` > `defaults.toml`), project administration, SQLite integrity/WAL checks, privacy/retention cleanup, and online SQLite backup & restore (with automatic pre-restore backup).

## 6. Security & Known Limitations

- The dashboard is local-only (`127.0.0.1`) with no built-in multi-user authentication; do not expose it directly on untrusted networks.
- Sensitive metadata and query previews are redacted (`[REDACTED]` / `[MASKED]`) before persistence or API responses.
- Token savings are reported as **estimated** (`~4 chars/token` compression vs indexed knowledge) unless an agent explicitly reports `actual_agent_input_tokens`.
- Automatic context injection via lifecycle hooks is supported only by integrations that expose hooks (such as Claude Code); Generic MCP and Antigravity require explicit MCP tool calls.

## Agent Adoption & Telemetry Capabilities (M8.3)

| Integration | Context Retrieval | File-Read Telemetry (`ide_observed`) | Actual Token Telemetry |
|---|---|---|---|
| **Antigravity** | Explicit MCP (`context_bootstrap` / `context_retrieve` via `.agents/mcp_config.json` or `~/.gemini/config/mcp_config.json`) | Unavailable (no IDE file-read hooks; uses `agent_reported` / `mcp_reported`) | Unavailable unless client-supplied |
| **Claude Code** | Lifecycle hooks (`hooks.json`) + MCP | Hook / `agent_reported` + `mcp_reported` | Client-supplied when available |
| **Generic MCP** | Explicit MCP tool calls | `agent_reported` / `mcp_reported` only | Client-supplied when available |
| **Terminal / CLI** | `context-memory retrieve` / `status` | `agent_reported` only | `unavailable` (`estimate_only`) |

- **Adoption Statuses** (`adoption_report`): `adopted`, `partially_adopted`, `not_adopted`, `insufficient_evidence`.
- **Token Measurement** (`token_report`): Separates `estimated_token_reduction` from `actual_token_reduction` (`measurement_status`: `measured`, `partial_actual`, or `unavailable`).
