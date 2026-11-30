"""Antigravity IDE / agent adapter."""

from __future__ import annotations

import os
from pathlib import Path

from context_memory.integrations.agents.base import (
    AdapterDetectionResult,
    AgentAdapter,
    AgentCapabilities,
)


class AntigravityAdapter(AgentAdapter):
    """Adapter for Antigravity using MCP tools and AGENTS.md workspace instructions."""

    def detect(self, workspace: Path | None = None) -> AdapterDetectionResult:
        if os.environ.get("ANTIGRAVITY_AGENT") or os.environ.get("AGY_SESSION"):
            return AdapterDetectionResult(
                detected=True,
                adapter_type="antigravity",
                agent_type="antigravity",
                reason="Antigravity environment variable detected.",
            )
        if workspace is not None and (workspace / "AGENTS.md").is_file():
            return AdapterDetectionResult(
                detected=True,
                adapter_type="antigravity",
                agent_type="antigravity",
                reason="Workspace AGENTS.md instruction file detected.",
            )
        return AdapterDetectionResult(
            detected=False,
            adapter_type="antigravity",
            agent_type="antigravity",
            reason="No Antigravity environment or AGENTS.md detected.",
        )

    def get_capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            agent_type="antigravity",
            adapter_type="antigravity",
            mcp_support=True,
            lifecycle_hooks=False,
            session_identification=True,
            task_identification=True,
            file_change_events=False,
            token_usage_telemetry=False,
            automatic_context_injection=False,
            checkpoint_support=True,
            supported_hook_events=(),
            notes=(
                "Uses MCP tools guided by workspace AGENTS.md rules; does not rely on "
                "undocumented IDE lifecycle hooks or modify global IDE configuration."
            ),
        )
