"""Registry for universal agent adapters."""

from __future__ import annotations

from typing import Any

from context_memory.integrations.agents.antigravity.adapter import AntigravityAdapter
from context_memory.integrations.agents.base import AgentAdapter
from context_memory.integrations.agents.claude_code.adapter import ClaudeCodeAdapter
from context_memory.integrations.agents.generic_mcp.adapter import GenericMCPAdapter
from context_memory.integrations.agents.terminal.adapter import TerminalAdapter


class AgentAdapterRegistry:
    """Maintains available agent adapters and resolves them by adapter_type."""

    def __init__(self, lifecycle_manager: Any | None = None) -> None:
        self._adapters: dict[str, AgentAdapter] = {
            "generic_mcp": GenericMCPAdapter(lifecycle_manager),
            "claude_code": ClaudeCodeAdapter(lifecycle_manager),
            "antigravity": AntigravityAdapter(lifecycle_manager),
            "terminal": TerminalAdapter(lifecycle_manager),
        }

    def get(self, adapter_type: str) -> AgentAdapter:
        key = adapter_type.strip().lower()
        if key not in self._adapters:
            raise ValueError(f"Unknown adapter_type '{adapter_type}'. Available: {sorted(self._adapters.keys())}")
        return self._adapters[key]

    def list_capabilities(self) -> list[dict[str, Any]]:
        return [adapter.get_capabilities().to_dict() for adapter in self._adapters.values()]

    def all_adapters(self) -> list[AgentAdapter]:
        return list(self._adapters.values())
