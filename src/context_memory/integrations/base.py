"""Generic agent integration capability declarations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentCapabilities:
    """Declares which automatic lifecycle hooks a coding agent adapter supports."""

    agent_name: str
    supports_session_start: bool = True
    supports_task_start: bool = True
    supports_file_change: bool = False
    supports_task_complete: bool = False
    supports_session_end: bool = True
    notes: str = ""


class AgentAdapter:
    """Base interface for agent-specific lifecycle integrations."""

    def __init__(self, capabilities: AgentCapabilities) -> None:
        self.capabilities = capabilities
