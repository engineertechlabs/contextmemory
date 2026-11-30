"""Terminal CLI agent adapter."""

from __future__ import annotations

import os
from pathlib import Path

from context_memory.integrations.agents.base import (
    AdapterDetectionResult,
    AgentAdapter,
    AgentCapabilities,
)


class TerminalAdapter(AgentAdapter):
    """Adapter for terminal-based coding agents using the context-memory CLI."""

    def detect(self, workspace: Path | None = None) -> AdapterDetectionResult:
        if os.environ.get("TERM") and not os.environ.get("CLAUDE_CODE"):
            return AdapterDetectionResult(
                detected=True,
                adapter_type="terminal",
                agent_type="terminal-cli",
                reason="Interactive terminal environment detected.",
            )
        return AdapterDetectionResult(
            detected=False,
            adapter_type="terminal",
            agent_type="terminal-cli",
            reason="No terminal session environment detected.",
        )

    def get_capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            agent_type="terminal-cli",
            adapter_type="terminal",
            mcp_support=True,
            lifecycle_hooks=False,
            session_identification=True,
            task_identification=True,
            file_change_events=False,
            token_usage_telemetry=False,
            automatic_context_injection=False,
            checkpoint_support=True,
            supported_hook_events=(),
            notes="Uses context-memory CLI commands (session-init, task-start, task-checkpoint, task-complete, session-handoff).",
        )
