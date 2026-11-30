"""Base interface, typed lifecycle events, and capability declarations for agent adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AgentCapabilities:
    """Declares what integration capabilities an agent adapter actually supports."""

    agent_type: str
    adapter_type: str
    mcp_support: bool = True
    lifecycle_hooks: bool = False
    session_identification: bool = True
    task_identification: bool = True
    file_change_events: bool = False
    token_usage_telemetry: bool = False
    automatic_context_injection: bool = False
    checkpoint_support: bool = True
    supported_hook_events: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["supported_hook_events"] = list(self.supported_hook_events)
        return d


@dataclass(frozen=True)
class AdapterDetectionResult:
    """Result of probing whether an agent environment is active."""

    detected: bool
    adapter_type: str
    agent_type: str
    reason: str


@dataclass(frozen=True)
class SessionStartEvent:
    root_path: str
    task_title: str
    agent_name: str
    client_id: str
    version: str = "1.0"


@dataclass(frozen=True)
class TaskStartEvent:
    project_id: str
    session_id: str
    task_description: str
    context_budget: int | None = None


@dataclass(frozen=True)
class FileChangeEvent:
    project_id: str
    relative_path: str
    event_type: str = "modified"


@dataclass(frozen=True)
class TaskCompleteEvent:
    session_id: str
    task_id: str | None
    task_summary: str
    completed_work: list[str] = field(default_factory=list)
    pending_work: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    candidate_memories: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class SessionEndEvent:
    session_id: str


class AgentAdapter(ABC):
    """Common interface for all universal agent adapters."""

    def __init__(self, lifecycle_manager: Any | None = None) -> None:
        self.lifecycle = lifecycle_manager

    @abstractmethod
    def detect(self, workspace: Path | None = None) -> AdapterDetectionResult:
        """Detect whether this agent environment is active."""

    @abstractmethod
    def get_capabilities(self) -> AgentCapabilities:
        """Return honest, documented capabilities for this adapter."""

    def on_session_start(self, event: SessionStartEvent) -> dict[str, Any]:
        if not self.lifecycle:
            return {"status": "no_lifecycle_manager", "adapter": self.get_capabilities().adapter_type}
        return self.lifecycle.on_session_start(
            root_path=event.root_path,
            task_title=event.task_title,
            agent_name=event.agent_name,
            client_id=event.client_id,
        )

    def on_task_start(self, event: TaskStartEvent) -> dict[str, Any]:
        if not self.lifecycle:
            return {"status": "no_lifecycle_manager", "adapter": self.get_capabilities().adapter_type}
        return self.lifecycle.on_task_start(
            project_id=event.project_id,
            task_description=event.task_description,
            context_budget=event.context_budget,
            session_id=event.session_id,
        )

    def on_file_change(self, event: FileChangeEvent) -> dict[str, Any]:
        if not self.lifecycle:
            return {"status": "no_lifecycle_manager", "adapter": self.get_capabilities().adapter_type}
        return self.lifecycle.on_file_change(
            project_id=event.project_id,
            relative_path=event.relative_path,
            event_type=event.event_type,
        )

    def on_task_complete(self, event: TaskCompleteEvent) -> dict[str, Any]:
        if not self.lifecycle:
            return {"status": "no_lifecycle_manager", "adapter": self.get_capabilities().adapter_type}
        return self.lifecycle.on_task_complete(
            session_id=event.session_id,
            task_summary=event.task_summary,
            completed_work=event.completed_work,
            pending_work=event.pending_work,
            modified_files=event.modified_files,
            candidate_memories=event.candidate_memories,
        )

    def on_session_end(self, event: SessionEndEvent) -> dict[str, Any]:
        if not self.lifecycle:
            return {"status": "no_lifecycle_manager", "adapter": self.get_capabilities().adapter_type}
        return self.lifecycle.on_session_end(session_id=event.session_id)
