/* Milestone 7.9 — System Settings & Runtime Operations Console */
(function () {
  "use strict";

  const sysState = {
    section: "general",
    dirty: false,
  };

  function el(id) {
    return document.getElementById(id);
  }

  function clear(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function setBanner(msg, isErr = false) {
    const node = el("sys-state");
    if (!node) return;
    if (!msg) {
      node.classList.add("hidden");
      node.textContent = "";
      node.style.borderColor = "";
      return;
    }
    node.textContent = msg;
    node.style.borderColor = isErr ? "var(--danger)" : "";
    node.classList.remove("hidden");
  }

  function pill(text, cls = "mono-pill") {
    const s = document.createElement("span");
    s.className = cls;
    s.textContent = text;
    return s;
  }

  function addMetaRow(parent, label, val) {
    const row = document.createElement("div");
    row.className = "bar-meta";
    const k = document.createElement("span");
    k.className = "kv-label";
    k.textContent = label;
    const v = document.createElement("span");
    v.className = "kv-val mono-text";
    v.textContent = val != null && val !== "" ? String(val) : "—";
    row.appendChild(k);
    row.appendChild(v);
    parent.appendChild(row);
  }

  function addSection(parent, title) {
    const sec = document.createElement("div");
    sec.className = "arch-detail-section";
    const lbl = document.createElement("div");
    lbl.className = "sidebar-label";
    lbl.textContent = title;
    sec.appendChild(lbl);
    parent.appendChild(sec);
    return sec;
  }

  function fmtBytes(b) {
    if (b == null) return "—";
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  }

  async function renderHeaderStats() {
    const wrap = el("sys-stats");
    if (!wrap) return;
    clear(wrap);
    try {
      const [ov, rt] = await Promise.all([
        window.DashboardApi.apiJson("/api/dashboard/system/overview"),
        window.DashboardApi.apiJson("/api/dashboard/system/runtime"),
      ]);
      wrap.appendChild(pill(`${ov.app_name} v${ov.package_version}`));
      wrap.appendChild(pill(`Python ${ov.python_version}`));
      wrap.appendChild(pill(`DB ${fmtBytes(ov.db_size_bytes)}`));
      wrap.appendChild(pill(`Runtime: ${rt.status}`));
    } catch {
      wrap.appendChild(pill("System status unavailable"));
    }
  }

  async function renderSection() {
    const body = el("sys-body");
    if (!body) return;
    clear(body);
    setBanner(`Loading ${sysState.section}...`);

    try {
      if (sysState.section === "general") {
        const [ov, hist] = await Promise.all([
          window.DashboardApi.apiJson("/api/dashboard/system/overview"),
          window.DashboardApi.apiJson("/api/dashboard/system/settings/history"),
        ]);
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const s1 = addSection(panel, "Environment (Read-Only)");
        addMetaRow(s1, "Application", `${ov.app_name} (${ov.package_version})`);
        addMetaRow(s1, "Python / OS", `${ov.python_version} • ${ov.os}`);
        addMetaRow(s1, "Install Directory", ov.install_dir);
        addMetaRow(s1, "Config Directory", ov.config_dir);
        addMetaRow(s1, "Database Location", `${ov.db_location} (${fmtBytes(ov.db_size_bytes)})`);
        addMetaRow(s1, "Startup Status / Time", `${ov.startup_status} (${ov.started_at})`);
        addMetaRow(s1, "Last Config Modification", ov.last_config_modified || "Never modified via dashboard");

        const s2 = addSection(panel, `Configuration Change History (${(hist.items || []).length})`);
        for (const h of (hist.items || []).slice(0, 8)) {
          const row = document.createElement("div");
          row.className = "ag-subitem";
          row.textContent = `${h.created_at} [${h.section}] ${Object.keys(h.changes || {}).join(", ")}`;
          s2.appendChild(row);
        }
        body.appendChild(panel);
      } else if (sysState.section === "runtime") {
        const rt = await window.DashboardApi.apiJson("/api/dashboard/system/runtime");
        setBanner(null);
        for (const svc of rt.services || []) {
          const card = document.createElement("div");
          card.className = "know-card";
          const top = document.createElement("div");
          top.className = "know-card-top";
          const title = document.createElement("div");
          title.className = "know-card-title";
          title.textContent = svc.name;
          const badges = document.createElement("div");
          badges.className = "know-card-badges";
          badges.appendChild(pill(svc.state, `lang-tag ag-st-${svc.state === "running" ? "completed" : svc.state === "stopped" || svc.state === "unverified" ? "idle" : "failed"}`));
          top.appendChild(title);
          top.appendChild(badges);
          card.appendChild(top);
          const meta = document.createElement("div");
          meta.className = "know-card-preview";
          meta.textContent = JSON.stringify(svc.metrics || {});
          card.appendChild(meta);
          body.appendChild(card);
        }
      } else if (sysState.section === "projects") {
        const data = await window.DashboardApi.apiJson("/api/dashboard/system/projects");
        setBanner(null);
        const regPanel = document.createElement("div");
        regPanel.className = "panel";
        const row = document.createElement("div");
        row.className = "know-filter-inputs";
        const inp = document.createElement("input");
        inp.className = "arch-input know-search";
        inp.placeholder = "/path/to/project";
        const btn = document.createElement("button");
        btn.className = "btn btn-primary btn-sm";
        btn.type = "button";
        btn.textContent = "Register Project";
        btn.addEventListener("click", async () => {
          if (!inp.value.trim()) return;
          try {
            await window.DashboardApi.apiJson("/api/dashboard/system/projects", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ root_path: inp.value.trim() }),
            });
            await renderSection();
          } catch (err) {
            setBanner(`Register failed: ${err.message}`, true);
          }
        });
        row.appendChild(inp);
        row.appendChild(btn);
        regPanel.appendChild(row);
        body.appendChild(regPanel);

        for (const p of data.projects || []) {
          const card = document.createElement("div");
          card.className = "know-card";
          const top = document.createElement("div");
          top.className = "know-card-top";
          const title = document.createElement("div");
          title.className = "know-card-title";
          title.textContent = `${p.name} (${p.root_path})`;
          const badges = document.createElement("div");
          badges.className = "know-card-badges";
          badges.appendChild(pill(p.active ? "active" : "inactive", "lang-tag"));
          badges.appendChild(pill(`${p.indexed_files} files`, "lang-tag"));
          badges.appendChild(pill(`${p.extracted_knowledge} extracted / ${p.explicit_memories} explicit`, "lang-tag"));
          top.appendChild(title);
          top.appendChild(badges);
          card.appendChild(top);

          const acts = document.createElement("div");
          acts.className = "ag-nav-row";
          const reidx = document.createElement("button");
          reidx.className = "btn btn-secondary btn-sm";
          reidx.type = "button";
          reidx.textContent = "Rebuild Index";
          reidx.addEventListener("click", async () => {
            await window.DashboardApi.apiJson(`/api/dashboard/system/projects/${p.id}/reindex`, { method: "POST" });
            await renderSection();
          });
          const del = document.createElement("button");
          del.className = "btn btn-danger btn-sm";
          del.type = "button";
          del.textContent = "Unregister";
          del.addEventListener("click", async () => {
            if (!window.confirm(`Unregister "${p.name}"? This deletes all indexed files, memories, and telemetry for this project from SQLite.`)) return;
            await window.DashboardApi.apiJson(`/api/dashboard/system/projects/${p.id}?confirm=true`, { method: "DELETE" });
            await renderSection();
          });
          acts.appendChild(reidx);
          acts.appendChild(del);
          card.appendChild(acts);
          body.appendChild(card);
        }
      } else if (sysState.section === "indexing" || sysState.section === "retrieval") {
        const cfg = await window.DashboardApi.apiJson("/api/dashboard/system/settings");
        setBanner(null);
        const eff = cfg.effective || {};
        const panel = document.createElement("div");
        panel.className = "panel";
        const form = document.createElement("form");
        form.className = "know-form";

        const fields = sysState.section === "indexing"
          ? [
              ["max_file_size_bytes", "Max File Size (bytes)", eff.max_file_size_bytes, "number"],
              ["debounce_seconds", "Watcher Debounce (seconds)", eff.debounce_seconds, "number"],
              ["reconciliation_interval_seconds", "Reconciliation Interval (seconds)", eff.reconciliation_interval_seconds, "number"],
              ["worker_count", "Background Worker Count", eff.worker_count, "number"],
            ]
          : [
              ["default_context_budget", "Default Context Token Budget", eff.default_context_budget, "number"],
              ["max_results_per_category", "Max Results Per Category", eff.max_results_per_category, "number"],
              ["freshness_policy", "Freshness Policy (strict | balanced | cached)", eff.freshness_policy, "text"],
            ];

        const inputs = {};
        for (const [key, label, val, type] of fields) {
          const lbl = document.createElement("label");
          lbl.className = "know-field";
          const span = document.createElement("span");
          span.className = "kv-label";
          span.textContent = label;
          const inp = document.createElement("input");
          inp.className = "arch-input";
          inp.type = type;
          if (type === "number") inp.step = "any";
          inp.value = String(val ?? "");
          inputs[key] = inp;
          lbl.appendChild(span);
          lbl.appendChild(inp);
          form.appendChild(lbl);
        }

        const actions = document.createElement("div");
        actions.className = "know-form-actions";
        const saveBtn = document.createElement("button");
        saveBtn.className = "btn btn-primary btn-sm";
        saveBtn.type = "submit";
        saveBtn.textContent = "Save Settings";
        const resetBtn = document.createElement("button");
        resetBtn.className = "btn btn-secondary btn-sm";
        resetBtn.type = "button";
        resetBtn.textContent = "Restore Defaults";
        resetBtn.addEventListener("click", async () => {
          if (!window.confirm("Restore all settings to defaults.toml?")) return;
          await window.DashboardApi.apiJson("/api/dashboard/system/settings/reset", { method: "POST" });
          await renderSection();
        });
        actions.appendChild(saveBtn);
        actions.appendChild(resetBtn);
        form.appendChild(actions);

        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          const payload = {};
          for (const [key, inp] of Object.entries(inputs)) {
            payload[key] = inp.type === "number" ? Number(inp.value) : inp.value.trim();
          }
          try {
            await window.DashboardApi.apiJson("/api/dashboard/system/settings", {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            setBanner("Settings saved successfully.");
          } catch (err) {
            setBanner(`Validation error: ${err.message}`, true);
          }
        });
        panel.appendChild(form);
        body.appendChild(panel);
      } else if (sysState.section === "integrations") {
        const data = await window.DashboardApi.apiJson("/api/dashboard/system/integrations");
        setBanner(null);
        for (const it of data.items || []) {
          const card = document.createElement("div");
          card.className = "know-card";
          const top = document.createElement("div");
          top.className = "know-card-top";
          const title = document.createElement("div");
          title.className = "know-card-title";
          title.textContent = `${it.name} (${it.id})`;
          const badges = document.createElement("div");
          badges.className = "know-card-badges";
          badges.appendChild(pill(it.status, "lang-tag ag-st-completed"));
          badges.appendChild(pill(`hooks:${it.lifecycle_hooks}`, "lang-tag"));
          top.appendChild(title);
          top.appendChild(badges);
          card.appendChild(top);
          const prevBtn = document.createElement("button");
          prevBtn.className = "btn btn-secondary btn-sm";
          prevBtn.type = "button";
          prevBtn.textContent = "Preview MCP Config";
          prevBtn.addEventListener("click", async () => {
            const pv = await window.DashboardApi.apiJson(`/api/dashboard/system/integrations/${encodeURIComponent(it.id)}/preview`, { method: "POST" });
            setBanner(`Preview for ${it.id}: ${JSON.stringify(pv.preview)}`);
          });
          card.appendChild(prevBtn);
          body.appendChild(card);
        }
      } else if (sysState.section === "storage") {
        const st = await window.DashboardApi.apiJson("/api/dashboard/system/storage");
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const s1 = addSection(panel, "SQLite Storage");
        addMetaRow(s1, "Engine / Version", `${st.engine} • SQLite ${st.sqlite_version}`);
        addMetaRow(s1, "Schema Version", st.schema_version);
        addMetaRow(s1, "Size", fmtBytes(st.db_size_bytes));
        const acts = document.createElement("div");
        acts.className = "ag-nav-row";
        const icBtn = document.createElement("button");
        icBtn.className = "btn btn-primary btn-sm";
        icBtn.type = "button";
        icBtn.textContent = "Run Integrity Check";
        icBtn.addEventListener("click", async () => {
          const res = await window.DashboardApi.apiJson("/api/dashboard/system/storage/integrity-check", { method: "POST" });
          setBanner(`Integrity check: sqlite=${res.sqlite_integrity}, fts5=${res.fts5_integrity}`);
        });
        const walBtn = document.createElement("button");
        walBtn.className = "btn btn-secondary btn-sm";
        walBtn.type = "button";
        walBtn.textContent = "WAL Checkpoint";
        walBtn.addEventListener("click", async () => {
          const res = await window.DashboardApi.apiJson("/api/dashboard/system/storage/wal-checkpoint", { method: "POST" });
          setBanner(`WAL checkpoint completed: ${JSON.stringify(res.wal_checkpoint)}`);
        });
        acts.appendChild(icBtn);
        acts.appendChild(walBtn);
        s1.appendChild(acts);

        const s2 = addSection(panel, "Table Row Counts");
        for (const [tbl, cnt] of Object.entries(st.table_counts || {})) {
          addMetaRow(s2, tbl, cnt);
        }
        body.appendChild(panel);
      } else if (sysState.section === "privacy") {
        const priv = await window.DashboardApi.apiJson("/api/dashboard/system/privacy");
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const s1 = addSection(panel, "Data Inventory");
        for (const inv of priv.inventory || []) {
          const row = document.createElement("div");
          row.className = "ag-subitem";
          row.textContent = `${inv.store}: ${inv.count} rows — ${inv.purpose} (${inv.disposable ? "disposable telemetry" : "protected"})`;
          s1.appendChild(row);
        }
        const clBtn = document.createElement("button");
        clBtn.className = "btn btn-danger btn-sm";
        clBtn.type = "button";
        clBtn.textContent = "Cleanup Old Retrieval Telemetry (>30d)";
        clBtn.addEventListener("click", async () => {
          if (!window.confirm("Delete retrieval_events older than 30 days? Explicit memories are never deleted.")) return;
          const res = await window.DashboardApi.apiJson("/api/dashboard/system/privacy/cleanup", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirm: true, target: "retrieval_events", older_than_days: 30 }),
          });
          setBanner(`Deleted ${res.deleted} old retrieval_events.`);
          await renderSection();
        });
        s1.appendChild(clBtn);
        body.appendChild(panel);
      } else if (sysState.section === "backups") {
        const [bks, maint] = await Promise.all([
          window.DashboardApi.apiJson("/api/dashboard/system/backups"),
          window.DashboardApi.apiJson("/api/dashboard/system/maintenance"),
        ]);
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const acts = document.createElement("div");
        acts.className = "ag-nav-row";
        const crBtn = document.createElement("button");
        crBtn.className = "btn btn-primary btn-sm";
        crBtn.type = "button";
        crBtn.textContent = "Create Backup";
        crBtn.addEventListener("click", async () => {
          const res = await window.DashboardApi.apiJson("/api/dashboard/system/backups", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
          setBanner(`Created backup ${res.filename} (${fmtBytes(res.size_bytes)})`);
          await renderSection();
        });
        acts.appendChild(crBtn);
        for (const [op, lbl] of [["clear_expired_cache", "Clear Expired Cache"], ["rebuild_fts5", "Rebuild FTS5"], ["verify_integrity", "Verify Integrity"]]) {
          const b = document.createElement("button");
          b.className = "btn btn-secondary btn-sm";
          b.type = "button";
          b.textContent = lbl;
          b.addEventListener("click", async () => {
            const res = await window.DashboardApi.apiJson(`/api/dashboard/system/maintenance/${op}/run`, { method: "POST" });
            setBanner(`Maintenance ${op}: ${res.status} (affected=${res.affected_records})`);
            await renderSection();
          });
          acts.appendChild(b);
        }
        panel.appendChild(acts);

        const bSec = addSection(panel, `Backups (${(bks.items || []).length})`);
        for (const bk of bks.items || []) {
          const row = document.createElement("div");
          row.className = "ag-subitem";
          row.textContent = `${bk.filename} • ${fmtBytes(bk.size_bytes)} • ${bk.created_at}`;
          bSec.appendChild(row);
        }
        const mSec = addSection(panel, `Maintenance Audit (${(maint.items || []).length})`);
        for (const m of (maint.items || []).slice(0, 8)) {
          const row = document.createElement("div");
          row.className = "meta-text mono-text";
          row.textContent = `${m.created_at} • ${m.operation} -> ${m.status} (affected=${m.affected_records})`;
          mSec.appendChild(row);
        }
        body.appendChild(panel);
      } else {
        const rt = await window.DashboardApi.apiJson("/api/dashboard/system/runtime");
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const pre = document.createElement("pre");
        pre.className = "know-content-full";
        pre.textContent = JSON.stringify(rt.diagnostics || {}, null, 2);
        panel.appendChild(pre);
        body.appendChild(panel);
      }
    } catch (err) {
      setBanner(`Failed to load ${sysState.section}: ${err.message}`, true);
    }
  }

  function bindControls() {
    for (const tab of document.querySelectorAll("#system-view .know-tab")) {
      tab.addEventListener("click", () => {
        sysState.section = tab.dataset.section;
        for (const t of document.querySelectorAll("#system-view .know-tab")) {
          t.classList.toggle("active", t === tab);
        }
        renderSection();
      });
    }
  }

  let bound = false;
  window.SystemSettingsConsole = {
    async open() {
      if (!bound) {
        bindControls();
        bound = true;
      }
      await renderHeaderStats();
      await renderSection();
    },
    clear() {
      clear(el("sys-body"));
      setBanner(null);
    },
  };
})();
