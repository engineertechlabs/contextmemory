"""Automatic adapter detection for active agent environments."""

from __future__ import annotations

from pathlib import Path

from context_memory.integrations.agents.base import AdapterDetectionResult, AgentAdapter
from context_memory.integrations.agents.registry import AgentAdapterRegistry


class AgentDetector:
    """Probes registered adapters in priority order to identify the active client."""

    PRIORITY_ORDER = ("claude_code", "antigravity", "terminal", "generic_mcp")

    def __init__(self, registry: AgentAdapterRegistry) -> None:
        self.registry = registry

    def detect_best(self, workspace: Path | None = None) -> tuple[AgentAdapter, AdapterDetectionResult]:
        for name in self.PRIORITY_ORDER:
            adapter = self.registry.get(name)
            res = adapter.detect(workspace)
            if res.detected:
                return adapter, res
        fallback = self.registry.get("generic_mcp")
        return fallback, fallback.detect(workspace)
