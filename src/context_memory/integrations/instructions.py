"""Agent-native context-first instruction, Antigravity MCP config, and connection verification."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

START_MARKER = "<!-- CONTEXT_MEMORY_INTEGRATION_START -->"
END_MARKER = "<!-- CONTEXT_MEMORY_INTEGRATION_END -->"

SUPPORTED_AGENT_TARGETS = ("antigravity", "claude_code", "generic_mcp", "terminal")

REQUIRED_BOOTSTRAP_TOOLS = (
    "project_status",
    "session_initialize",
    "session_restore",
    "context_retrieve",
    "context_prepare",
    "context_explain",
    "task_start",
    "task_checkpoint",
    "task_complete",
)


def build_antigravity_mcp_config(
    project_root: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return a validated Antigravity mcp_config.json using the official Stdio schema."""
    args: list[str] = []
    if project_root is not None:
        args.extend(["--directory", str(project_root.expanduser().resolve())])
    args.extend(["run", "context-memory", "serve"])
    if db_path is not None:
        args.extend(["--db", str(db_path.expanduser().resolve())])
    return {
        "mcpServers": {
            "context-memory": {
                "command": "uv",
                "args": args,
                "env": {},
            }
        }
    }


def build_antigravity_plugin_manifest() -> dict[str, Any]:
    """Return a workspace plugin.json manifest for .agents/plugins/context-memory/."""
    return {
        "name": "context-memory",
        "version": "0.1.0",
        "description": "Local-first persistent project memory and context orchestration MCP.",
        "mcpConfig": "mcp_config.json",
    }


def generate_agent_instructions(agent_type: str = "antigravity") -> str:
    """Generate context-first workflow instructions with explicit MCP-unavailable fallback."""
    norm = agent_type.strip().lower()
    if norm not in SUPPORTED_AGENT_TARGETS:
        raise ValueError(f"Unsupported agent_type '{agent_type}'. Allowed: {SUPPORTED_AGENT_TARGETS}")

    if norm == "terminal":
        return "\n".join(
            [
                "### Context Memory Workflow (Terminal / CLI Agents)",
                "",
                "1. **Task Initialization**: Run `context-memory status <root>` and `context-memory retrieve <root> \"<task>\"` before scanning directories.",
                "2. **Check Sufficiency**: Inspect `context_sufficiency.status`. Only read source files if status is `insufficient`, `partially_sufficient`, or `stale_evidence`.",
                "3. **Implementation**: Reuse retrieved architecture and decisions; inspect only the minimum relevant files.",
                "4. **Task Completion**: Run `context-memory sync <root>` and `context-memory save-memory <root> ...` for new architectural decisions.",
                "5. **Unavailable Fallback**: If `context-memory` fails or is unavailable, report that Context Memory is unavailable, do not claim context was retrieved, and fall back to normal selective exploration.",
            ]
        )

    header = {
        "antigravity": "### Context Memory MCP — Antigravity Context-First Workflow",
        "claude_code": "### Context Memory MCP — Claude Code Context-First Workflow",
        "generic_mcp": "### Context Memory MCP — Context-First Workflow",
    }[norm]

    return "\n".join(
        [
            header,
            "",
            "Consult Context Memory MCP **before** performing project-wide directory scans or broad file reads.",
            "",
            "1. **Task Initialization**:",
            "   - Call `context_bootstrap` (or `project_initialize` / `project_status`, `agent_register`, `session_initialize` / `session_restore`, `context_prepare` / `context_retrieve`).",
            "   - Check `context_sufficiency.status` (`sufficient`, `partially_sufficient`, `insufficient`, `stale_evidence`).",
            "2. **Implementation**:",
            "   - Reuse retrieved architecture, constraints, and decisions instead of re-scanning the codebase.",
            "   - Inspect only missing or `stale_evidence` source files selectively.",
            "   - Report missing evidence rather than assuming unverified behavior.",
            "3. **Task Completion**:",
            "   - Sync modified files (`project_sync`), record new decisions (`memory_save`), and checkpoint (`task_checkpoint` / `session_checkpoint`).",
            "4. **When MCP Is Unavailable**:",
            "   - Explicitly report that Context Memory MCP is unavailable (never claim context was retrieved).",
            "   - Fall back to normal selective project exploration so development is never blocked.",
            "   - Record the failed attempt when possible (e.g., via `exploration_record` once available).",
        ]
    )


def upsert_agents_md(workspace: Path, section_body: str) -> Path:
    """Insert or update the Context Memory section in AGENTS.md without overwriting user rules."""
    target = workspace / "AGENTS.md"
    block = f"{START_MARKER}\n{section_body.strip()}\n{END_MARKER}"
    if target.is_file():
        existing = target.read_text(encoding="utf-8")
        if START_MARKER in existing and END_MARKER in existing:
            pre, rest = existing.split(START_MARKER, 1)
            _, post = rest.split(END_MARKER, 1)
            updated = pre.rstrip() + ("\n\n" if pre.strip() else "") + block + ("\n" + post.lstrip() if post.strip() else "\n")
        else:
            sep = "\n\n" if existing.strip() else ""
            updated = existing.rstrip() + sep + block + "\n"
        target.write_text(updated, encoding="utf-8")
    else:
        target.write_text(f"# Agent Instructions\n\n{block}\n", encoding="utf-8")
    return target


def _antigravity_config_candidates(workspace: Path, *, include_global: bool = True) -> list[tuple[str, Path]]:
    """Return Antigravity MCP config candidates in strict precedence order."""
    candidates: list[tuple[str, Path]] = [
        ("workspace_antigravity", workspace / ".agents" / "mcp_config.json"),
        ("workspace_antigravity", workspace / ".agent" / "mcp_config.json"),
    ]
    ws_plugins = workspace / ".agents" / "plugins"
    if ws_plugins.is_dir():
        for p in sorted(ws_plugins.glob("*/mcp_config.json")):
            candidates.append(("workspace_plugin", p))
    if include_global:
        global_cfg = Path.home() / ".gemini" / "config" / "mcp_config.json"
        candidates.append(("global_antigravity", global_cfg))
        global_plugins = Path.home() / ".gemini" / "config" / "plugins"
        if global_plugins.is_dir():
            for p in sorted(global_plugins.glob("*/mcp_config.json")):
                candidates.append(("global_plugin", p))
    candidates.append(("generic_mcp_json", workspace / ".mcp.json"))
    return candidates


def detect_antigravity_mcp_config(workspace: Path, *, include_global: bool = True) -> dict[str, Any]:
    """Check Antigravity MCP config paths in precedence order and detect conflicts/invalid files."""
    ws = workspace.expanduser().resolve()
    invalid_files: list[dict[str, str]] = []
    valid_matches: list[dict[str, Any]] = []
    checked_files: list[dict[str, Any]] = []

    for scope, cand in _antigravity_config_candidates(ws, include_global=include_global):
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            err = f"Invalid JSON: {exc}"
            invalid_files.append({"scope": scope, "path": str(cand), "error": err})
            checked_files.append({"scope": scope, "path": str(cand), "valid": False, "error": err})
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            err = "Missing 'mcpServers' object"
            invalid_files.append({"scope": scope, "path": str(cand), "error": err})
            checked_files.append({"scope": scope, "path": str(cand), "valid": False, "error": err})
            continue
        if "context-memory" in servers:
            srv = servers["context-memory"]
            if not isinstance(srv, dict) or (not srv.get("command") and not srv.get("url") and not srv.get("serverUrl")):
                err = "Invalid 'context-memory' entry: missing command or url"
                invalid_files.append({"scope": scope, "path": str(cand), "error": err})
                checked_files.append({"scope": scope, "path": str(cand), "valid": False, "error": err})
                continue
            entry = {"scope": scope, "config_path": str(cand), "server": srv}
            valid_matches.append(entry)
            checked_files.append({"scope": scope, "path": str(cand), "valid": True, "has_context_memory": True})
        else:
            checked_files.append({"scope": scope, "path": str(cand), "valid": True, "has_context_memory": False})

    if valid_matches:
        primary = valid_matches[0]
        conflicts = [
            {"scope": m["scope"], "config_path": m["config_path"], "shadowed_by": primary["config_path"]}
            for m in valid_matches[1:]
        ]
        return {
            "configured": True,
            "scope": primary["scope"],
            "config_path": primary["config_path"],
            "server": primary["server"],
            "conflicts": conflicts,
            "invalid_files": invalid_files,
            "checked_files": checked_files,
        }

    return {
        "configured": False,
        "scope": None,
        "config_path": None,
        "server": None,
        "conflicts": [],
        "invalid_files": invalid_files,
        "checked_files": checked_files,
    }


def _probe_stdio_mcp_server(
    command: str,
    args: list[str],
    env_overrides: dict[str, str] | None = None,
    *,
    cwd: Path | None = None,
    timeout_seconds: float = 12.0,
) -> dict[str, Any]:
    """Spawn the configured stdio MCP server and run initialize -> tools/list -> tools/call."""
    import time

    env = os.environ.copy()
    if env_overrides:
        env.update({str(k): str(v) for k, v in env_overrides.items()})

    try:
        proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(cwd) if cwd else None,
            env=env,
        )
    except OSError as exc:
        return {
            "status": "server_start_failed",
            "error": str(exc),
            "tools": [],
            "callable_verified": False,
        }

    assert proc.stdin is not None and proc.stdout is not None
    responses: dict[int, dict[str, Any]] = {}
    deadline = time.monotonic() + timeout_seconds

    def _send(msg: dict[str, Any]) -> None:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def _read_until(target_id: int) -> dict[str, Any] | None:
        while time.monotonic() < deadline:
            if proc.poll() is not None and target_id not in responses:
                break
            line = proc.stdout.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and isinstance(msg.get("id"), int):
                responses[msg["id"]] = msg
                if msg["id"] == target_id:
                    return msg
        return responses.get(target_id)

    try:
        _send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "cm-verifier", "version": "1.0"}}})
        init_msg = _read_until(1)
        if not init_msg or "error" in init_msg:
            err = proc.stderr.read().strip() if proc.stderr else ""
            return {
                "status": "server_start_failed",
                "error": err or "MCP initialize handshake failed",
                "tools": [],
                "callable_verified": False,
            }

        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools_msg = _read_until(2) or {}
        tool_objs = (tools_msg.get("result") or {}).get("tools") or []
        tool_names = [t.get("name") for t in tool_objs if isinstance(t, dict) and t.get("name")]
        if not tool_names:
            return {
                "status": "server_connected",
                "error": "Connected to MCP server, but no tools were discovered.",
                "tools": [],
                "callable_verified": False,
            }

        _send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "agent_capabilities", "arguments": {"adapter_type": "antigravity"}}})
        call_msg = _read_until(3) or {}
        callable_ok = "result" in call_msg and "error" not in call_msg and not bool((call_msg.get("result") or {}).get("isError"))
        return {
            "status": "tools_callable" if callable_ok else "tools_discovered",
            "error": None if callable_ok else "Discovered tools, but tools/call probe failed.",
            "tools": tool_names,
            "callable_verified": callable_ok,
            "probe_response": call_msg.get("result") if callable_ok else None,
        }
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def verify_agent_connection(
    workspace: Path,
    *,
    agent_type: str = "antigravity",
    include_global: bool = True,
    timeout_seconds: float = 12.0,
) -> dict[str, Any]:
    """Verify native MCP configuration, stdio transport startup, tool discovery, and callability."""
    ws = workspace.expanduser().resolve()
    cfg = detect_antigravity_mcp_config(ws, include_global=include_global)

    if not cfg["configured"]:
        if cfg["invalid_files"]:
            return {
                "workspace": str(ws),
                "agent": agent_type,
                "status": "configuration_invalid",
                "states_reached": ["configuration_exists", "configuration_invalid"],
                "checks": {
                    "configuration_exists": True,
                    "configuration_valid": False,
                    "server_starts": False,
                    "tools_discovered": False,
                    "tools_executed": False,
                    "ide_integration_confirmed": False,
                },
                "config_scope": None,
                "config_path": cfg["invalid_files"][0]["path"],
                "conflicts": cfg["conflicts"],
                "invalid_files": cfg["invalid_files"],
                "missing_required_tools": list(REQUIRED_BOOTSTRAP_TOOLS),
                "ide_session_note": "Fix invalid mcp_config.json before Antigravity can load the server.",
            }
        return {
            "workspace": str(ws),
            "agent": agent_type,
            "status": "configuration_missing",
            "states_reached": ["configuration_missing"],
            "checks": {
                "configuration_exists": False,
                "configuration_valid": False,
                "server_starts": False,
                "tools_discovered": False,
                "tools_executed": False,
                "ide_integration_confirmed": False,
            },
            "config_scope": None,
            "config_path": None,
            "conflicts": [],
            "invalid_files": [],
            "missing_required_tools": list(REQUIRED_BOOTSTRAP_TOOLS),
            "ide_session_note": "No Antigravity mcp_config.json entry found for context-memory.",
        }

    srv = cfg["server"]
    cmd = srv.get("command")
    args = list(srv.get("args") or [])
    env_overrides = srv.get("env") if isinstance(srv.get("env"), dict) else None

    if not cmd:
        return {
            "workspace": str(ws),
            "agent": agent_type,
            "status": "connection_unverified",
            "states_reached": ["configuration_exists", "configuration_valid", "connection_unverified"],
            "checks": {
                "configuration_exists": True,
                "configuration_valid": True,
                "server_starts": False,
                "tools_discovered": False,
                "tools_executed": False,
                "ide_integration_confirmed": False,
            },
            "config_scope": cfg["scope"],
            "config_path": cfg["config_path"],
            "conflicts": cfg["conflicts"],
            "invalid_files": cfg["invalid_files"],
            "missing_required_tools": [],
            "ide_session_note": "Remote Streamable HTTP server configured; stdio probe skipped and live IDE integration unconfirmed.",
        }

    probe = _probe_stdio_mcp_server(
        cmd,
        args,
        env_overrides,
        cwd=ws,
        timeout_seconds=timeout_seconds,
    )
    server_starts = probe["status"] in ("server_connected", "tools_discovered", "tools_callable")
    tools_discovered = probe["status"] in ("tools_discovered", "tools_callable")
    tools_executed = probe["status"] == "tools_callable"

    states = ["configuration_exists", "configuration_valid"]
    if probe["status"] == "server_start_failed":
        states.append("server_start_failed")
    elif probe["status"] == "server_connected":
        states.append("server_connected")
    elif probe["status"] == "tools_discovered":
        states.extend(["server_connected", "tools_discovered"])
    else:
        states.extend(["server_connected", "tools_discovered", "tools_callable"])

    discovered = set(probe["tools"])
    missing_tools = [t for t in REQUIRED_BOOTSTRAP_TOOLS if t not in discovered]

    # Never claim live IDE integration from an independent stdio probe alone.
    ide_note = (
        f"Tested stdio MCP server from {cfg['config_path']} ({cfg['scope']}). "
        "Live Antigravity IDE integration is NOT confirmed by this standalone stdio probe; "
        "verify in Antigravity IDE (Additional Options (...) > MCP Servers) and reload if needed."
    )

    return {
        "workspace": str(ws),
        "agent": agent_type,
        "status": probe["status"],
        "states_reached": states,
        "checks": {
            "configuration_exists": True,
            "configuration_valid": True,
            "server_starts": server_starts,
            "tools_discovered": tools_discovered,
            "tools_executed": tools_executed,
            "ide_integration_confirmed": False,
        },
        "config_scope": cfg["scope"],
        "config_path": cfg["config_path"],
        "conflicts": cfg["conflicts"],
        "invalid_files": cfg["invalid_files"],
        "discovered_tool_count": len(probe["tools"]),
        "discovered_tools": probe["tools"],
        "missing_required_tools": missing_tools,
        "callable_verified": probe["callable_verified"],
        "error": probe["error"],
        "ide_session_note": ide_note,
    }


def verify_workspace_integration(workspace: Path, cm_app: Any | None = None) -> dict[str, Any]:
    """Verify Antigravity MCP config, AGENTS.md context-first section, and project registration."""
    ws = workspace.expanduser().resolve()
    mcp_info = detect_antigravity_mcp_config(ws)
    agents_file = ws / "AGENTS.md"
    has_agents_md = agents_file.is_file()
    has_context_first = False
    if has_agents_md:
        txt = agents_file.read_text(encoding="utf-8")
        has_context_first = (START_MARKER in txt and END_MARKER in txt) or (
            "context_retrieve" in txt and "context_prepare" in txt
        )

    project_registered = False
    project_id = None
    indexed_files = 0
    if cm_app is not None:
        proj = cm_app.project_repo.get_by_root_path(str(ws))
        if proj:
            project_registered = True
            project_id = proj["id"]
            st = cm_app.projects.status(project_id)
            indexed_files = int(st.get("indexed_files", 0))

    return {
        "workspace": str(ws),
        "mcp_configured": mcp_info["configured"],
        "mcp_scope": mcp_info["scope"],
        "mcp_config_path": mcp_info["config_path"],
        "agents_md_present": has_agents_md,
        "context_first_instructions_present": has_context_first,
        "project_registered": project_registered,
        "project_id": project_id,
        "indexed_files": indexed_files,
        "ready": bool(mcp_info["configured"] and has_context_first and project_registered),
    }
