"""Integration tests for Milestone 7.2 Architecture & Dependency Explorer API."""

from __future__ import annotations

import json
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


def _http_get(url: str) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(url, timeout=5.0) as resp:
            raw = resp.read().decode("utf-8")
            ct = resp.headers.get("Content-Type", "")
            if "application/json" in ct:
                return resp.status, json.loads(raw)
            return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


@pytest.fixture
def arch_server(tmp_path: Path):
    db_path = tmp_path / "arch_dashboard.db"
    cm = ContextMemoryApp.create(db_path=db_path)

    # Project A: mixed Python + TS with circular dependency + unresolved import
    proj_a_dir = tmp_path / "proj_a"
    (proj_a_dir / "pkg").mkdir(parents=True)
    (proj_a_dir / "web").mkdir(parents=True)

    (proj_a_dir / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (proj_a_dir / "pkg" / "a.py").write_text(
        "from pkg.b import func_b\nimport nonexistent_external_mod\n\ndef func_a():\n    return func_b()\n",
        encoding="utf-8",
    )
    (proj_a_dir / "pkg" / "b.py").write_text(
        "from pkg.a import func_a\n\nclass HelperB:\n    pass\n\ndef func_b():\n    return 1\n",
        encoding="utf-8",
    )
    (proj_a_dir / "pkg" / "c.py").write_text(
        "from pkg.a import func_a\n\ndef entry():\n    return func_a()\n",
        encoding="utf-8",
    )
    (proj_a_dir / "web" / "utils.ts").write_text(
        "export function greet(name: string): string { return name; }\n",
        encoding="utf-8",
    )
    (proj_a_dir / "web" / "index.ts").write_text(
        "import { greet } from './utils';\nexport const msg = greet('hi');\n",
        encoding="utf-8",
    )
    (proj_a_dir / "README.md").write_text("# Project A\n", encoding="utf-8")

    pid_a = cm.projects.initialize(str(proj_a_dir))["project_id"]

    # Project B: empty project
    proj_b_dir = tmp_path / "proj_b"
    proj_b_dir.mkdir()
    pid_b = cm.projects.initialize(str(proj_b_dir))["project_id"]

    # Project C: larger graph (160 files) to verify bounded limit
    proj_c_dir = tmp_path / "proj_c"
    proj_c_dir.mkdir()
    (proj_c_dir / "base.py").write_text("VALUE = 1\n", encoding="utf-8")
    for i in range(159):
        (proj_c_dir / f"mod_{i:03d}.py").write_text("import base\n", encoding="utf-8")
    pid_c = cm.projects.initialize(str(proj_c_dir))["project_id"]

    app = create_dashboard_app(cm_app=cm)
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            code, _ = _http_get(f"{base_url}/api/dashboard/system/status")
            if code == 200:
                break
        except Exception:
            time.sleep(0.05)

    yield {
        "base_url": base_url,
        "proj_a_id": pid_a,
        "proj_b_id": pid_b,
        "proj_c_id": pid_c,
    }

    server.should_exit = True
    thread.join(timeout=3.0)
    cm.db.close()


def test_architecture_graph_circular_and_unresolved(arch_server):
    base = arch_server["base_url"]
    pid = arch_server["proj_a_id"]

    code, data = _http_get(f"{base}/api/dashboard/projects/{pid}/architecture")
    assert code == 200
    assert data["project_id"] == pid
    stats = data["statistics"]
    assert stats["total_files"] >= 7  # includes README.md
    assert stats["eligible_modules"] == 6  # __init__.py, a.py, b.py, c.py, utils.ts, index.ts
    assert stats["unsupported_files"] >= 1  # README.md
    assert stats["analyzed_modules"] >= 5
    assert stats["modules_with_dependencies"] >= 5
    assert stats["circular_groups"] >= 1
    assert stats["resolved_edges"] >= 3
    assert stats["unresolved_edges"] >= 1
    assert stats["total_edges"] == stats["resolved_edges"] + stats["unresolved_edges"]

    # Default subgraph excludes unsupported markdown/config files
    real_nodes = [n for n in data["nodes"] if not n["is_unresolved"]]
    assert all(n["language"] in ("python", "typescript", "javascript") for n in real_nodes)

    cov = data["coverage"]
    assert cov["eligible_modules"] == 6
    assert cov["analyzed_files"] == stats["analyzed_modules"]
    assert cov["unsupported_files"] == stats["unsupported_files"]
    expected_cov = round((stats["analyzed_modules"] / stats["eligible_modules"]) * 100.0, 1)
    assert cov["coverage_percentage"] == expected_cov

    # include_unresolved=false should exclude unresolved nodes/edges
    code2, data_resolved = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture?include_unresolved=false"
    )
    assert code2 == 200
    assert all(not n["is_unresolved"] for n in data_resolved["nodes"])
    assert all(e["is_resolved"] for e in data_resolved["edges"])


def test_architecture_node_detail_dependencies_and_focus(arch_server):
    base = arch_server["base_url"]
    pid = arch_server["proj_a_id"]

    code, search_res = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture/search?q=a.py"
    )
    assert code == 200
    matches = [r for r in search_res["results"] if r["file_path"].endswith("pkg/a.py")]
    assert len(matches) == 1
    a_id = matches[0]["id"]

    code_det, detail = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture/nodes/{a_id}"
    )
    assert code_det == 200
    assert detail["id"] == a_id
    assert detail["relative_path"].endswith("pkg/a.py")
    assert detail["language"] == "python"
    assert any(s["symbol_name"] == "func_a" for s in detail["symbols"])
    assert len(detail["outgoing"]) >= 1
    assert len(detail["incoming"]) >= 1

    code_deps, deps = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture/nodes/{a_id}/dependencies"
    )
    assert code_deps == 200
    assert deps["file_id"] == a_id
    assert len(deps["outgoing"]) == len(detail["outgoing"])
    assert len(deps["incoming"]) == len(detail["incoming"])

    code_focus, focus_graph = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture?focus_file_id={a_id}"
    )
    assert code_focus == 200
    focus_ids = {n["id"] for n in focus_graph["nodes"]}
    assert a_id in focus_ids


def test_architecture_language_filter_and_statistics(arch_server):
    base = arch_server["base_url"]
    pid = arch_server["proj_a_id"]

    code, ts_graph = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture?language=typescript"
    )
    assert code == 200
    real_nodes = [n for n in ts_graph["nodes"] if not n["is_unresolved"]]
    assert len(real_nodes) == 2
    assert all(n["language"] == "typescript" for n in real_nodes)

    code_stats, stats_res = _http_get(
        f"{base}/api/dashboard/projects/{pid}/architecture/statistics"
    )
    assert code_stats == 200
    assert stats_res["statistics"]["total_files"] >= 6


def test_architecture_empty_project_isolation_and_404(arch_server):
    base = arch_server["base_url"]
    pid_a = arch_server["proj_a_id"]
    pid_b = arch_server["proj_b_id"]

    code, empty_graph = _http_get(f"{base}/api/dashboard/projects/{pid_b}/architecture")
    assert code == 200
    assert empty_graph["nodes"] == []
    assert empty_graph["edges"] == []
    assert empty_graph["statistics"]["total_files"] == 0
    assert empty_graph["statistics"]["circular_groups"] == 0
    assert empty_graph["coverage"]["coverage_percentage"] == 0.0

    # Unknown project -> 404
    code_404, _ = _http_get(f"{base}/api/dashboard/projects/nonexistent-id/architecture")
    assert code_404 == 404

    # Cross-project node isolation -> 404
    _, search_a = _http_get(f"{base}/api/dashboard/projects/{pid_a}/architecture/search?q=a.py")
    a_id = search_a["results"][0]["id"]
    code_iso, _ = _http_get(
        f"{base}/api/dashboard/projects/{pid_b}/architecture/nodes/{a_id}"
    )
    assert code_iso == 404


def test_architecture_large_project_bounded_limit(arch_server):
    base = arch_server["base_url"]
    pid_c = arch_server["proj_c_id"]

    code, graph = _http_get(
        f"{base}/api/dashboard/projects/{pid_c}/architecture?limit=50"
    )
    assert code == 200
    assert graph["statistics"]["total_files"] == 160
    assert graph["statistics"]["eligible_modules"] == 160
    assert graph["is_partial"] is True
    assert graph["total_matching_nodes"] == 160
    real_nodes = [n for n in graph["nodes"] if not n["is_unresolved"]]
    assert len(real_nodes) <= 50


def test_architecture_frontend_assets_served(arch_server):
    base = arch_server["base_url"]
    code_html, html = _http_get(f"{base}/")
    assert code_html == 200
    assert "architecture-view" in html
    assert "/static/architecture.js" in html

    code_js, js = _http_get(f"{base}/static/architecture.js")
    assert code_js == 200
    assert "window.ArchitectureExplorer" in js

    code_app, app_js = _http_get(f"{base}/static/app.js")
    assert code_app == 200
    assert "window.DashboardApi" in app_js
    assert "switchView" in app_js

    # Cache-busting & no-store headers check
    assert "?v=7.2.3" in html
    assert "arch-full-canvas" in html
    assert "arch-control-panel" not in html
    assert "safeNum" in js
    assert "formatTooltip" in js
    assert "scheduleDraw" in js
    assert "assignCommunities" in js
    assert "placeLabels" in js
    assert "_internals" in js

    with urllib.request.urlopen(f"{base}/static/architecture.js", timeout=5.0) as resp:
        cc = resp.headers.get("Cache-Control", "")
        assert "no-store" in cc


def test_architecture_api_contract_keys_present(arch_server):
    base = arch_server["base_url"]
    pid = arch_server["proj_a_id"]
    code, data = _http_get(f"{base}/api/dashboard/projects/{pid}/architecture")
    assert code == 200
    expected_stat_keys = {
        "total_files",
        "eligible_modules",
        "analyzed_modules",
        "modules_with_dependencies",
        "resolved_edges",
        "unresolved_edges",
        "total_edges",
        "unsupported_files",
        "circular_groups",
    }
    assert expected_stat_keys.issubset(set(data["statistics"].keys()))
    assert {"analyzed_files", "eligible_modules", "unsupported_files", "coverage_percentage", "formula"}.issubset(
        set(data["coverage"].keys())
    )
    assert "is_partial" in data
    assert "total_matching_nodes" in data


def test_architecture_zero_edge_and_unanalyzed_coverage(tmp_path: Path):
    db_path = tmp_path / "unanalyzed.db"
    cm = ContextMemoryApp.create(db_path=db_path)
    proj_dir = tmp_path / "proj_zero"
    proj_dir.mkdir()
    (proj_dir / "notes.md").write_text("# Notes\n", encoding="utf-8")
    (proj_dir / "solo.py").write_text("x = 1\n", encoding="utf-8")
    pid = cm.projects.initialize(str(proj_dir))["project_id"]

    # Simulate legacy project where file_symbols and dependencies were not extracted
    with cm.db.transaction() as conn:
        conn.execute("DELETE FROM file_symbols WHERE project_id = ?", (pid,))
        conn.execute("DELETE FROM dependencies WHERE project_id = ?", (pid,))

    app = create_dashboard_app(cm_app=cm)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            c, _ = _http_get(f"{base}/api/dashboard/system/status")
            if c == 200:
                break
        except Exception:
            time.sleep(0.05)

    code, data = _http_get(f"{base}/api/dashboard/projects/{pid}/architecture")
    assert code == 200
    assert data["statistics"]["total_files"] == 2
    assert data["statistics"]["eligible_modules"] == 1
    assert data["statistics"]["analyzed_modules"] == 0
    assert data["statistics"]["unsupported_files"] == 1
    assert data["statistics"]["total_edges"] == 0
    assert data["coverage"]["coverage_percentage"] == 0.0
    assert len(data["nodes"]) == 1
    assert data["nodes"][0]["label"] == "solo.py"

    srv.should_exit = True
    t.join(timeout=3.0)
    cm.db.close()


def test_architecture_js_layout_clustering_collision_and_scale():
    """Verify deterministic layout, community separation, label collision avoidance, and 100/500/1000-node perf."""
    import subprocess

    js_path = Path(__file__).resolve().parents[2] / "src" / "context_memory" / "dashboard" / "static" / "architecture.js"
    script = f"""
    const fs = require('fs');
    global.window = {{}};
    global.document = {{ getElementById: () => null }};
    global.performance = require('perf_hooks').performance;
    eval(fs.readFileSync({json.dumps(str(js_path))}, 'utf8'));
    const exp = global.window.ArchitectureExplorer._internals;

    // 1. Two dense communities + 1 isolated + 1 external
    const nodes = [];
    const edges = [];
    for (let i = 0; i < 8; i++) {{
      nodes.push({{ id: 'c1_' + i, file_path: 'a/m' + i + '.py', label: 'm' + i + '.py', language: 'python', is_unresolved: false, dependency_count: 3 }});
      nodes.push({{ id: 'c2_' + i, file_path: 'b/n' + i + '.py', label: 'n' + i + '.py', language: 'python', is_unresolved: false, dependency_count: 3 }});
    }}
    for (let i = 0; i < 8; i++) {{
      for (let j = i + 1; j < 8; j++) {{
        edges.push({{ source: 'c1_' + i, target: 'c1_' + j, is_resolved: true }});
        edges.push({{ source: 'c2_' + i, target: 'c2_' + j, is_resolved: true }});
      }}
    }}
    nodes.push({{ id: 'iso_1', file_path: 'solo.py', label: 'solo.py', language: 'python', is_unresolved: false, dependency_count: 0 }});
    nodes.push({{ id: 'ext_1', file_path: 'requests', label: 'requests', language: 'unresolved', is_unresolved: true, dependency_count: 1 }});
    edges.push({{ source: 'c1_0', target: 'ext_1', is_resolved: false }});

    exp.buildAdjacency(nodes, edges);
    const comm = exp.assignCommunities(nodes, edges);
    if (comm.get('c1_0') === comm.get('c2_0')) throw new Error('Communities should separate');

    const pos1 = exp.layoutNodes(nodes, edges, 1200, 800);
    const pos2 = exp.layoutNodes(nodes, edges, 1200, 800);
    for (const n of nodes) {{
      const p1 = pos1.get(n.id), p2 = pos2.get(n.id);
      if (Math.abs(p1.x - p2.x) > 1e-6 || Math.abs(p1.y - p2.y) > 1e-6) {{
        throw new Error('Non-deterministic layout for ' + n.id);
      }}
    }}

    // Node collision check (no two nodes closer than 8px)
    const ids = nodes.map(n => n.id);
    for (let i = 0; i < ids.length; i++) {{
      for (let j = i + 1; j < ids.length; j++) {{
        const a = pos1.get(ids[i]), b = pos1.get(ids[j]);
        if (Math.hypot(a.x - b.x, a.y - b.y) < 8) throw new Error('Node overlap detected');
      }}
    }}

    // External node radius smaller than hub
    if (exp.nodeRadius(nodes.find(n => n.id === 'ext_1'), false) >= exp.nodeRadius(nodes.find(n => n.id === 'c1_0'), false)) {{
      throw new Error('External node should be smaller than local hub');
    }}

    // Label collision check + continuous zoom adaptation
    const cands = nodes.map((n, idx) => ({{ node: n, p: pos1.get(n.id), r: pos1.get(n.id).r, prio: 100 + idx, isSelected: false, isHovered: false, isSearchHit: false }}));
    const placedLow = exp.placeLabels(cands, nodes, pos1, 0.4, (t, fs) => t.length * fs * 0.55);
    const placedHigh = exp.placeLabels(cands, nodes, pos1, 1.6, (t, fs) => t.length * fs * 0.55);
    for (let i = 0; i < placedHigh.length; i++) {{
      for (let j = i + 1; j < placedHigh.length; j++) {{
        const a = placedHigh[i].box, b = placedHigh[j].box;
        if (a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1) {{
          throw new Error('Overlapping placed labels: ' + placedHigh[i].node.label + ' vs ' + placedHigh[j].node.label);
        }}
      }}
    }}
    if (placedHigh.length < placedLow.length) {{
      throw new Error('Higher zoom should reveal at least as many labels as low zoom');
    }}

    // Usable viewport proportions across resolutions
    for (const [vw, vh] of [[1920, 1080], [1366, 768], [1024, 768], [768, 1024]]) {{
      const vb = exp.getUsableViewport(vw, vh);
      if (vb.width <= 0 || vb.height <= 0 || vb.top < 50) throw new Error('Invalid usable viewport');
    }}

    // Performance benchmark at 100, 500, 1000 nodes
    const perfResults = {{}};
    for (const sz of [100, 500, 1000]) {{
      const pNodes = [];
      const pEdges = [];
      for (let i = 0; i < sz; i++) {{
        pNodes.push({{ id: 'n' + i, file_path: 'pkg/f' + i + '.py', label: 'f' + i + '.py', language: 'python', is_unresolved: false, dependency_count: 2 }});
        if (i > 0) pEdges.push({{ source: 'n' + i, target: 'n' + (i % Math.max(1, Math.floor(i / 4))), is_resolved: true }});
      }}
      exp.buildAdjacency(pNodes, pEdges);
      exp.assignCommunities(pNodes, pEdges);
      const tL = performance.now();
      const pPos = exp.layoutNodes(pNodes, pEdges, 1400, 900);
      const layoutMs = Math.round((performance.now() - tL) * 10) / 10;
      const pCands = pNodes.map((n, idx) => ({{ node: n, p: pPos.get(n.id), r: 6, prio: 100 + (idx % 20), isSelected: false, isHovered: false, isSearchHit: false }}));
      const tLbl = performance.now();
      exp.placeLabels(pCands, pNodes, pPos, 1.0, (t, fs) => t.length * fs * 0.55);
      const labelMs = Math.round((performance.now() - tLbl) * 10) / 10;
      perfResults[sz] = {{ layoutMs, labelMs, iters: exp.archState.metrics.stabilizeIters }};
    }}
    console.log(JSON.stringify(perfResults));
    """
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    perf = json.loads(proc.stdout.strip().splitlines()[-1])
    print(f"\n[M7.2.4 JS PERF] {perf}")
    assert perf["100"]["layoutMs"] < 500
    assert perf["500"]["layoutMs"] < 2000
    assert perf["1000"]["layoutMs"] < 4000
