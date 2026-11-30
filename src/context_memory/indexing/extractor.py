"""Deterministic structured knowledge extractor with strict source provenance."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from context_memory.indexing.summarizer import _strip_frontmatter


@dataclass
class ExtractedKnowledge:
    """Structured knowledge item backed by source-file evidence."""

    category: str
    title: str
    content: str
    importance: int = 3
    source_location: str = ""


_CONSTRAINT_RE = re.compile(
    r"""\b(must|never|always|do not|don't|required|forbidden|cannot|strict|ownership|rls|permission|read_write|read_only)\b""",
    re.IGNORECASE,
)
_DECISION_RE = re.compile(
    r"""\b(decided|decision|architecture|pattern|chosen|selected|uses|built with|powered by|rationale|instead of)\b""",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(
    r"""\b(auth|authentication|authorization|login|register|logout|token|session|rls|bypassroles|ownerfield)\b""",
    re.IGNORECASE,
)
_TS_IMPORT_RE = re.compile(r"""import\s+(?:[\s\S]*?from\s+)?['"]([^'"]+)['"]""")
_TS_EXPORT_RE = re.compile(
    r"""export\s+(?:default\s+)?(?:async\s+)?(?:function|class|interface|type|const)\s+([A-Za-z_][A-Za-z0-9_]*)"""
)


class KnowledgeExtractor:
    """Extracts verifiable Architecture, Decisions, Constraints, Conventions, Implementation, and Errors."""

    def extract(self, rel_path: str, language: str, text: str) -> list[ExtractedKnowledge]:
        """Return evidence-backed knowledge items for a file; never invents unsupported details."""
        name = Path(rel_path).name.lower()
        items: list[ExtractedKnowledge] = []

        if name == "package.json":
            items.extend(self._from_package_json(rel_path, text))
        elif name == "tsconfig.json":
            items.extend(self._from_tsconfig(rel_path, text))
        elif name == "pyproject.toml":
            items.extend(self._from_pyproject(rel_path, text))
        elif language == "markdown":
            items.extend(self._from_markdown(rel_path, text))
        elif language in {"javascript", "typescript", "python"}:
            items.extend(self._from_source_module(rel_path, language, text))

        return items

    def _from_package_json(self, rel_path: str, text: str) -> list[ExtractedKnowledge]:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return []
        if not isinstance(data, dict):
            return []

        items: list[ExtractedKnowledge] = []
        pkg_name = data.get("name", "unknown")
        deps = list((data.get("dependencies") or {}).keys())
        dev_deps = list((data.get("devDependencies") or {}).keys())
        scripts = data.get("scripts") or {}

        stack_desc = f"Project '{pkg_name}' defined in {rel_path}."
        if deps:
            stack_desc += f" Runtime dependencies: {', '.join(deps[:15])}."
        if dev_deps:
            stack_desc += f" Dev tooling: {', '.join(dev_deps[:12])}."
        if scripts:
            stack_desc += f" Scripts: {', '.join(f'{k}={v}' for k, v in list(scripts.items())[:6])}."

        items.append(
            ExtractedKnowledge(
                category="Architecture",
                title=f"Application stack and scripts ({pkg_name})",
                content=stack_desc,
                importance=5,
                source_location="package.json",
            )
        )
        if deps:
            items.append(
                ExtractedKnowledge(
                    category="Dependencies",
                    title=f"Node dependencies for {pkg_name}",
                    content=f"Dependencies in {rel_path}: {', '.join(deps)}.",
                    importance=4,
                    source_location="dependencies",
                )
            )
            items.append(
                ExtractedKnowledge(
                    category="Decisions",
                    title=f"Technology stack selection ({pkg_name})",
                    content=f"Selected {', '.join(deps[:8])} (with {', '.join(dev_deps[:5])}) as core application stack.",
                    importance=4,
                    source_location="package.json",
                )
            )
        return items

    def _from_tsconfig(self, rel_path: str, text: str) -> list[ExtractedKnowledge]:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return []
        opts = data.get("compilerOptions") or {}
        if not isinstance(opts, dict) or not opts:
            return []

        constraints: list[str] = []
        if opts.get("strict") is True:
            constraints.append("TypeScript strict mode is enabled (strict: true).")
        if "target" in opts:
            constraints.append(f"Target ECMAScript: {opts['target']}.")
        if "moduleResolution" in opts:
            constraints.append(f"Module resolution: {opts['moduleResolution']}.")
        if "paths" in opts:
            constraints.append(f"Path aliases configured: {json.dumps(opts['paths'])}.")
        if "jsx" in opts:
            constraints.append(f"JSX transform: {opts['jsx']}.")

        if not constraints:
            return []
        return [
            ExtractedKnowledge(
                category="Constraints",
                title="TypeScript compiler constraints",
                content=" ".join(constraints),
                importance=4,
                source_location="compilerOptions",
            )
        ]

    def _from_pyproject(self, rel_path: str, text: str) -> list[ExtractedKnowledge]:
        try:
            data = tomllib.loads(text)
        except Exception:
            return []
        proj = data.get("project") or {}
        if not isinstance(proj, dict) or not proj:
            return []
        name = proj.get("name", "python-project")
        deps = proj.get("dependencies") or []
        req_py = proj.get("requires-python", "")
        content = f"Python project '{name}' ({rel_path})."
        if req_py:
            content += f" Requires Python {req_py}."
        if deps:
            content += f" Dependencies: {', '.join(str(d) for d in deps[:15])}."
        return [
            ExtractedKnowledge(
                category="Architecture",
                title=f"Python project manifest ({name})",
                content=content,
                importance=5,
                source_location="project",
            )
        ]

    def _from_markdown(self, rel_path: str, text: str) -> list[ExtractedKnowledge]:
        items: list[ExtractedKnowledge] = []
        lower_path = rel_path.lower()
        meta, lines = _strip_frontmatter(text.splitlines())

        paragraphs: list[str] = []
        current: list[str] = []
        in_code = False
        first_heading = ""
        for raw in lines:
            s = raw.strip()
            if s.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            if s.startswith("#"):
                if not first_heading:
                    first_heading = s.lstrip("#").strip()
                if current:
                    paragraphs.append(" ".join(current))
                    current = []
            elif not s:
                if current:
                    paragraphs.append(" ".join(current))
                    current = []
            else:
                if s.startswith("|") and s.endswith("|"):
                    if set(s.replace("|", "").replace("-", "").replace(":", "").strip()) == set():
                        continue
                    cells = [c.strip().strip("`") for c in s.strip("|").split("|") if c.strip()]
                    if cells:
                        current.append(cells[0] if len(cells) == 1 else f"{cells[0]}:{cells[1]}")
                else:
                    current.append(s)
        if current:
            paragraphs.append(" ".join(current))

        if meta.get("description"):
            paragraphs.insert(0, meta["description"])

        is_arch_doc = any(
            k in lower_path
            for k in ("architecture", "readme", "overview", "schema", "concept", "agents.md", "skill.md")
        )
        if is_arch_doc and paragraphs:
            body = " ".join(paragraphs[:4])[:800]
            title = first_heading or meta.get("name") or Path(rel_path).stem
            items.append(
                ExtractedKnowledge(
                    category="Architecture",
                    title=title,
                    content=body,
                    importance=5 if "architecture" in lower_path or "schema" in lower_path else 4,
                    source_location="L1-L60",
                )
            )

        constraint_lines = [p for p in paragraphs if _CONSTRAINT_RE.search(p)][:3]
        if constraint_lines:
            items.append(
                ExtractedKnowledge(
                    category="Constraints",
                    title=f"Constraints in {Path(rel_path).name}",
                    content=" ".join(constraint_lines)[:700],
                    importance=4,
                    source_location=Path(rel_path).name,
                )
            )

        decision_lines = [p for p in paragraphs if _DECISION_RE.search(p)][:2]
        if decision_lines and any(k in lower_path for k in ("decision", "architecture", "recipe", "skill", "readme")):
            items.append(
                ExtractedKnowledge(
                    category="Decisions",
                    title=f"Design choices in {Path(rel_path).name}",
                    content=" ".join(decision_lines)[:650],
                    importance=4,
                    source_location=Path(rel_path).name,
                )
            )

        if _AUTH_RE.search(lower_path) or any(_AUTH_RE.search(p) for p in paragraphs[:3]):
            auth_paras = [p for p in paragraphs if _AUTH_RE.search(p)][:3]
            if auth_paras:
                items.append(
                    ExtractedKnowledge(
                        category="Implementation",
                        title=f"Authentication & authorization ({Path(rel_path).name})",
                        content=" ".join(auth_paras)[:700],
                        importance=4,
                        source_location=Path(rel_path).name,
                    )
                )

        if "error" in lower_path and paragraphs:
            items.append(
                ExtractedKnowledge(
                    category="Errors",
                    title=f"Error handling guide ({Path(rel_path).name})",
                    content=" ".join(paragraphs[:3])[:700],
                    importance=4,
                    source_location=Path(rel_path).name,
                )
            )

        return items

    def _from_source_module(self, rel_path: str, language: str, text: str) -> list[ExtractedKnowledge]:
        fname = Path(rel_path).name.lower()
        lower_path = rel_path.lower()
        is_entry = fname in {
            "main.tsx",
            "main.ts",
            "index.tsx",
            "index.ts",
            "app.tsx",
            "app.ts",
            "vite.config.ts",
            "mcp_server.py",
            "cli.py",
            "app.py",
        }
        is_service = any(seg in lower_path for seg in ("/services/", "/lib/", "/api/", "/core/", "/auth/"))

        if not is_entry and not is_service:
            return []

        if language == "python":
            imports = list(dict.fromkeys(re.findall(r"""^(?:from|import)\s+([A-Za-z0-9_.]+)""", text, re.MULTILINE)))
            exports = list(dict.fromkeys(re.findall(r"""^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)""", text, re.MULTILINE)))
        else:
            imports = list(dict.fromkeys(_TS_IMPORT_RE.findall(text)))
            exports = list(dict.fromkeys(_TS_EXPORT_RE.findall(text)))

        if not imports and not exports:
            return []

        items: list[ExtractedKnowledge] = []
        if is_entry:
            items.append(
                ExtractedKnowledge(
                    category="Architecture",
                    title=f"Entry point module {rel_path}",
                    content=(
                        f"{rel_path} ({language}) is an application entry/wiring module"
                        + (f" importing {', '.join(imports[:10])}" if imports else "")
                        + (f" and exporting {', '.join(exports[:8])}." if exports else ".")
                    ),
                    importance=4,
                    source_location="module",
                )
            )
        if is_service and exports:
            ext_imports = [i for i in imports if not i.startswith(".")][:8]
            items.append(
                ExtractedKnowledge(
                    category="Implementation",
                    title=f"Service/API module {rel_path}",
                    content=(
                        f"{rel_path} ({language}) exposes {', '.join(exports[:15])}"
                        + (f" using {', '.join(ext_imports)}." if ext_imports else ".")
                    ),
                    importance=4,
                    source_location="exports",
                )
            )
        return items
