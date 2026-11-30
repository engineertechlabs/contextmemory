"""Integration tests for the Milestone 7.1 Project Intelligence Dashboard API and server lifecycle."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

from context_memory.app import ContextMemoryApp
from context_memory.dashboard.app import create_dashboard_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_get(url: str) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, json.loads(raw) if "application/json" in ctype else raw
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _http_post(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_dashboard_startup_empty_state_and_shutdown(tmp_path: Path) -> None:
    db_path = tmp_path / "dash_empty.db"
    asgi_app = create_dashboard_app(db_path=db_path)
    port = _free_port()
    config = uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 5.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started

        base = f"http://127.0.0.1:{port}"
        st_html, html = _http_get(f"{base}/")
        assert st_html == 200
        assert "Context Memory" in html

        st_sys, sys_data = _http_get(f"{base}/api/dashboard/system/status")
        assert st_sys == 200
        assert sys_data["status"] == "ok"
        assert sys_data["registered_projects"] == 0

        st_proj, proj_data = _http_get(f"{base}/api/dashboard/projects")
        assert st_proj == 200
        assert proj_data["total"] == 0

        st_404, err_data = _http_get(f"{base}/api/dashboard/projects/unknown-id/overview")
        assert st_404 == 404
        assert err_data["error"] == "not_found"
    finally:
        server.should_exit = True
        t.join(timeout=5.0)


def test_dashboard_endpoints_isolation_sync_and_pagination(tmp_path: Path) -> None:
    p1 = tmp_path / "proj_alpha"
    p2 = tmp_path / "proj_beta"
    p1.mkdir()
    p2.mkdir()
    (p1 / "app.py").write_text('"""Alpha app."""\ndef alpha():\n    return 1\n', encoding="utf-8")
    (p1 / "README.md").write_text("# Alpha\n\nAlpha must stay isolated.\n", encoding="utf-8")
    (p2 / "index.ts").write_text("export const beta = 2;\n", encoding="utf-8")

    db_path = tmp_path / "dash_full.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    pid1 = cm.projects.initialize(str(p1))["project_id"]
    pid2 = cm.projects.initialize(str(p2))["project_id"]
    cm.memories.save_memory(pid1, "Decisions", "Alpha decision", "Use SQLite for Alpha.")
    for i in range(6):
        cm.intel_repo.record_timeline_event(pid1, "test_event", f"Alpha event {i}")

    asgi_app = create_dashboard_app(cm_app=cm)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 5.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        base = f"http://127.0.0.1:{port}"

        _, plist = _http_get(f"{base}/api/dashboard/projects")
        assert plist["total"] == 2

        t0 = time.perf_counter()
        st1, ov1 = _http_get(f"{base}/api/dashboard/projects/{pid1}/overview")
        ov_ms = (time.perf_counter() - t0) * 1000.0
        assert st1 == 200
        assert ov1["name"] == "proj_alpha"
        assert ov1["statistics"]["indexed_files"] == 2
        assert ov1["statistics"]["explicit_memories"] == 1
        assert ov_ms < 150.0, f"Overview took {ov_ms:.1f}ms"

        # Project switching -> Beta has only TypeScript and 0 explicit memories
        _, ov2 = _http_get(f"{base}/api/dashboard/projects/{pid2}/overview")
        assert ov2["name"] == "proj_beta"
        assert ov2["statistics"]["indexed_files"] == 1
        assert ov2["statistics"]["explicit_memories"] == 0

        # Activity pagination
        _, act_p1 = _http_get(f"{base}/api/dashboard/projects/{pid1}/activity?limit=3&offset=0")
        assert len(act_p1["events"]) == 3
        assert act_p1["has_more"] is True

        # Modify file in Alpha and trigger manual sync via API
        (p1 / "app.py").write_text('"""Alpha app v2."""\ndef alpha_v2():\n    return 2\n', encoding="utf-8")
        st_sync, sync_res = _http_post(f"{base}/api/dashboard/projects/{pid1}/sync", {"verification_mode": "incremental"})
        assert st_sync == 200
        assert "app.py" in sync_res["changed_files"]

        # Delete Beta directory -> marked unavailable without crashing
        (p2 / "index.ts").unlink()
        p2.rmdir()
        _, ov2_after = _http_get(f"{base}/api/dashboard/projects/{pid2}/overview")
        assert ov2_after["available"] is False
        assert ov2_after["sync_status"] == "unavailable"
    finally:
        server.should_exit = True
        t.join(timeout=5.0)
        cm.shutdown()
