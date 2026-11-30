"""Integration tests for Milestone 7.9 System Settings & Runtime Operations Console."""

from __future__ import annotations

import concurrent.futures
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.app import create_dashboard_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_req(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict | str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("content-type", "")
            return resp.status, json.loads(raw) if "application/json" in ctype else raw
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except Exception:
            return err.code, raw


@pytest.fixture
def sys_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONTEXT_MEMORY_API_KEY", "sk-should-be-masked")
    db_path = tmp_path / "sys_dash.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    (proj_a / "app.py").write_text('"""App."""\ndef main():\n    return 1\n', encoding="utf-8")
    pid_a = cm.projects.initialize(str(proj_a))["project_id"]
    cm.memory_repo.create(pid_a, "Architecture", "Keep local", "SQLite local-first.", source_type="agent")
    cm.context.retrieve(pid_a, "local-first")

    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    (proj_b / "mod.py").write_text('"""Mod."""\ndef f():\n    return 2\n', encoding="utf-8")

    dash = create_dashboard_app(cm_app=cm)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(dash, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            code, _ = _http_req(f"{base}/api/dashboard/system/status")
            if code == 200:
                break
        except Exception:
            time.sleep(0.05)

    yield {"base": base, "pid_a": pid_a, "proj_b": proj_b, "cm": cm}
    server.should_exit = True
    thread.join(timeout=3)
    cm.shutdown()


def test_runtime_settings_integrations_and_projects(sys_server):
    base = sys_server["base"]

    # Overview & runtime
    code, ov = _http_req(f"{base}/api/dashboard/system/overview")
    assert code == 200 and ov["app_name"] == "Context Memory MCP"

    code, rt = _http_req(f"{base}/api/dashboard/system/runtime")
    assert code == 200
    by_id = {s["id"]: s for s in rt["services"]}
    assert by_id["sqlite_db"]["state"] == "running"
    assert by_id["mcp_server"]["state"] == "unverified"  # Never falsely marked connected

    # Settings, env masking, validation, persistence, history, reset
    code, cfg = _http_req(f"{base}/api/dashboard/system/settings")
    assert code == 200
    assert cfg["env_overrides"]["CONTEXT_MEMORY_API_KEY"] == "[MASKED]"

    code, bad = _http_req(f"{base}/api/dashboard/system/settings/validate", method="POST", body={"default_context_budget": 10})
    assert code == 200 and bad["valid"] is False

    code, upd = _http_req(f"{base}/api/dashboard/system/settings", method="PATCH", body={"default_context_budget": 4500})
    assert code == 200 and upd["effective"]["default_context_budget"] == 4500

    code, hist = _http_req(f"{base}/api/dashboard/system/settings/history")
    assert code == 200 and len(hist["items"]) >= 1

    code, rst = _http_req(f"{base}/api/dashboard/system/settings/reset", method="POST")
    assert code == 200 and rst["effective"]["default_context_budget"] == 3000

    # Indexing & Integrations
    code, idx = _http_req(f"{base}/api/dashboard/system/indexing")
    assert code == 200 and "dirty_queue_size" in idx

    code, ints = _http_req(f"{base}/api/dashboard/system/integrations")
    assert code == 200 and len(ints["items"]) >= 1
    aid = ints["items"][0]["id"]
    code, pv = _http_req(f"{base}/api/dashboard/system/integrations/{aid}/preview", method="POST")
    assert code == 200 and "mcpServers" in pv["preview"]

    # Project registration, reindex, deactivate, and confirmation-gated unregister
    code, reg = _http_req(f"{base}/api/dashboard/system/projects", method="POST", body={"root_path": str(sys_server["proj_b"])})
    assert code == 200
    pid_b = reg["project_id"]

    code, _ = _http_req(f"{base}/api/dashboard/system/projects/{pid_b}/reindex", method="POST")
    assert code == 200
    code, deact = _http_req(f"{base}/api/dashboard/system/projects/{pid_b}/deactivate", method="POST")
    assert code == 200 and deact["active"] is False

    code, _ = _http_req(f"{base}/api/dashboard/system/projects/{pid_b}", method="DELETE")
    assert code == 400  # Confirmation required
    code, unreg = _http_req(f"{base}/api/dashboard/system/projects/{pid_b}?confirm=true", method="DELETE")
    assert code == 200 and unreg["unregistered"] is True


def test_storage_privacy_backups_maintenance_and_assets(sys_server):
    base = sys_server["base"]

    # Storage & integrity & WAL
    code, st = _http_req(f"{base}/api/dashboard/system/storage")
    assert code == 200 and st["table_counts"]["projects"] >= 1
    code, ic = _http_req(f"{base}/api/dashboard/system/storage/integrity-check", method="POST")
    assert code == 200 and ic["sqlite_integrity"] == "ok" and ic["fts5_integrity"] is True
    code, wal = _http_req(f"{base}/api/dashboard/system/storage/wal-checkpoint", method="POST")
    assert code == 200

    # Privacy & confirmation-gated cleanup
    code, priv = _http_req(f"{base}/api/dashboard/system/privacy/inventory")
    assert code == 200 and len(priv["inventory"]) >= 4
    code, _ = _http_req(f"{base}/api/dashboard/system/privacy/cleanup", method="POST", body={"confirm": False})
    assert code == 400
    code, cl = _http_req(
        f"{base}/api/dashboard/system/privacy/cleanup",
        method="POST",
        body={"confirm": True, "target": "retrieval_events", "older_than_days": 0},
    )
    assert code == 200 and cl["deleted"] >= 1

    # Backups: create, verify, restore (requires confirm=true), delete
    code, bk = _http_req(f"{base}/api/dashboard/system/backups", method="POST", body={"label": "m79"})
    assert code == 200
    bid = bk["id"]
    code, ver = _http_req(f"{base}/api/dashboard/system/backups/{bid}/verify", method="POST")
    assert code == 200 and ver["valid"] is True

    code, _ = _http_req(f"{base}/api/dashboard/system/backups/{bid}/restore", method="POST", body={"confirm": False})
    assert code == 400
    code, rest = _http_req(f"{base}/api/dashboard/system/backups/{bid}/restore", method="POST", body={"confirm": True})
    assert code == 200 and rest["integrity"]["sqlite_integrity"] == "ok"

    # Maintenance & audit
    for op in ("clear_expired_cache", "rebuild_fts5", "verify_integrity", "verify_provenance"):
        code, res = _http_req(f"{base}/api/dashboard/system/maintenance/{op}/run", method="POST")
        assert code == 200 and res["status"] == "ok"
    code, maint = _http_req(f"{base}/api/dashboard/system/maintenance")
    assert code == 200 and len(maint["items"]) >= 4

    # Concurrency
    urls = [
        f"{base}/api/dashboard/system/overview",
        f"{base}/api/dashboard/system/runtime",
        f"{base}/api/dashboard/system/settings",
        f"{base}/api/dashboard/system/storage",
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_http_req, urls * 3))
    assert all(c == 200 for c, _ in results)

    # Frontend assets
    code, html = _http_req(f"{base}/")
    assert code == 200 and "nav-system" in html and "system-view" in html and "/static/settings.js?v=7.9.0" in html
    code, js = _http_req(f"{base}/static/settings.js?v=7.9.0")
    assert code == 200 and "SystemSettingsConsole" in js
