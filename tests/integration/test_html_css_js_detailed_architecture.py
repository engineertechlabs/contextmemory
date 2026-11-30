from __future__ import annotations

from pathlib import Path

from context_memory.app import ContextMemoryApp
from context_memory.config.settings import Settings
from context_memory.dashboard.services.architecture_service import ArchitectureDashboardService


def test_html_css_embedded_js_detailed_architecture(tmp_path: Path) -> None:
    proj_dir = tmp_path / "web_app"
    (proj_dir / "styles").mkdir(parents=True)
    (proj_dir / "scripts").mkdir(parents=True)

    (proj_dir / "styles" / "app.css").write_text(
        ":root { --brand: #00d5f2; }\n.card { padding: 12px; }\n",
        encoding="utf-8",
    )
    (proj_dir / "scripts" / "helper.js").write_text(
        "export function formatLabel(name) { return name.trim(); }\n",
        encoding="utf-8",
    )
    (proj_dir / "backend.py").write_text(
        "class ApiService:\n    def fetch(self):\n        return self.parse()\n\n    def parse(self):\n        return {}\n",
        encoding="utf-8",
    )
    (proj_dir / "index.html").write_text(
        """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="styles/app.css" />
  <style>
    :root { --accent: #00d5f2; }
    #app { display: grid; }
    .primary-btn { background: var(--accent); }
    button:hover { opacity: 0.9; }
    @keyframes pulse { 0% { opacity: 1; } 100% { opacity: 0.5; } }
    @media (max-width: 768px) {
      .primary-btn { width: 100%; }
    }
  </style>
</head>
<body>
  <main id="app">
    <form id="entry-form" onsubmit="submitForm()">
      <button id="save-btn" class="primary-btn" style="color: cyan;" onclick="handleSave()">Save</button>
    </form>
  </main>
  <script src="scripts/helper.js"></script>
  <script src="missing.js"></script>
  <script>
    const appState = { ready: true };
    class PanelController {
      render() { return true; }
    }
    const formatTitle = (t) => t.toUpperCase();
    function validateInput() { return true; }
    function handleSave() {
      const el = document.getElementById("app");
      return validateInput() && el !== null;
    }
    function submitForm() {
      return handleSave();
    }
    document.getElementById("save-btn").addEventListener("click", handleSave);
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )

    cm = ContextMemoryApp.create(db_path=tmp_path / "cm.db")
    try:
        init_res = cm.projects.initialize(str(proj_dir))
        pid = init_res["project_id"]

        svc = ArchitectureDashboardService(cm)

        # 1. Overview remains intact
        ov = svc.get_graph(pid)
        assert len(ov.nodes) == 2

        # 2. Detailed graph extracts HTML, CSS, embedded JS, external refs, and Python symbols
        det = svc.get_detailed_graph(pid, limit=50)
        kinds = {n["node_kind"] for n in det["nodes"]}
        for expected_kind in [
            "html_document",
            "html_element",
            "css_selector",
            "css_rule",
            "js_function",
            "js_class",
            "js_method",
            "js_variable",
            "class",
            "method",
            "unresolved",
        ]:
            assert expected_kind in kinds, f"Missing {expected_kind} in {kinds}"

        edge_types = {e["relation_type"] for e in det["edges"]}
        for expected_edge in [
            "contains_document",
            "contains_element",
            "contains_style",
            "contains_script",
            "has_inline_style",
            "matches_element",
            "references_dom",
            "invokes_handler",
            "calls",
            "references_stylesheet",
            "references_script",
        ]:
            assert expected_edge in edge_types, f"Missing {expected_edge} in {edge_types}"

        # Verify source line numbers & symbol context snippet
        js_fn = next(n for n in det["nodes"] if n.get("symbol_name") == "handleSave")
        assert js_fn["line_start"] is not None and js_fn["line_start"] > 1
        ctx = svc.get_symbol_source_context(pid, js_fn["file_id"], js_fn["line_start"], js_fn["line_end"])
        assert "handleSave" in ctx["snippet"]
    finally:
        cm.db.close()
