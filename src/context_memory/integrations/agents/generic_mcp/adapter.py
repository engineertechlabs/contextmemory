"""Generic MCP-compatible agent adapter (baseline)."""

from __future__ import annotations

from pathlib import Path

from context_memory.integrations.agents.base import (
    AdapterDetectionResult,
    AgentAdapter,
    AgentCapabilities,
)


class GenericMCPAdapter(AgentAdapter):
    """Baseline adapter for any MCP client using explicit MCP tool calls."""

    def detect(self, workspace: Path | None = None) -> AdapterDetectionResult:
        return AdapterDetectionResult(
            detected=True,
            adapter_type="generic_mcp",
            agent_type="generic",
            reason="Baseline MCP stdio transport is always available.",
        )

    def get_capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            agent_type="generic",
            adapter_type="generic_mcp",
            mcp_support=True,
            lifecycle_hooks=False,
            session_identification=True,
            task_identification=True,
            file_change_events=False,
            token_usage_telemetry=False,
            automatic_context_injection=False,
            checkpoint_support=True,
            supported_hook_events=(),
            notes="Explicit MCP tool calls only; relies on background Watchdog for file changes.",
        )
