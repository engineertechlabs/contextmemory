"""Claude Code MCP and documented lifecycle hook adapter."""

from __future__ import annotations

import os
from pathlib import Path

from context_memory.integrations.agents.base import (
    AdapterDetectionResult,
    AgentAdapter,
    AgentCapabilities,
)


class ClaudeCodeAdapter(AgentAdapter):
    """Adapter for Claude Code using MCP + documented hook events (SessionStart, PreToolUse, PostToolUse, Stop)."""

    def detect(self, workspace: Path | None = None) -> AdapterDetectionResult:
        if os.environ.get("CLAUDE_CODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
            return AdapterDetectionResult(
                detected=True,
                adapter_type="claude_code",
                agent_type="claude-code",
                reason="CLAUDE_CODE environment variable detected.",
            )
        if workspace is not None and (workspace / ".claude").is_dir():
            return AdapterDetectionResult(
                detected=True,
                adapter_type="claude_code",
                agent_type="claude-code",
                reason="Workspace .claude/ configuration directory detected.",
            )
        return AdapterDetectionResult(
            detected=False,
            adapter_type="claude_code",
            agent_type="claude-code",
            reason="No Claude Code environment or .claude/ directory found.",
        )

    def get_capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            agent_type="claude-code",
            adapter_type="claude_code",
            mcp_support=True,
            lifecycle_hooks=True,
            session_identification=True,
            task_identification=True,
            file_change_events=True,
            token_usage_telemetry=False,
            automatic_context_injection=True,
            checkpoint_support=True,
            supported_hook_events=("SessionStart", "PreToolUse", "PostToolUse", "Stop"),
            notes="Supports MCP tools plus Claude Code hooks (SessionStart, PreToolUse, PostToolUse, Stop) in .claude/settings.json.",
        )
