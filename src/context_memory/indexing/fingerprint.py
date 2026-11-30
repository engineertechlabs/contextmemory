"""SHA-256 fingerprinting and language detection utilities."""

from __future__ import annotations

import hashlib
from pathlib import Path

LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "zsh",
    ".sql": "sql",
    ".md": "markdown",
    ".rst": "rst",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".sass": "sass",
    ".vue": "vue",
    ".svelte": "svelte",
    ".dart": "dart",
    ".kts": "kotlin",
    ".xml": "xml",
}


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def detect_language(file_path: Path) -> str:
    """Detect programming or markup language from file extension or name."""
    name = file_path.name.lower()
    if name in {"dockerfile", "makefile", "rakefile", "gemfile"}:
        return name
    return LANGUAGE_BY_EXT.get(file_path.suffix.lower(), "text")


def is_binary_file(file_path: Path, sample_size: int = 4096) -> bool:
    """Heuristic check for binary files by looking for NUL bytes."""
    try:
        with file_path.open("rb") as f:
            chunk = f.read(sample_size)
        return b"\x00" in chunk
    except OSError:
        return True
