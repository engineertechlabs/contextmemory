"""Project root scanner using os.scandir with sensitive file, symlink-escape, and per-project overrides."""

from __future__ import annotations

import fnmatch
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from context_memory.config.settings import Settings


@dataclass(frozen=True)
class ScannedFile:
    """Metadata collected during fast os.scandir traversal."""

    path: Path
    relative_path: str
    size: int
    mtime: float


class ProjectScanner:
    """Discovers indexable files in a project while excluding sensitive/ignored paths."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._default_excluded_re = self._compile_patterns(settings.excluded_files)

    @staticmethod
    def _compile_patterns(patterns: list[str]) -> re.Pattern[str] | None:
        if not patterns:
            return None
        joined = "|".join(fnmatch.translate(p) for p in patterns)
        return re.compile(joined)

    def detect_project_type(self, root: Path) -> str:
        """Infer primary project type from marker files."""
        markers = [
            ("pyproject.toml", "python"),
            ("setup.py", "python"),
            ("requirements.txt", "python"),
            ("package.json", "javascript/typescript"),
            ("Cargo.toml", "rust"),
            ("go.mod", "go"),
            ("pom.xml", "java"),
            ("build.gradle", "java/kotlin"),
            ("Gemfile", "ruby"),
        ]
        for filename, ptype in markers:
            if (root / filename).exists():
                return ptype
        return "generic"

    def _load_project_rules(self, root: Path) -> dict[str, Any]:
        """Load optional .contextmemory.toml overrides from project root."""
        excluded_dirs = set(self.settings.excluded_dirs)
        excluded_files = list(self.settings.excluded_files)
        include_files: list[str] = []
        max_size = self.settings.max_file_size_bytes

        override_file = root / ".contextmemory.toml"
        if override_file.is_file():
            try:
                with override_file.open("rb") as f:
                    data = tomllib.load(f)
                idx = data.get("indexing", data)
                if isinstance(idx.get("excluded_dirs"), list):
                    excluded_dirs.update(str(d) for d in idx["excluded_dirs"])
                if isinstance(idx.get("excluded_files"), list):
                    excluded_files.extend(str(p) for p in idx["excluded_files"])
                if isinstance(idx.get("include_files"), list):
                    include_files = [str(p) for p in idx["include_files"]]
                if "max_file_size_bytes" in idx:
                    max_size = int(idx["max_file_size_bytes"])
            except Exception:
                pass

        return {
            "excluded_dirs": excluded_dirs,
            "excluded_files": excluded_files,
            "include_files": include_files,
            "max_file_size_bytes": max_size,
        }

    def is_excluded_path(self, root_path: Path, candidate_path: Path) -> bool:
        """Return True if candidate_path escapes root or matches excluded dirs/files."""
        root = root_path.resolve()
        try:
            resolved = candidate_path.resolve()
        except OSError:
            return True

        if not resolved.is_relative_to(root):
            return True

        rules = self._load_project_rules(root)
        rel = resolved.relative_to(root)
        rel_posix = rel.as_posix()

        if rules["include_files"] and (
            self._matches_any(rel.name, rules["include_files"])
            or self._matches_any(rel_posix, rules["include_files"])
        ):
            return False

        for part in rel.parts[:-1]:
            if part in rules["excluded_dirs"] or part.startswith(".git"):
                return True

        compiled_excluded = (
            self._default_excluded_re
            if len(rules["excluded_files"]) == len(self.settings.excluded_files)
            else self._compile_patterns(rules["excluded_files"])
        )
        return self._matches_any(rel.name, rules["excluded_files"], compiled_excluded) or self._matches_any(
            rel_posix, rules["excluded_files"], compiled_excluded
        )

    def scan_with_metadata(self, root_path: Path) -> list[ScannedFile]:
        """Fast os.scandir traversal collecting relative_path, size, and mtime without reading file bytes."""
        root = root_path.resolve()
        if not root.is_dir():
            return []

        rules = self._load_project_rules(root)
        excluded_dirs: set[str] = rules["excluded_dirs"]
        excluded_files: list[str] = rules["excluded_files"]
        compiled_excluded = (
            self._default_excluded_re
            if len(excluded_files) == len(self.settings.excluded_files)
            else self._compile_patterns(excluded_files)
        )
        include_files: list[str] = rules["include_files"]
        compiled_include = self._compile_patterns(include_files) if include_files else None
        max_size: int = rules["max_file_size_bytes"]
        discovered: list[ScannedFile] = []

        def _walk_dir(dir_path: str, rel_prefix: str) -> None:
            try:
                with os.scandir(dir_path) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                return

            for entry in entries:
                name = entry.name
                try:
                    is_sym = entry.is_symlink()
                    if entry.is_dir(follow_symlinks=False):
                        if is_sym or name in excluded_dirs or name.startswith(".git"):
                            continue
                        sub_rel = f"{rel_prefix}/{name}" if rel_prefix else name
                        _walk_dir(entry.path, sub_rel)
                        continue

                    if not entry.is_file(follow_symlinks=False):
                        if is_sym:
                            resolved = Path(entry.path).resolve()
                            if not resolved.is_relative_to(root) or not resolved.is_file():
                                continue
                        else:
                            continue

                    rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name
                    if compiled_include is not None:
                        force_include = bool(compiled_include.match(name) or compiled_include.match(rel_posix))
                        if not force_include and compiled_excluded is not None and (
                            compiled_excluded.match(name) or compiled_excluded.match(rel_posix)
                        ):
                            continue
                    elif compiled_excluded is not None and compiled_excluded.match(name):
                        continue

                    stat = entry.stat(follow_symlinks=False)
                    if stat.st_size > max_size:
                        continue
                    discovered.append(
                        ScannedFile(
                            path=Path(entry.path),
                            relative_path=rel_posix,
                            size=stat.st_size,
                            mtime=stat.st_mtime,
                        )
                    )
                except OSError:
                    continue

        _walk_dir(str(root), "")
        return discovered

    def scan(self, root_path: Path) -> list[Path]:
        """Return sorted list of eligible file Paths under root_path."""
        return [sf.path for sf in self.scan_with_metadata(root_path)]

    @staticmethod
    def _matches_any(name: str, patterns: list[str], compiled: Any | None = None) -> bool:
        if compiled is not None:
            return bool(compiled.match(name))
        for pattern in patterns:
            if fnmatch.fnmatch(name, pattern):
                return True
        return False
