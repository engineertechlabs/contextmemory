"""Multi-signal dynamic project technology, language, and framework detector."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class DetectedTechnology:
    """Evidence-backed technology detection result."""

    name: str
    category: str  # language | markup | styling | framework | build | package_manager | config | database | api | infra
    confidence: float
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "confidence": round(self.confidence, 2),
            "evidence": self.evidence[:10],
        }


_LANG_CATEGORY: dict[str, str] = {
    "html": "markup",
    "xml": "markup",
    "markdown": "markup",
    "css": "styling",
    "scss": "styling",
    "sass": "styling",
    "json": "config",
    "yaml": "config",
    "toml": "config",
    "sql": "database",
}


class TechnologyDetector:
    """Detects languages, frameworks, build tools, package managers, and databases from manifests & files."""

    def detect(self, root_path: Path, indexed_files: list[dict[str, Any]]) -> list[DetectedTechnology]:
        """Detect project technologies using file extensions, manifests, and dependency declarations."""
        found: dict[tuple[str, str], DetectedTechnology] = {}

        def _add(name: str, category: str, confidence: float, ev: str) -> None:
            key = (name.lower(), category)
            if key not in found:
                found[key] = DetectedTechnology(name=name, category=category, confidence=confidence, evidence=[ev])
            else:
                cur = found[key]
                cur.confidence = max(cur.confidence, confidence)
                if ev not in cur.evidence:
                    cur.evidence.append(ev)

        # 1. Languages from actual indexed files
        lang_counts: dict[str, int] = {}
        rel_paths: set[str] = set()
        for f in indexed_files:
            rel = f.get("relative_path", "")
            rel_paths.add(rel)
            lang = (f.get("language") or "").lower()
            if lang and lang not in {"text", "unknown"}:
                lang_counts[lang] = lang_counts.get(lang, 0) + 1

        for lang, cnt in sorted(lang_counts.items()):
            cat = _LANG_CATEGORY.get(lang, "language")
            conf = min(1.0, 0.75 + 0.05 * min(cnt, 5))
            _add(lang, cat, conf, f"{cnt} indexed {lang} file(s)")

        # 2. Manifests, build systems, and dependency declarations
        self._inspect_package_json(root_path, _add)
        self._inspect_pyproject(root_path, _add)
        self._inspect_requirements(root_path, _add)
        self._inspect_cargo(root_path, _add)
        self._inspect_go_mod(root_path, _add)
        self._inspect_java_manifests(root_path, _add)
        self._inspect_composer(root_path, _add)
        self._inspect_pubspec(root_path, _add)
        self._inspect_build_infra(root_path, rel_paths, _add)

        return sorted(found.values(), key=lambda t: (-t.confidence, t.category, t.name))

    def _read_text(self, path: Path) -> str | None:
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def _inspect_package_json(self, root: Path, add) -> None:
        raw = self._read_text(root / "package.json")
        if not raw:
            return
        add("npm", "package_manager", 0.9, "package.json")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(data, dict):
            return
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        dep_map = {
            "react": ("React", "framework"),
            "next": ("Next.js", "framework"),
            "vue": ("Vue", "framework"),
            "@angular/core": ("Angular", "framework"),
            "svelte": ("Svelte", "framework"),
            "express": ("Express", "framework"),
            "@nestjs/core": ("NestJS", "framework"),
            "typescript": ("typescript", "language"),
            "prisma": ("Prisma", "database"),
            "mongoose": ("MongoDB", "database"),
            "pg": ("PostgreSQL", "database"),
        }
        for pkg, (label, cat) in dep_map.items():
            if pkg in deps:
                add(label, cat, 0.95, f"package.json:{pkg}")
        if (root / "tsconfig.json").is_file():
            add("typescript", "language", 0.95, "tsconfig.json")
        if (root / "pnpm-lock.yaml").is_file():
            add("pnpm", "package_manager", 0.95, "pnpm-lock.yaml")
        elif (root / "yarn.lock").is_file():
            add("yarn", "package_manager", 0.95, "yarn.lock")

    def _inspect_pyproject(self, root: Path, add) -> None:
        raw = self._read_text(root / "pyproject.toml")
        if not raw:
            return
        add("python", "language", 0.95, "pyproject.toml")
        if (root / "uv.lock").is_file():
            add("uv", "package_manager", 0.95, "uv.lock")
        try:
            data = tomllib.loads(raw)
        except tomllib.TOMLDecodeError:
            return
        deps_list: list[str] = []
        proj = data.get("project") or {}
        deps_list.extend(str(d) for d in (proj.get("dependencies") or []))
        for opt in (proj.get("optional-dependencies") or {}).values():
            if isinstance(opt, list):
                deps_list.extend(str(d) for d in opt)
        poetry_deps = ((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
        if isinstance(poetry_deps, dict):
            deps_list.extend(poetry_deps.keys())
        self._match_python_deps(deps_list, "pyproject.toml", add)

    def _inspect_requirements(self, root: Path, add) -> None:
        raw = self._read_text(root / "requirements.txt")
        if not raw:
            return
        add("pip", "package_manager", 0.9, "requirements.txt")
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self._match_python_deps(lines, "requirements.txt", add)

    @staticmethod
    def _match_python_deps(deps: list[str], source: str, add) -> None:
        joined = " ".join(deps).lower()
        checks = [
            ("fastapi", "FastAPI", "framework"),
            ("django", "Django", "framework"),
            ("flask", "Flask", "framework"),
            ("starlette", "Starlette", "framework"),
            ("sqlalchemy", "SQLAlchemy", "database"),
            ("psycopg", "PostgreSQL", "database"),
            ("pymongo", "MongoDB", "database"),
        ]
        for needle, label, cat in checks:
            if re.search(rf"\b{re.escape(needle)}\b", joined):
                add(label, cat, 0.92, f"{source}:{needle}")

    def _inspect_cargo(self, root: Path, add) -> None:
        if (root / "Cargo.toml").is_file():
            add("rust", "language", 0.98, "Cargo.toml")
            add("Cargo", "build", 0.98, "Cargo.toml")

    def _inspect_go_mod(self, root: Path, add) -> None:
        if (root / "go.mod").is_file():
            add("go", "language", 0.98, "go.mod")
            add("Go Modules", "package_manager", 0.98, "go.mod")

    def _inspect_java_manifests(self, root: Path, add) -> None:
        pom = self._read_text(root / "pom.xml")
        if pom:
            add("java", "language", 0.95, "pom.xml")
            add("Maven", "build", 0.95, "pom.xml")
            if "spring-boot" in pom.lower():
                add("Spring Boot", "framework", 0.95, "pom.xml:spring-boot")
        for gname in ("build.gradle", "build.gradle.kts"):
            gradle = self._read_text(root / gname)
            if gradle:
                add("Gradle", "build", 0.95, gname)
                if "spring-boot" in gradle.lower() or "org.springframework.boot" in gradle:
                    add("Spring Boot", "framework", 0.95, f"{gname}:spring-boot")

    def _inspect_composer(self, root: Path, add) -> None:
        raw = self._read_text(root / "composer.json")
        if not raw:
            return
        add("php", "language", 0.95, "composer.json")
        add("Composer", "package_manager", 0.95, "composer.json")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        req = {**(data.get("require") or {}), **(data.get("require-dev") or {})}
        if "laravel/framework" in req:
            add("Laravel", "framework", 0.96, "composer.json:laravel/framework")
        if any(k.startswith("symfony/") for k in req):
            add("Symfony", "framework", 0.92, "composer.json:symfony/*")

    def _inspect_pubspec(self, root: Path, add) -> None:
        raw = self._read_text(root / "pubspec.yaml")
        if not raw:
            return
        add("dart", "language", 0.95, "pubspec.yaml")
        add("Pub", "package_manager", 0.95, "pubspec.yaml")
        if re.search(r"^\s*flutter\s*:", raw, re.MULTILINE):
            add("Flutter", "framework", 0.96, "pubspec.yaml:flutter")

    def _inspect_build_infra(self, root: Path, rel_paths: set[str], add) -> None:
        if (root / "CMakeLists.txt").is_file() or any(p.endswith("CMakeLists.txt") for p in rel_paths):
            add("CMake", "build", 0.95, "CMakeLists.txt")
        if (root / "Makefile").is_file() or any(p.endswith("Makefile") for p in rel_paths):
            add("Make", "build", 0.92, "Makefile")
        if (root / "Dockerfile").is_file() or any(p.endswith("Dockerfile") for p in rel_paths):
            add("Docker", "infra", 0.95, "Dockerfile")
        if (root / "docker-compose.yml").is_file() or (root / "docker-compose.yaml").is_file():
            add("Docker Compose", "infra", 0.92, "docker-compose.yml")
        if any(p.endswith(("openapi.yaml", "openapi.json", "swagger.json")) for p in rel_paths):
            add("OpenAPI", "api", 0.9, "openapi spec")
