"""Pydantic schemas for Architecture & Dependency Explorer API."""

from __future__ import annotations

from pydantic import BaseModel


class GraphNode(BaseModel):
    id: str
    file_path: str
    label: str
    language: str
    file_type: str
    symbol_count: int = 0
    dependency_count: int = 0
    summary: str = ""
    is_unresolved: bool = False


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    target_path: str = ""
    dependency_type: str
    relation_type: str
    is_resolved: bool = True


class ArchitectureStatistics(BaseModel):
    total_files: int
    eligible_modules: int = 0
    analyzed_modules: int = 0
    modules_with_dependencies: int = 0
    resolved_edges: int = 0
    unresolved_edges: int = 0
    total_edges: int = 0
    unsupported_files: int = 0
    circular_groups: int = 0


class ArchitectureCoverage(BaseModel):
    analyzed_files: int
    eligible_modules: int = 0
    unsupported_files: int
    coverage_percentage: float
    formula: str = "analyzed_modules / eligible_modules"


class ArchitectureGraphResponse(BaseModel):
    project_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    statistics: ArchitectureStatistics
    coverage: ArchitectureCoverage
    is_partial: bool = False
    total_matching_nodes: int = 0


class FileSymbolItem(BaseModel):
    symbol_name: str
    symbol_kind: str


class DependencyLinkItem(BaseModel):
    edge_id: str
    file_id: str | None = None
    path: str
    relation_type: str
    dependency_type: str
    is_resolved: bool = True


class FileArchitectureDetailResponse(BaseModel):
    id: str
    relative_path: str
    label: str
    language: str
    file_type: str
    file_size: int
    indexed_at: str
    summary: str
    stale_memories_count: int
    symbols: list[FileSymbolItem]
    outgoing: list[DependencyLinkItem]
    incoming: list[DependencyLinkItem]


class NodeDependenciesResponse(BaseModel):
    project_id: str
    file_id: str
    outgoing: list[DependencyLinkItem]
    incoming: list[DependencyLinkItem]


class ArchitectureSearchItem(BaseModel):
    id: str
    file_path: str
    label: str
    language: str
    file_type: str


class ArchitectureSearchResponse(BaseModel):
    project_id: str
    query: str
    results: list[ArchitectureSearchItem]
