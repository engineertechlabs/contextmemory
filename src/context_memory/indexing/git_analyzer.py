"""Lightweight git metadata helper using the git CLI when available."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


class GitAnalyzer:
    """Reads optional git repository metadata without requiring git."""

    def get_repo_info(self, root_path: Path) -> dict[str, Any]:
        root = root_path.resolve()
        if not (root / ".git").exists():
            return {"is_git_repo": False}

        branch = self._run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
        commit = self._run_git(root, ["rev-parse", "--short", "HEAD"])
        return {
            "is_git_repo": True,
            "branch": branch or "unknown",
            "head_commit": commit or "unknown",
        }

    @staticmethod
    def _run_git(root: Path, args: list[str]) -> str | None:
        try:
            res = subprocess.run(
                ["git", *args],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                return res.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        return None
