/* Milestone 7.7 — Consistency & Project Health Explorer */
(function () {
  "use strict";

  const cState = {
    projectId: null,
    mode: "graph",
    section: "warnings", // overview | warnings | knowledge | history
    search: "",
    severity: "",
    warningType: "",
    status: "active",
    sort: "severity",
    limit: 50,
    offset: 0,
    total: 0,
    hasMore: false,
    selectedId: null,
    health: null,
    stats: null,
    modeToggle: null,
    graphCtrl: null,
  };

  function el(id) {
    return document.getElementById(id);
  }

  function clear(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
  }

  function setBanner(msg, isErr = false) {
    const node = el("con-state");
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

  function pill(text, cls = "lang-tag") {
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

  function renderHealthHeader(health) {
    cState.health = health;
    const hp = el("con-health-pill");
    if (hp && health) {
      const st = health.health_status || "healthy";
      hp.textContent = st.replace(/_/g, " ").toUpperCase();
      hp.className = `status-pill ${
        st === "healthy" ? "status-synced" : st === "degraded" ? "status-error" : "status-stale"
      }`;
    }
    const wrap = el("con-stats");
    if (!wrap) return;
    clear(wrap);
    const s = health?.statistics;
    cState.stats = s;
    if (!s) return;
    const chips = [
      `${s.active_warnings} active / ${s.total_warnings} total`,
      `${s.critical_warnings} critical`,
      `${s.high_warnings} high`,
      `${s.medium_warnings} medium`,
      `${s.low_warnings} low`,
      `${s.stale_knowledge} stale knowledge`,
      `${s.broken_dependencies} broken deps`,
      `${s.dependency_coverage_percent}% dep coverage`,
    ];
    for (const c of chips) {
      wrap.appendChild(pill(c, "mono-pill"));
    }
  }

  function renderPagination() {
    const pag = el("con-pagination");
    if (!pag) return;
    pag.classList.toggle("hidden", cState.total <= cState.limit && cState.offset === 0);
    const page = Math.floor(cState.offset / cState.limit) + 1;
    const pages = Math.max(1, Math.ceil(cState.total / cState.limit));
    el("con-page-info").textContent = `Page ${page} of ${pages} (${cState.total} items)`;
    el("con-prev-page").disabled = cState.offset <= 0;
    el("con-next-page").disabled = !cState.hasMore;
  }

  async function openWarningInspector(warningId) {
    cState.selectedId = warningId;
    const ins = el("con-inspector");
    ins.classList.remove("hidden");
    el("con-det-title").textContent = "Loading warning...";
    clear(el("con-det-badges"));
    clear(el("con-det-meta"));
    clear(el("con-det-actions"));
    clear(el("con-det-sections"));

    try {
      const [w, rel] = await Promise.all([
        window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/warnings/${encodeURIComponent(warningId)}`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/warnings/${encodeURIComponent(warningId)}/related`),
      ]);
      el("con-det-title").textContent = w.warning_type.replace(/_/g, " ");
      const badges = el("con-det-badges");
      badges.appendChild(pill(w.severity, `lang-tag ag-st-${w.severity === "high" || w.severity === "critical" ? "failed" : "idle"}`));
      badges.appendChild(pill(w.status, `lang-tag ag-st-${w.status === "resolved" ? "completed" : w.status === "dismissed" ? "inactive" : "idle"}`));
      badges.appendChild(pill(`${Math.round((w.confidence || 0) * 100)}% confidence`));

      const meta = el("con-det-meta");
      addMetaRow(meta, "Warning ID", w.id);
      addMetaRow(meta, "Detected", fmtDate(w.created_at));
      addMetaRow(meta, "Last Seen", fmtDate(w.last_seen_at || w.updated_at));
      if (w.acknowledged_at) addMetaRow(meta, "Acknowledged", fmtDate(w.acknowledged_at));
      if (w.resolved_at) addMetaRow(meta, "Resolved", fmtDate(w.resolved_at));
      if (w.dismissed_at) addMetaRow(meta, "Dismissed", fmtDate(w.dismissed_at));
      if (w.dismissal_reason) addMetaRow(meta, "Dismissal Reason", w.dismissal_reason);

      const actions = el("con-det-actions");
      if (w.status === "open" || w.status === "reopened") {
        const ackBtn = document.createElement("button");
        ackBtn.className = "btn btn-secondary btn-sm";
        ackBtn.type = "button";
        ackBtn.textContent = "Acknowledge";
        ackBtn.addEventListener("click", async () => {
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${cState.projectId}/consistency/warnings/${encodeURIComponent(w.id)}/acknowledge`,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: "Acknowledged in dashboard" }) }
          );
          await refreshAllAndInspect(w.id);
        });
        actions.appendChild(ackBtn);
      }
      if (w.status !== "resolved" && w.status !== "dismissed") {
        const resBtn = document.createElement("button");
        resBtn.className = "btn btn-primary btn-sm";
        resBtn.type = "button";
        resBtn.textContent = "Mark Resolved";
        resBtn.addEventListener("click", async () => {
          if (!window.confirm("Mark this warning as resolved?")) return;
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${cState.projectId}/consistency/warnings/${encodeURIComponent(w.id)}/resolve`,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: "Resolved in dashboard" }) }
          );
          await refreshAllAndInspect(w.id);
        });
        actions.appendChild(resBtn);

        const disBtn = document.createElement("button");
        disBtn.className = "btn btn-danger btn-sm";
        disBtn.type = "button";
        disBtn.textContent = "Dismiss";
        disBtn.addEventListener("click", async () => {
          const reason = window.prompt("Dismissal reason (required for audit trail):", "Expected external or intentional behavior");
          if (reason === null) return;
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${cState.projectId}/consistency/warnings/${encodeURIComponent(w.id)}/dismiss`,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }) }
          );
          await refreshAllAndInspect(w.id);
        });
        actions.appendChild(disBtn);
      }

      const secs = el("con-det-sections");
      const descSec = addSection(secs, "What Was Detected");
      const descEl = document.createElement("div");
      descEl.className = "arch-detail-summary";
      descEl.textContent = w.description;
      descSec.appendChild(descEl);

      const evSec = addSection(secs, "Supporting Evidence");
      const evEl = document.createElement("div");
      evEl.className = "arch-detail-summary";
      evEl.textContent = w.evidence || "No additional evidence text recorded.";
      evSec.appendChild(evEl);

      const sugSec = addSection(secs, "Suggested Resolution");
      const sugEl = document.createElement("div");
      sugEl.className = "arch-detail-summary";
      sugEl.textContent = w.suggested_investigation || "Inspect the affected files and knowledge entries.";
      sugSec.appendChild(sugEl);

      const relSec = addSection(secs, "Related Entities");
      for (const f of rel.files || []) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "dep-link";
        b.textContent = `File: ${f.relative_path} (${f.language})`;
        b.addEventListener("click", () => window.switchDashboardView?.("architecture"));
        relSec.appendChild(b);
      }
      for (const m of rel.memories || []) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "dep-link";
        b.textContent = `Knowledge: ${m.title} [${m.freshness}]`;
        b.addEventListener("click", () => window.switchDashboardView?.("knowledge"));
        relSec.appendChild(b);
      }
      if (!(rel.files?.length || rel.memories?.length)) {
        const p = document.createElement("div");
        p.className = "meta-text";
        p.textContent = w.affected_sources?.length ? `Sources: ${w.affected_sources.join(", ")}` : "No linked entities found.";
        relSec.appendChild(p);
      }

      const histSec = addSection(secs, `Status History (${(w.status_history || []).length})`);
      for (const h of w.status_history || []) {
        const row = document.createElement("div");
        row.className = "meta-text mono-text";
        row.textContent = `${fmtDate(h.at)}: ${h.from || "init"} -> ${h.to}${h.reason ? ` (${h.reason})` : ""}`;
        histSec.appendChild(row);
      }
    } catch (err) {
      el("con-det-title").textContent = "Failed to load warning";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("con-det-sections").appendChild(p);
    }
  }

  async function refreshAllAndInspect(wid) {
    const health = await window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/health`);
    renderHealthHeader(health);
    await loadActiveSection();
    if (wid) await openWarningInspector(wid);
  }

  function renderOverviewSection() {
    const list = el("con-list");
    clear(list);
    setBanner(null);
    const h = cState.health;
    if (!h) {
      setBanner("No health data available.");
      return;
    }
    const card = document.createElement("div");
    card.className = "panel";
    const title = document.createElement("h3");
    title.textContent = `Overall Status: ${h.health_status.replace(/_/g, " ").toUpperCase()}`;
    const exp = document.createElement("p");
    exp.className = "meta-text";
    exp.textContent = h.explanation;
    card.appendChild(title);
    card.appendChild(exp);

    const detSec = addSection(card, `Detected Issues (${(h.detected_issues || []).length})`);
    if (!(h.detected_issues || []).length) {
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = "No active structural or consistency defects detected.";
      detSec.appendChild(p);
    } else {
      for (const d of h.detected_issues) {
        const item = document.createElement("div");
        item.className = "ag-subitem";
        item.textContent = d;
        detSec.appendChild(item);
      }
    }

    const infSec = addSection(card, `Inferred Risks & Coverage Notes (${(h.inferred_risks || []).length})`);
    if (!(h.inferred_risks || []).length) {
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = "No inferred risks.";
      infSec.appendChild(p);
    } else {
      for (const r of h.inferred_risks) {
        const item = document.createElement("div");
        item.className = "ag-subitem";
        item.textContent = r;
        infSec.appendChild(item);
      }
    }
    list.appendChild(card);
    el("con-pagination")?.classList.add("hidden");
  }

  function renderWarningsList(items) {
    const list = el("con-list");
    clear(list);
    if (!items.length) {
      setBanner("No consistency warnings match the current filters.");
      return;
    }
    setBanner(null);
    for (const w of items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = `know-card${cState.selectedId === w.id ? " selected" : ""}`;

      const top = document.createElement("div");
      top.className = "know-card-top";
      const title = document.createElement("div");
      title.className = "know-card-title";
      title.textContent = w.description;
      const badges = document.createElement("div");
      badges.className = "know-card-badges";
      badges.appendChild(pill(w.severity, `lang-tag ag-st-${w.severity === "high" || w.severity === "critical" ? "failed" : "idle"}`));
      badges.appendChild(pill(w.warning_type.replace(/_/g, " ")));
      badges.appendChild(pill(w.status));
      badges.appendChild(pill(`${Math.round((w.confidence || 0) * 100)}%`));
      top.appendChild(title);
      top.appendChild(badges);
      card.appendChild(top);

      const prev = document.createElement("div");
      prev.className = "know-card-preview";
      prev.textContent = w.evidence || w.suggested_investigation || "";
      card.appendChild(prev);

      const meta = document.createElement("div");
      meta.className = "know-card-meta";
      const srcSpan = document.createElement("span");
      srcSpan.textContent = w.affected_sources?.length ? `Affected: ${w.affected_sources.slice(0, 3).join(", ")}` : `warning:${w.id.slice(0, 8)}`;
      const tsSpan = document.createElement("span");
      tsSpan.textContent = fmtDate(w.created_at);
      meta.appendChild(srcSpan);
      meta.appendChild(tsSpan);
      card.appendChild(meta);

      card.addEventListener("click", () => openWarningInspector(w.id));
      list.appendChild(card);
    }
  }

  function renderKnowledgeConsistency(items) {
    const list = el("con-list");
    clear(list);
    if (!items.length) {
      setBanner("All knowledge entries and decisions are currently verified against source files.");
      return;
    }
    setBanner(null);
    for (const m of items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "know-card";
      const top = document.createElement("div");
      top.className = "know-card-top";
      const title = document.createElement("div");
      title.className = "know-card-title";
      title.textContent = m.title;
      const badges = document.createElement("div");
      badges.className = "know-card-badges";
      badges.appendChild(pill(m.category));
      badges.appendChild(pill(`freshness:${m.freshness}`));
      badges.appendChild(pill(`provenance:${m.provenance_status}`));
      if (m.decision_freshness) badges.appendChild(pill(m.decision_freshness));
      top.appendChild(title);
      top.appendChild(badges);
      card.appendChild(top);

      const meta = document.createElement("div");
      meta.className = "know-card-meta";
      const idSpan = document.createElement("span");
      idSpan.textContent = `${m.source_type} • ${m.id.slice(0, 8)}`;
      const tsSpan = document.createElement("span");
      tsSpan.textContent = fmtDate(m.updated_at);
      meta.appendChild(idSpan);
      meta.appendChild(tsSpan);
      card.appendChild(meta);

      card.addEventListener("click", () => window.switchDashboardView?.(m.category === "Decisions" ? "decisions" : "knowledge"));
      list.appendChild(card);
    }
  }

  function renderHistory(items) {
    const list = el("con-list");
    clear(list);
    if (!items.length) {
      setBanner("No historical health assessments recorded yet. History begins from the first recorded assessment (click Run Health Assessment).");
      return;
    }
    setBanner(null);
    for (const a of items) {
      const card = document.createElement("div");
      card.className = "know-card";
      const top = document.createElement("div");
      top.className = "know-card-top";
      const title = document.createElement("div");
      title.className = "know-card-title";
      title.textContent = `${a.health_status.replace(/_/g, " ").toUpperCase()} — ${a.open_warnings} active warning(s)`;
      const badges = document.createElement("div");
      badges.className = "know-card-badges";
      badges.appendChild(pill(`+${a.newly_detected} new`));
      badges.appendChild(pill(`${a.resolved_count} resolved`));
      badges.appendChild(pill(`${a.reopened_count} reopened`));
      badges.appendChild(pill(`${a.dependency_coverage}% dep cov`));
      top.appendChild(title);
      top.appendChild(badges);
      card.appendChild(top);

      const prev = document.createElement("div");
      prev.className = "know-card-preview";
      prev.textContent = a.explanation;
      card.appendChild(prev);

      const meta = document.createElement("div");
      meta.className = "know-card-meta";
      const ts = document.createElement("span");
      ts.textContent = fmtDate(a.created_at);
      meta.appendChild(ts);
      card.appendChild(meta);
      list.appendChild(card);
    }
  }

  async function loadActiveSection() {
    if (!cState.projectId) return;
    if (cState.section === "overview") {
      renderOverviewSection();
      return;
    }
    setBanner(`Loading ${cState.section}...`);
    const params = new URLSearchParams();
    params.set("limit", String(cState.limit));
    params.set("offset", String(cState.offset));

    try {
      if (cState.section === "warnings") {
        if (cState.search) params.set("search", cState.search);
        if (cState.severity) params.set("severity", cState.severity);
        if (cState.warningType) params.set("warning_type", cState.warningType);
        if (cState.status) params.set("status", cState.status);
        if (cState.sort) params.set("sort", cState.sort);
        const data = await window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency?${params.toString()}`);
        cState.total = data.total || 0;
        cState.hasMore = Boolean(data.has_more);
        renderWarningsList(data.items || []);
      } else if (cState.section === "knowledge") {
        const data = await window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/knowledge?${params.toString()}`);
        cState.total = data.total || 0;
        cState.hasMore = Boolean(data.has_more);
        renderKnowledgeConsistency(data.items || []);
      } else {
        const data = await window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/health/history?${params.toString()}`);
        cState.total = data.total || 0;
        cState.hasMore = Boolean(data.has_more);
        renderHistory(data.items || []);
      }
      renderPagination();
    } catch (err) {
      clear(el("con-list"));
      setBanner(`Failed to load ${cState.section}: ${err.message}`, true);
    }
  }

  function applyPresentationMode(mode) {
    cState.mode = mode === "table" ? "table" : "graph";
    const graphStage = el("con-graph-stage");
    const tableStage = el("con-table-stage");
    const inspector = el("con-inspector");
    const tableWorkspace = el("con-table-workspace");
    if (graphStage) graphStage.classList.toggle("hidden", cState.mode !== "graph");
    if (tableStage) tableStage.classList.toggle("hidden", cState.mode !== "table");
    if (inspector) {
      if (cState.mode === "graph" && graphStage) {
        inspector.classList.add("arch-detail-overlay");
        graphStage.appendChild(inspector);
      } else if (tableWorkspace) {
        inspector.classList.remove("arch-detail-overlay");
        tableWorkspace.appendChild(inspector);
      }
    }
    if (cState.mode === "graph" && cState.graphCtrl) {
      loadGraph();
    }
  }

  async function loadGraph() {
    if (!cState.projectId || !cState.graphCtrl) return;
    const pid = cState.projectId;
    const wParams = new URLSearchParams({ limit: "200", status: cState.status || "", sort: cState.sort });
    if (cState.severity) wParams.set("severity", cState.severity);
    if (cState.warningType) wParams.set("warning_type", cState.warningType);
    if (cState.search) wParams.set("search", cState.search);
    try {
      cState.graphCtrl.showBanner(null);
      const [warnRes, knowCon] = await Promise.all([
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/consistency?${wParams.toString()}`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/consistency/knowledge`),
      ]);

      const nodes = [];
      const edges = [];
      const nodeIds = new Set();

      const addNode = (n) => {
        if (!nodeIds.has(n.id)) {
          nodeIds.add(n.id);
          nodes.push(n);
        }
      };

      for (const w of warnRes.items || []) {
        const rawWid = w.id || w.warning_id;
        if (!rawWid) continue;
        const wid = `warn:${rawWid}`;
        addNode({
          id: wid,
          kind: "warning",
          rawId: rawWid,
          title: w.title || w.warning_type,
          label: w.title || w.warning_type,
          severity: w.severity || "medium",
          warning_type: w.warning_type || "",
          status: w.status || "open",
          summary: w.description || "",
          degree: 0,
        });
        for (const fp of w.affected_files || []) {
          const fid = `file:${fp}`;
          addNode({
            id: fid,
            kind: "file",
            rawId: fp,
            title: fp,
            label: fp.split("/").pop() || fp,
            status: "affected",
            degree: 0,
          });
          edges.push({ source: wid, target: fid, relation_type: "affects_file" });
        }
      }

      for (const item of knowCon.items || []) {
        const kid = `know:${item.id}`;
        addNode({
          id: kid,
          kind: "memory",
          rawId: item.id,
          title: item.title || item.id,
          label: item.title || item.id,
          category: item.category || "Knowledge",
          consistency_state: item.consistency_state || item.freshness || "current",
          status: item.freshness || "current",
          degree: 0,
        });
        for (const sf of item.source_files || []) {
          const fp = typeof sf === "string" ? sf : sf.file_path || sf.path || "";
          if (!fp) continue;
          const fid = `file:${fp}`;
          addNode({
            id: fid,
            kind: "file",
            rawId: fp,
            title: fp,
            label: fp.split("/").pop() || fp,
            status: item.consistency_state === "missing" ? "missing" : "verified",
            degree: 0,
          });
          edges.push({
            source: kid,
            target: fid,
            relation_type: item.consistency_state === "missing" ? "missing_source" : "evidenced_by",
          });
        }
      }

      const deg = new Map();
      for (const e of edges) {
        deg.set(e.source, (deg.get(e.source) || 0) + 1);
        deg.set(e.target, (deg.get(e.target) || 0) + 1);
      }
      for (const n of nodes) n.degree = deg.get(n.id) || 0;

      cState.graphCtrl.setData(nodes, edges, `${nodes.length} nodes · ${edges.length} integrity links`);
    } catch (err) {
      cState.graphCtrl.showBanner(`Failed to load consistency graph: ${err.message}`, true);
    }
  }

  function switchSection(section) {
    cState.section = section;
    cState.offset = 0;
    for (const tab of document.querySelectorAll("#consistency-view .know-tab")) {
      tab.classList.toggle("active", tab.dataset.section === section);
    }
    loadActiveSection();
  }

  let searchTimer = null;
  function bindControls() {
    if (window.GraphShared) {
      cState.modeToggle = window.GraphShared.createModeToggle({
        viewKey: "consistency",
        container: el("con-mode-toggle"),
        onChange: (mode) => applyPresentationMode(mode),
      });
      cState.mode = cState.modeToggle.getMode();
      cState.graphCtrl = window.GraphShared.createGraphController({
        canvasId: "con-canvas",
        tooltipId: "con-tooltip",
        emptyId: "con-empty",
        bannerId: "con-banner",
        statsId: "con-graph-stats",
        zoomInId: "con-zoom-in",
        zoomOutId: "con-zoom-out",
        fitId: "con-btn-fit",
        resetId: "con-btn-reset",
        searchInputId: "con-graph-search",
        layout: "force",
        nodeColor: (n) => {
          if (n.kind === "warning") {
            if (n.severity === "critical" || n.severity === "high" || n.warning_type === "conflicting_decisions") return "#EF4444";
            return "#EAB308";
          }
          if (n.kind === "file") {
            return n.status === "missing" ? "#EF4444" : "#38BDF8";
          }
          const cs = String(n.consistency_state || n.status || "").toLowerCase();
          if (cs === "stale" || cs === "stale_evidence") return "#EAB308";
          if (cs === "missing" || cs === "conflict") return "#EF4444";
          if (cs === "current" || cs === "verified") return "#22C55E";
          return "#00D5F2";
        },
        nodeBadge: (n) => {
          const st = String(n.consistency_state || n.status || "").toLowerCase();
          if (st === "superseded" || st === "historical") return { ringColor: "rgba(148, 163, 184, 0.7)", dashed: true };
          if (n.kind === "warning" && (n.severity === "critical" || n.severity === "high")) return { ringColor: "#EF4444" };
          return null;
        },
        edgeStyle: (e, isActive, isDimmed) => {
          const isBroken = e.relation_type === "missing_source" || e.relation_type === "affects_file";
          return {
            color: isActive
              ? "rgba(0, 213, 242, 0.9)"
              : isDimmed
              ? "rgba(148, 163, 184, 0.06)"
              : isBroken
              ? "rgba(239, 68, 68, 0.48)"
              : "rgba(34, 197, 94, 0.3)",
            width: isActive ? 1.8 : 1.0,
            directed: true,
            dashed: e.relation_type === "missing_source",
          };
        },
        searchText: (n) => `${n.title} ${n.kind} ${n.warning_type || ""} ${n.status || ""}`,
        tooltipLines: (n) => ({
          title: n.title,
          subtitle:
            n.kind === "warning"
              ? `${String(n.severity || "").toUpperCase()} • ${n.warning_type} • ${n.status}`
              : n.kind === "file"
              ? `Source File • ${n.status} • ${n.degree || 0} link(s)`
              : `Memory (${n.category || "Knowledge"}) • ${n.consistency_state || n.status}`,
        }),
        onSelect: (n) => {
          if (n.kind === "warning") {
            openWarningInspector(n.rawId);
          } else if (n.kind === "memory") {
            cState.graphCtrl?.showBanner(`Selected memory "${n.title}" (${n.consistency_state || n.status})`, false);
          } else if (n.kind === "file") {
            cState.graphCtrl?.showBanner(`Affected file: ${n.rawId}`, false);
          }
        },
        onClearSelection: () => {
          cState.selectedId = null;
          el("con-inspector")?.classList.add("hidden");
        },
        onReset: () => {
          cState.selectedId = null;
          cState.search = "";
          cState.severity = "";
          cState.warningType = "";
          if (el("con-graph-search")) el("con-graph-search").value = "";
          if (el("con-search")) el("con-search").value = "";
          if (el("con-graph-severity")) el("con-graph-severity").value = "";
          if (el("con-severity")) el("con-severity").value = "";
          if (el("con-graph-type")) el("con-graph-type").value = "";
          if (el("con-type")) el("con-type").value = "";
          el("con-inspector")?.classList.add("hidden");
          loadActiveSection();
          loadGraph();
        },
      });
    }

    el("con-graph-search")?.addEventListener("input", (e) => {
      cState.search = e.target.value.trim();
      if (el("con-search")) el("con-search").value = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveSection, 220);
    });
    el("con-graph-severity")?.addEventListener("change", (e) => {
      cState.severity = e.target.value;
      if (el("con-severity")) el("con-severity").value = e.target.value;
      cState.offset = 0;
      loadActiveSection();
      loadGraph();
    });
    el("con-graph-type")?.addEventListener("change", (e) => {
      cState.warningType = e.target.value;
      if (el("con-type")) el("con-type").value = e.target.value;
      cState.offset = 0;
      loadActiveSection();
      loadGraph();
    });

    for (const tab of document.querySelectorAll("#consistency-view .know-tab")) {
      tab.addEventListener("click", () => switchSection(tab.dataset.section));
    }
    el("con-search")?.addEventListener("input", (e) => {
      cState.search = e.target.value.trim();
      if (el("con-graph-search")) el("con-graph-search").value = e.target.value;
      cState.graphCtrl?.setSearchTerm(cState.search);
      cState.offset = 0;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveSection, 220);
    });
    el("con-severity")?.addEventListener("change", (e) => {
      cState.severity = e.target.value;
      if (el("con-graph-severity")) el("con-graph-severity").value = e.target.value;
      cState.offset = 0;
      loadActiveSection();
      if (cState.mode === "graph") loadGraph();
    });
    el("con-type")?.addEventListener("change", (e) => {
      cState.warningType = e.target.value;
      if (el("con-graph-type")) el("con-graph-type").value = e.target.value;
      cState.offset = 0;
      loadActiveSection();
      if (cState.mode === "graph") loadGraph();
    });
    el("con-status")?.addEventListener("change", (e) => {
      cState.status = e.target.value;
      cState.offset = 0;
      loadActiveSection();
      if (cState.mode === "graph") loadGraph();
    });
    el("con-sort")?.addEventListener("change", (e) => {
      cState.sort = e.target.value;
      cState.offset = 0;
      loadActiveSection();
    });
    el("con-btn-assess")?.addEventListener("click", async () => {
      if (!cState.projectId) return;
      const btn = el("con-btn-assess");
      btn.disabled = true;
      btn.textContent = "Assessing...";
      try {
        const health = await window.DashboardApi.apiJson(`/api/dashboard/projects/${cState.projectId}/consistency/assess`, { method: "POST" });
        renderHealthHeader(health);
        await loadActiveSection();
        if (cState.mode === "graph") await loadGraph();
      } catch (err) {
        setBanner(`Assessment failed: ${err.message}`, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Run Health Assessment";
      }
    });
    el("con-prev-page")?.addEventListener("click", () => {
      if (cState.offset > 0) {
        cState.offset = Math.max(0, cState.offset - cState.limit);
        loadActiveSection();
      }
    });
    el("con-next-page")?.addEventListener("click", () => {
      if (cState.hasMore) {
        cState.offset += cState.limit;
        loadActiveSection();
      }
    });
    el("con-det-close")?.addEventListener("click", () => {
      cState.selectedId = null;
      cState.graphCtrl?.selectId(null);
      el("con-inspector").classList.add("hidden");
      loadActiveSection();
    });
  }

  let bound = false;
  window.ConsistencyExplorer = {
    async open(projectId) {
      if (!bound) {
        bindControls();
        bound = true;
      }
      cState.projectId = projectId;
      cState.offset = 0;
      try {
        const health = await window.DashboardApi.apiJson(`/api/dashboard/projects/${projectId}/consistency/health`);
        renderHealthHeader(health);
      } catch {
        renderHealthHeader(null);
      }
      applyPresentationMode(cState.mode);
      await loadActiveSection();
    },
    clear() {
      cState.projectId = null;
      cState.selectedId = null;
      cState.graphCtrl?.clear();
      clear(el("con-list"));
      clear(el("con-stats"));
      el("con-inspector")?.classList.add("hidden");
      setBanner(null);
    },
  };
})();
