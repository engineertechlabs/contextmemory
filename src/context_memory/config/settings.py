"""Configuration loading for Context Memory MCP."""

from __future__ import annotations

import hashlib
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_CONFIG_PATH = Path(__file__).with_name("defaults.toml")


@dataclass
class Settings:
    """Application configuration settings."""

    db_path: Path
    max_file_size_bytes: int = 1_048_576
    summary_max_chars: int = 1500
    excluded_dirs: list[str] = field(default_factory=list)
    excluded_files: list[str] = field(default_factory=list)
    watcher_enabled: bool = True
    debounce_seconds: float = 0.5
    reconciliation_interval_seconds: float = 60.0
    worker_count: int = 1
    sync_timeout_seconds: float = 5.0
    default_context_budget: int = 3000
    max_results_per_category: int = 10
    freshness_policy: str = "strict"
    category_weights: dict[str, float] = field(default_factory=dict)

    @property
    def summary_config_hash(self) -> str:
        """Deterministic hash of summary-affecting configuration."""
        payload = f"summary_max_chars={self.summary_max_chars}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @classmethod
    def load(cls, config_path: Path | None = None, db_path_override: Path | None = None) -> Settings:
        """Load settings from defaults.toml, optional override file, and env vars."""
        with DEFAULT_CONFIG_PATH.open("rb") as f:
            data: dict[str, Any] = tomllib.load(f)

        if config_path is not None and config_path.exists():
            with config_path.open("rb") as f:
                override = tomllib.load(f)
            for section, values in override.items():
                if isinstance(values, dict) and isinstance(data.get(section), dict):
                    data[section].update(values)
                else:
                    data[section] = values

        env_db = os.environ.get("CONTEXT_MEMORY_DB_PATH")
        raw_db = str(db_path_override) if db_path_override else (env_db or data["storage"]["db_path"])
        resolved_db = Path(raw_db).expanduser().resolve()

        indexing = data.get("indexing", {})
        watcher = data.get("watcher", {})
        retrieval = data.get("retrieval", {})

        return cls(
            db_path=resolved_db,
            max_file_size_bytes=int(indexing.get("max_file_size_bytes", 1_048_576)),
            summary_max_chars=int(indexing.get("summary_max_chars", 800)),
            excluded_dirs=list(indexing.get("excluded_dirs", [])),
            excluded_files=list(indexing.get("excluded_files", [])),
            watcher_enabled=bool(watcher.get("enabled", True)),
            debounce_seconds=float(watcher.get("debounce_seconds", 0.5)),
            reconciliation_interval_seconds=float(watcher.get("reconciliation_interval_seconds", 60.0)),
            worker_count=max(1, int(watcher.get("worker_count", 1))),
            sync_timeout_seconds=float(watcher.get("sync_timeout_seconds", 5.0)),
            default_context_budget=int(retrieval.get("default_context_budget", 3000)),
            max_results_per_category=int(retrieval.get("max_results_per_category", 10)),
            freshness_policy=str(retrieval.get("freshness_policy", "strict")),
            category_weights=dict(retrieval.get("category_weights", {})),
        )
