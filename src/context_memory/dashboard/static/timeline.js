"use strict";

window.TimelineExplorer = (() => {
  const CATEGORIES = [
    ["", "All"],
    ["files", "Files"],
    ["knowledge", "Knowledge"],
    ["decisions", "Decisions"],
    ["agents", "Agents"],
    ["tasks", "Tasks"],
    ["sessions", "Sessions"],
    ["dependencies", "Dependencies"],
    ["warnings", "Warnings"],
    ["synchronization", "Synchronization"],
  ];

  const tState = {
    projectId: null,
    mode: "graph",
    category: "",
    severity: "",
    origin: "",
    dateFrom: "",
    dateTo: "",
    query: "",
    sort: "newest",
    entityFilter: null,
    limit: 25,
    offset: 0,
    selectedId: null,
    debounceTimer: null,
    initialized: false,
    modeToggle: null,
    graphCtrl: null,
  };

  const TL_CAT_COLORS = {
    files: "#38BDF8",
    knowledge: "#00D5F2",
    decisions: "#F43F5E",
    agents: "#A855F7",
    tasks: "#22C55E",
    sessions: "#10B981",
    dependencies: "#818CF8",
    warnings: "#EAB308",
    synchronization: "#64748B",
  };

  const $ = (id) => document.getElementById(id);

  function fmtDate(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString();
    } catch {
      return iso;
    }
  }

  function dateBucket(iso) {
    if (!iso) return "Earlier";
    const d = new Date(iso);
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const startOfEvent = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    const diffDays = Math.round((startOfToday - startOfEvent) / 86400000);
    if (diffDays <= 0) return "Today";
    if (diffDays === 1) return "Yesterday";
    if (diffDays <= 7) return "Previous 7 days";
    return "Earlier";
  }

  function setStateBanner(msg, isError = false) {
    const el = $("tl-state");
    if (!msg) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.style.borderColor = isError ? "var(--danger)" : "var(--border)";
    el.style.color = isError ? "var(--danger)" : "var(--text-muted)";
    el.classList.remove("hidden");
  }

  function renderCategoryPills() {
    const root = $("tl-category-pills");
    while (root.firstChild) root.removeChild(root.firstChild);
    for (const [val, label] of CATEGORIES) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `know-cat-pill${tState.category === val ? " active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", () => {
        tState.category = val;
        tState.offset = 0;
        renderCategoryPills();
        loadList();
      });
      root.appendChild(btn);
    }
  }

  function renderStats(stats) {
    const sel = $("project-select");
    const opt = sel && sel.selectedOptions && sel.selectedOptions[0];
    $("tl-project-pill").textContent = opt ? opt.textContent.replace(/\s*\([^)]*\)\s*$/, "") : tState.projectId.slice(0, 8);
    $("tl-stat-total").textContent = `${stats.total_events} events`;
    $("tl-stat-today").textContent = `${stats.events_today} today`;
    $("tl-stat-files").textContent = `${stats.file_changes} file changes`;
    $("tl-stat-know").textContent = `${stats.knowledge_changes} knowledge`;
    $("tl-stat-dec").textContent = `${stats.decision_events} decisions`;
    $("tl-stat-tasks").textContent = `${stats.active_tasks} active tasks`;
    $("tl-stat-range").textContent = stats.latest_timestamp
      ? `Latest: ${fmtDate(stats.latest_timestamp)}`
      : "No events recorded";
  }

  function renderStream(res) {
    const stream = $("tl-stream");
    while (stream.firstChild) stream.removeChild(stream.firstChild);

    if (!res.items.length) {
      setStateBanner("No timeline events match the current project or filters.");
      $("tl-pagination").classList.add("hidden");
      return;
    }

    setStateBanner(null);
    const groups = new Map();
    for (const ev of res.items) {
      const bucket = dateBucket(ev.timestamp);
      if (!groups.has(bucket)) groups.set(bucket, []);
      groups.get(bucket).push(ev);
    }

    for (const [bucket, items] of groups.entries()) {
      const grp = document.createElement("div");
      grp.className = "tl-group";

      const hdr = document.createElement("div");
      hdr.className = "tl-group-label";
      hdr.textContent = bucket;

      const list = document.createElement("div");
      list.className = "tl-group-list";

      for (const ev of items) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = `tl-row${tState.selectedId === ev.event_id ? " selected" : ""}`;

        const dot = document.createElement("span");
        dot.className = `tl-dot tl-dot-${ev.category}`;

        const top = document.createElement("div");
        top.className = "know-card-top";
        const title = document.createElement("span");
        title.className = "know-card-title";
        title.textContent = ev.title;

        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        for (const txt of [ev.category, ev.source_subsystem, ev.provenance_origin.replace("_", " ")]) {
          const b = document.createElement("span");
          b.className = "lang-tag";
          b.textContent = txt;
          badges.appendChild(b);
        }
        top.append(title, badges);

        const desc = document.createElement("div");
        desc.className = "know-card-preview";
        desc.textContent = ev.description;

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const ent = document.createElement("span");
        ent.textContent = ev.relative_path || (ev.entity_id ? `${ev.entity_type}:${ev.entity_id.slice(0, 8)}` : ev.event_type);
        const ts = document.createElement("span");
        ts.textContent = fmtDate(ev.timestamp);
        meta.append(ent, ts);

        row.append(dot, top, desc, meta);
        row.addEventListener("click", () => openDetail(ev.event_id));
        list.appendChild(row);
      }

      grp.append(hdr, list);
      stream.appendChild(grp);
    }

    const totalPages = Math.max(1, Math.ceil(res.total / tState.limit));
    const curPage = Math.floor(tState.offset / tState.limit) + 1;
    $("tl-page-info").textContent = `Page ${curPage} of ${totalPages} (${res.total} events)`;
    $("tl-prev-page").disabled = tState.offset <= 0;
    $("tl-next-page").disabled = !res.has_more;
    $("tl-pagination").classList.toggle("hidden", res.total <= tState.limit);
  }

  async function openDetail(eventId) {
    tState.selectedId = eventId;
    $("tl-inspector").classList.remove("hidden");

    const [ev, rel] = await Promise.all([
      window.DashboardApi.apiJson(`/api/dashboard/projects/${tState.projectId}/timeline/${encodeURIComponent(eventId)}`),
      window.DashboardApi.apiJson(`/api/dashboard/projects/${tState.projectId}/timeline/${encodeURIComponent(eventId)}/related`),
    ]);

    $("tl-det-title").textContent = ev.title;
    const badges = $("tl-det-badges");
    while (badges.firstChild) badges.removeChild(badges.firstChild);
    for (const txt of [ev.category, ev.severity, ev.provenance_origin]) {
      const b = document.createElement("span");
      b.className = "lang-tag";
      b.textContent = txt;
      badges.appendChild(b);
    }

    const meta = $("tl-det-meta");
    while (meta.firstChild) meta.removeChild(meta.firstChild);
    for (const [k, v] of [
      ["Event ID", ev.event_id],
      ["Event Type", ev.event_type],
      ["Subsystem", ev.source_subsystem],
      ["Timestamp", fmtDate(ev.timestamp)],
      ["Entity", ev.relative_path || (ev.entity_id ? `${ev.entity_type} (${ev.entity_id.slice(0, 8)})` : "—")],
    ]) {
      const row = document.createElement("div");
      row.className = "bar-meta";
      const kl = document.createElement("span");
      kl.className = "kv-label";
      kl.textContent = k;
      const vl = document.createElement("span");
      vl.className = "kv-val";
      vl.textContent = v;
      row.append(kl, vl);
      meta.appendChild(row);
    }

    const actRoot = $("tl-det-actions");
    while (actRoot.firstChild) actRoot.removeChild(actRoot.firstChild);
    if (ev.entity_id || ev.relative_path) {
      const histBtn = document.createElement("button");
      histBtn.type = "button";
      histBtn.className = "btn btn-secondary btn-sm";
      histBtn.textContent = "Filter Entity History";
      histBtn.addEventListener("click", () => {
        tState.entityFilter = {
          type: ev.entity_type,
          id: ev.relative_path || ev.entity_id,
        };
        tState.offset = 0;
        $("tl-btn-clear-entity").classList.remove("hidden");
        loadEntityHistory(tState.entityFilter.type, tState.entityFilter.id);
      });
      actRoot.appendChild(histBtn);
    }
    if (ev.category === "decisions" && ev.entity_id && window.switchDashboardView) {
      const decBtn = document.createElement("button");
      decBtn.type = "button";
      decBtn.className = "btn btn-primary btn-sm";
      decBtn.textContent = "Open in Decisions";
      decBtn.addEventListener("click", () => window.switchDashboardView("decisions"));
      actRoot.appendChild(decBtn);
    } else if (ev.category === "knowledge" && window.switchDashboardView) {
      const knBtn = document.createElement("button");
      knBtn.type = "button";
      knBtn.className = "btn btn-primary btn-sm";
      knBtn.textContent = "Open in Knowledge";
      knBtn.addEventListener("click", () => window.switchDashboardView("knowledge"));
      actRoot.appendChild(knBtn);
    }

    $("tl-det-desc").textContent = ev.description;
    $("tl-det-meta-json").textContent = JSON.stringify(ev.metadata || {}, null, 2);

    const relRoot = $("tl-det-related");
    while (relRoot.firstChild) relRoot.removeChild(relRoot.firstChild);
    if (!rel.related_events.length) {
      const none = document.createElement("div");
      none.className = "meta-text";
      none.textContent = "No other events recorded for this entity.";
      relRoot.appendChild(none);
    } else {
      for (const re of rel.related_events) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "dep-link";
        const lSpan = document.createElement("span");
        lSpan.textContent = re.title;
        const rSpan = document.createElement("span");
        rSpan.textContent = fmtDate(re.timestamp);
        btn.append(lSpan, rSpan);
        btn.addEventListener("click", () => openDetail(re.event_id));
        relRoot.appendChild(btn);
      }
    }
  }

  async function loadEntityHistory(entityType, entityId) {
    try {
      const res = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${tState.projectId}/timeline/entities/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}?limit=${tState.limit}&offset=${tState.offset}`
      );
      renderStream(res);
    } catch (err) {
      setStateBanner(`Failed to load entity history: ${err.message}`, true);
    }
  }

  async function loadList() {
    if (!tState.projectId) return;
    if (tState.entityFilter) {
      return loadEntityHistory(tState.entityFilter.type, tState.entityFilter.id);
    }
    const params = new URLSearchParams({
      sort: tState.sort,
      limit: String(tState.limit),
      offset: String(tState.offset),
    });
    if (tState.category) params.set("category", tState.category);
    if (tState.severity) params.set("severity", tState.severity);
    if (tState.origin) params.set("origin", tState.origin);
    if (tState.dateFrom) params.set("date_from", `${tState.dateFrom}T00:00:00`);
    if (tState.dateTo) params.set("date_to", `${tState.dateTo}T23:59:59`);
    if (tState.query) params.set("q", tState.query);

    try {
      const res = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${tState.projectId}/timeline?${params.toString()}`
      );
      renderStream(res);
    } catch (err) {
      setStateBanner(`Failed to load timeline: ${err.message}`, true);
    }
  }

  function applyPresentationMode(mode) {
    tState.mode = mode === "table" ? "table" : "graph";
    const graphStage = $("tl-graph-stage");
    const tableStage = $("tl-table-stage");
    const inspector = $("tl-inspector");
    const tableWorkspace = $("tl-table-workspace");
    if (graphStage) graphStage.classList.toggle("hidden", tState.mode !== "graph");
    if (tableStage) tableStage.classList.toggle("hidden", tState.mode !== "table");
    if (inspector) {
      if (tState.mode === "graph" && graphStage) {
        inspector.classList.add("arch-detail-overlay");
        graphStage.appendChild(inspector);
      } else if (tableWorkspace) {
        inspector.classList.remove("arch-detail-overlay");
        tableWorkspace.appendChild(inspector);
      }
    }
    if (tState.mode === "graph" && tState.graphCtrl) {
      loadGraph();
    }
  }

  async function loadGraph() {
    if (!tState.projectId || !tState.graphCtrl) return;
    const params = new URLSearchParams({ limit: "500", offset: "0", sort: tState.sort });
    if (tState.category) params.set("category", tState.category);
    if (tState.severity) params.set("severity", tState.severity);
    if (tState.origin) params.set("origin", tState.origin);
    if (tState.dateFrom) params.set("date_from", tState.dateFrom);
    if (tState.dateTo) params.set("date_to", tState.dateTo);
    if (tState.query) params.set("query", tState.query);
    if (tState.entityFilter) {
      params.set("entity_type", tState.entityFilter.entity_type);
      params.set("entity_id", tState.entityFilter.entity_id);
    }
    try {
      tState.graphCtrl.showBanner(null);
      const res = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${tState.projectId}/timeline?${params.toString()}`
      );
      const items = res.items || [];
      const nodes = items.map((ev, idx) => {
        const eid = String(ev.event_id || ev.id || `ev_${idx}`);
        const rawTitle = ev.title || ev.event_type || "Event";
        let shortTime = "";
        if (ev.timestamp) {
          const d = new Date(ev.timestamp);
          if (!Number.isNaN(d.getTime())) {
            shortTime = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
          }
        }
        return {
          id: eid,
          rawId: eid,
          title: rawTitle,
          label: shortTime ? `${shortTime} · ${rawTitle}` : rawTitle,
          category: ev.category || "synchronization",
          timestamp: ev.timestamp,
          severity: ev.severity || "info",
          origin: ev.provenance_origin || ev.origin || "",
          entity_type: ev.entity_type || "",
          entity_id: ev.entity_id || "",
          summary: ev.description || ev.summary || "",
          degree: 0,
        };
      });
      // Connect events that share the same non-empty entity_type + entity_id in chronological order
      const byEntity = new Map();
      const sorted = [...nodes].sort((a, b) => Date.parse(a.timestamp || 0) - Date.parse(b.timestamp || 0));
      for (const n of sorted) {
        if (!n.entity_type || !n.entity_id) continue;
        const k = `${n.entity_type}:${n.entity_id}`;
        if (!byEntity.has(k)) byEntity.set(k, []);
        byEntity.get(k).push(n.id);
      }
      const edges = [];
      const deg = new Map();
      for (const seq of byEntity.values()) {
        for (let i = 0; i < seq.length - 1; i++) {
          edges.push({ source: seq[i], target: seq[i + 1], relation_type: "entity_sequence" });
          deg.set(seq[i], (deg.get(seq[i]) || 0) + 1);
          deg.set(seq[i + 1], (deg.get(seq[i + 1]) || 0) + 1);
        }
      }
      for (const n of nodes) n.degree = deg.get(n.id) || 0;
      tState.graphCtrl.setData(nodes, edges, `${nodes.length} events · ${edges.length} entity links`);
      if (tState.selectedId) tState.graphCtrl.selectId(tState.selectedId);
    } catch (err) {
      tState.graphCtrl.showBanner(`Failed to load timeline graph: ${err.message}`, true);
    }
  }

  async function loadAll() {
    if (!tState.projectId) return;
    renderCategoryPills();
    setStateBanner("Loading timeline...");
    try {
      const stats = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${tState.projectId}/timeline/statistics`
      );
      renderStats(stats);
      await loadList();
      if (tState.mode === "graph") {
        await loadGraph();
      }
    } catch (err) {
      setStateBanner(`Failed to load timeline: ${err.message}`, true);
    }
  }

  function bindEvents() {
    if (tState.initialized) return;
    tState.initialized = true;

    if (window.GraphShared) {
      tState.modeToggle = window.GraphShared.createModeToggle({
        viewKey: "timeline",
        container: $("tl-mode-toggle"),
        onChange: (mode) => applyPresentationMode(mode),
      });
      tState.mode = tState.modeToggle.getMode();
      tState.graphCtrl = window.GraphShared.createGraphController({
        canvasId: "tl-canvas",
        tooltipId: "tl-tooltip",
        emptyId: "tl-empty",
        bannerId: "tl-banner",
        statsId: "tl-graph-stats",
        zoomInId: "tl-zoom-in",
        zoomOutId: "tl-zoom-out",
        fitId: "tl-btn-fit",
        resetId: "tl-btn-reset",
        searchInputId: "tl-graph-search",
        layout: "chronological",
        chronologicalConfig: {
          getTimestamp: (n) => n.timestamp,
          getLane: (n) => n.category || "synchronization",
          laneOrder: ["decisions", "knowledge", "files", "sessions", "tasks", "agents", "warnings", "dependencies", "synchronization"],
        },
        nodeColor: (n) => TL_CAT_COLORS[n.category] || "#94A3B8",
        nodeBadge: (n) => {
          if (n.severity === "high" || n.severity === "warning") return { dotColor: "#EAB308" };
          return null;
        },
        edgeStyle: (e, isActive, isDimmed) => ({
          color: isActive ? "rgba(0, 213, 242, 0.85)" : isDimmed ? "rgba(148, 163, 184, 0.06)" : "rgba(0, 213, 242, 0.28)",
          width: isActive ? 1.8 : 1.0,
          directed: true,
        }),
        searchText: (n) => `${n.title} ${n.category} ${n.summary} ${n.entity_type} ${n.entity_id}`,
        tooltipLines: (n) => ({
          title: n.title,
          subtitle: `${n.category} • ${fmtDate(n.timestamp)} • ${n.origin || ""}`,
        }),
        onSelect: (n) => openDetail(n.id),
        onClearSelection: () => {
          tState.selectedId = null;
          $("tl-inspector")?.classList.add("hidden");
        },
        onReset: () => {
          tState.selectedId = null;
          tState.category = "";
          tState.query = "";
          tState.entityFilter = null;
          if ($("tl-graph-search")) $("tl-graph-search").value = "";
          if ($("tl-search-input")) $("tl-search-input").value = "";
          if ($("tl-graph-cat")) $("tl-graph-cat").value = "";
          $("tl-inspector")?.classList.add("hidden");
          renderCategoryPills();
          loadList();
          loadGraph();
        },
      });
    }

    $("tl-graph-search")?.addEventListener("input", (e) => {
      tState.query = e.target.value.trim();
      if ($("tl-search-input")) $("tl-search-input").value = e.target.value;
      clearTimeout(tState.debounceTimer);
      tState.debounceTimer = setTimeout(() => {
        tState.offset = 0;
        loadList();
      }, 220);
    });
    $("tl-graph-cat")?.addEventListener("change", (e) => {
      tState.category = e.target.value;
      tState.offset = 0;
      renderCategoryPills();
      loadList();
      loadGraph();
    });

    $("tl-search-input").addEventListener("input", (e) => {
      tState.query = e.target.value.trim();
      if ($("tl-graph-search")) $("tl-graph-search").value = e.target.value;
      tState.graphCtrl?.setSearchTerm(tState.query);
      clearTimeout(tState.debounceTimer);
      tState.debounceTimer = setTimeout(() => {
        tState.offset = 0;
        loadList();
        if (tState.mode === "graph") loadGraph();
      }, 220);
    });
    $("tl-severity-filter").addEventListener("change", (e) => {
      tState.severity = e.target.value;
      tState.offset = 0;
      loadList();
      if (tState.mode === "graph") loadGraph();
    });
    $("tl-origin-filter").addEventListener("change", (e) => {
      tState.origin = e.target.value;
      tState.offset = 0;
      loadList();
      if (tState.mode === "graph") loadGraph();
    });
    $("tl-date-from").addEventListener("change", (e) => {
      tState.dateFrom = e.target.value;
      tState.offset = 0;
      loadList();
      if (tState.mode === "graph") loadGraph();
    });
    $("tl-date-to").addEventListener("change", (e) => {
      tState.dateTo = e.target.value;
      tState.offset = 0;
      loadList();
      if (tState.mode === "graph") loadGraph();
    });
    $("tl-sort-select").addEventListener("change", (e) => {
      tState.sort = e.target.value;
      tState.offset = 0;
      loadList();
    });
    $("tl-btn-clear-entity").addEventListener("click", () => {
      tState.entityFilter = null;
      tState.offset = 0;
      $("tl-btn-clear-entity").classList.add("hidden");
      loadList();
      if (tState.mode === "graph") loadGraph();
    });
    $("tl-prev-page").addEventListener("click", () => {
      tState.offset = Math.max(0, tState.offset - tState.limit);
      loadList();
    });
    $("tl-next-page").addEventListener("click", () => {
      tState.offset += tState.limit;
      loadList();
    });
    $("tl-det-close").addEventListener("click", () => {
      tState.selectedId = null;
      tState.graphCtrl?.selectId(null);
      $("tl-inspector").classList.add("hidden");
    });
  }

  return {
    open(projectId) {
      bindEvents();
      tState.projectId = projectId;
      tState.offset = 0;
      tState.selectedId = null;
      tState.entityFilter = null;
      $("tl-btn-clear-entity")?.classList.add("hidden");
      $("tl-inspector").classList.add("hidden");
      applyPresentationMode(tState.mode);
      return loadAll();
    },
    clear() {
      tState.selectedId = null;
      tState.offset = 0;
      tState.entityFilter = null;
      tState.graphCtrl?.clear();
      $("tl-inspector")?.classList.add("hidden");
      const s = $("tl-stream");
      if (s) while (s.firstChild) s.removeChild(s.firstChild);
    },
  };
})();
