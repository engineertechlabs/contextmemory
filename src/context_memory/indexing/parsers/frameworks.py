"""Framework-specific semantic adapters activated only when the framework is detected in the project."""

from __future__ import annotations

import re
from typing import Any

from context_memory.indexing.parsers.base import (
    NormalizedRelationship,
    NormalizedSymbol,
    ParseResult,
    stable_symbol_id,
)


def apply_framework_adapters(
    *,
    detected_frameworks: set[str],
    project_id: str,
    file_id: str,
    rel_path: str,
    language: str,
    text: str,
    file_hash: str,
    result: ParseResult,
) -> ParseResult:
    """Enrich ParseResult with framework-specific symbols/relationships only for detected frameworks."""
    if not detected_frameworks:
        return result

    file_sym_id = f"file:{file_id}"
    lower_fw = {f.lower() for f in detected_frameworks}

    if "react" in lower_fw and language in {"javascript", "typescript"}:
        _adapt_react(project_id, file_sym_id, rel_path, language, text, file_hash, result)
    if "next.js" in lower_fw and language in {"javascript", "typescript"}:
        _adapt_nextjs(project_id, file_sym_id, rel_path, language, text, file_hash, result)
    if "fastapi" in lower_fw and language == "python":
        _adapt_fastapi(project_id, file_sym_id, rel_path, text, file_hash, result)
    if "flutter" in lower_fw and language == "dart":
        _adapt_flutter(project_id, file_sym_id, rel_path, text, file_hash, result)
    if "spring boot" in lower_fw and language in {"java", "kotlin"}:
        _adapt_spring_boot(project_id, file_sym_id, rel_path, language, text, file_hash, result)
    if "laravel" in lower_fw and language == "php":
        _adapt_laravel(project_id, file_sym_id, rel_path, text, file_hash, result)

    return result


def _adapt_react(
    project_id: str, file_sym_id: str, rel_path: str, language: str, text: str, file_hash: str, res: ParseResult
) -> None:
    has_jsx = bool(re.search(r"<[A-Z][A-Za-z0-9_]*[\s/>]", text))
    sym_by_name: dict[str, NormalizedSymbol] = {s.symbol_name: s for s in res.symbols}

    for s in res.symbols:
        if s.symbol_type in {"Function", "Class"}:
            if s.symbol_name.startswith("use") and len(s.symbol_name) > 3 and s.symbol_name[3].isupper():
                s.symbol_type = "Hook"
                s.framework = "React"
            elif s.symbol_name[0].isupper() and (has_jsx or "React.Component" in text or "Component" in s.signature):
                s.symbol_type = "Component"
                s.framework = "React"

    # JSX component rendering relationships (<ChildComponent ... />)
    comp_names = {s.symbol_name: s.id for s in res.symbols if s.symbol_type == "Component"}
    for m in re.finditer(r"<([A-Z][A-Za-z0-9_]*)\b", text):
        child_name = m.group(1)
        if child_name in comp_names:
            res.relationships.append(
                NormalizedRelationship(file_sym_id, comp_names[child_name], "RENDERS", "verified", f"jsx:<{child_name}>")
            )

    # Event handler bindings (onClick={handleClick})
    for m in re.finditer(r"\b(on[A-Z][A-Za-z]+)=\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}", text):
        handler = m.group(2)
        if handler in sym_by_name:
            res.relationships.append(
                NormalizedRelationship(file_sym_id, sym_by_name[handler].id, "HANDLES_EVENT", "verified", m.group(1))
            )


def _adapt_nextjs(
    project_id: str, file_sym_id: str, rel_path: str, language: str, text: str, file_hash: str, res: ParseResult
) -> None:
    norm = rel_path.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    is_app_route = "/app/" in f"/{norm}" and base in {"page.tsx", "page.jsx", "page.ts", "page.js", "layout.tsx", "layout.jsx", "route.ts", "route.js", "middleware.ts", "middleware.js"}
    is_pages_route = "/pages/" in f"/{norm}"
    if is_app_route or is_pages_route:
        route_path = "/" + re.sub(r"/(page|layout|route)\.[tj]sx?$", "", norm)
        rid = stable_symbol_id(project_id, rel_path, "Route", file_sym_id, route_path, 1)
        directive = "client" if "'use client'" in text[:200] or '"use client"' in text[:200] else ("server" if "'use server'" in text[:200] else "default")
        res.symbols.append(
            NormalizedSymbol(
                id=rid,
                project_id=project_id,
                parent_id=file_sym_id,
                file_path=rel_path,
                symbol_name=route_path,
                symbol_type="Route",
                language=language,
                framework="Next.js",
                line_start=1,
                line_end=1,
                signature=f"Next.js {base} ({directive})",
                source_hash=file_hash,
            )
        )
        res.relationships.append(NormalizedRelationship(file_sym_id, rid, "ROUTES_TO", "verified", f"nextjs:{base}"))


def _adapt_fastapi(
    project_id: str, file_sym_id: str, rel_path: str, text: str, file_hash: str, res: ParseResult
) -> None:
    for m in re.finditer(r"""@([A-Za-z_][A-Za-z0-9_]*)\.(get|post|put|delete|patch|websocket)\(\s*['"]([^'"]+)['"]""", text):
        ln = text.count("\n", 0, m.start()) + 1
        method = m.group(2).upper()
        path = m.group(3)
        ep_name = f"{method} {path}"
        eid = stable_symbol_id(project_id, rel_path, "Endpoint", file_sym_id, ep_name, ln)
        res.symbols.append(
            NormalizedSymbol(
                id=eid,
                project_id=project_id,
                parent_id=file_sym_id,
                file_path=rel_path,
                symbol_name=ep_name,
                symbol_type="Endpoint",
                language="python",
                framework="FastAPI",
                line_start=ln,
                line_end=ln,
                signature=f"@{m.group(1)}.{m.group(2)}(\"{path}\")",
                source_hash=file_hash,
            )
        )
        res.relationships.append(NormalizedRelationship(file_sym_id, eid, "ROUTES_TO", "verified", "fastapi_decorator"))
    for dm in re.finditer(r"""Depends\(\s*([A-Za-z_][A-Za-z0-9_]*)""", text):
        dep_name = dm.group(1)
        for s in res.symbols:
            if s.symbol_name == dep_name:
                res.relationships.append(NormalizedRelationship(file_sym_id, s.id, "DEPENDS_ON", "verified", "fastapi_depends"))


def _adapt_flutter(
    project_id: str, file_sym_id: str, rel_path: str, text: str, file_hash: str, res: ParseResult
) -> None:
    for s in res.symbols:
        if s.symbol_type == "Class" and ("StatelessWidget" in s.signature or "StatefulWidget" in s.signature):
            s.symbol_type = "Component"
            s.framework = "Flutter"
    for rm in re.finditer(r"""(?:Navigator\.pushNamed\([^,]+,\s*|GoRoute\(\s*path:\s*)['"]([^'"]+)['"]""", text):
        ln = text.count("\n", 0, rm.start()) + 1
        rpath = rm.group(1)
        rid = stable_symbol_id(project_id, rel_path, "Route", file_sym_id, rpath, ln)
        res.symbols.append(
            NormalizedSymbol(
                id=rid,
                project_id=project_id,
                parent_id=file_sym_id,
                file_path=rel_path,
                symbol_name=rpath,
                symbol_type="Route",
                language="dart",
                framework="Flutter",
                line_start=ln,
                line_end=ln,
                signature=f"route:{rpath}",
                source_hash=file_hash,
            )
        )
        res.relationships.append(NormalizedRelationship(file_sym_id, rid, "ROUTES_TO", "verified", "flutter_route"))


def _adapt_spring_boot(
    project_id: str, file_sym_id: str, rel_path: str, language: str, text: str, file_hash: str, res: ParseResult
) -> None:
    for s in res.symbols:
        if s.symbol_type == "Class":
            s.framework = "Spring Boot"
    for m in re.finditer(r"""@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping|RequestMapping)\(\s*(?:value\s*=\s*)?['"]([^'"]+)['"]""", text):
        ln = text.count("\n", 0, m.start()) + 1
        ep = f"{m.group(1).replace('Mapping', '').upper()} {m.group(2)}"
        eid = stable_symbol_id(project_id, rel_path, "Endpoint", file_sym_id, ep, ln)
        res.symbols.append(
            NormalizedSymbol(
                id=eid,
                project_id=project_id,
                parent_id=file_sym_id,
                file_path=rel_path,
                symbol_name=ep,
                symbol_type="Endpoint",
                language=language,
                framework="Spring Boot",
                line_start=ln,
                line_end=ln,
                signature=m.group(0),
                source_hash=file_hash,
            )
        )
        res.relationships.append(NormalizedRelationship(file_sym_id, eid, "ROUTES_TO", "verified", "spring_mapping"))


def _adapt_laravel(
    project_id: str, file_sym_id: str, rel_path: str, text: str, file_hash: str, res: ParseResult
) -> None:
    for m in re.finditer(r"""Route::(get|post|put|delete|patch)\(\s*['"]([^'"]+)['"]""", text):
        ln = text.count("\n", 0, m.start()) + 1
        ep = f"{m.group(1).upper()} {m.group(2)}"
        eid = stable_symbol_id(project_id, rel_path, "Route", file_sym_id, ep, ln)
        res.symbols.append(
            NormalizedSymbol(
                id=eid,
                project_id=project_id,
                parent_id=file_sym_id,
                file_path=rel_path,
                symbol_name=ep,
                symbol_type="Route",
                language="php",
                framework="Laravel",
                line_start=ln,
                line_end=ln,
                signature=m.group(0),
                source_hash=file_hash,
            )
        )
        res.relationships.append(NormalizedRelationship(file_sym_id, eid, "ROUTES_TO", "verified", "laravel_route"))
