"use strict";

const state = {
  projects: [],
  activeProjectId: null,
  activeView: "overview",
  activityOffset: 0,
  activityLimit: 15,
};

const el = (id) => document.getElementById(id);

function clearChildren(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function showError(msg) {
  const b = el("banner-error");
  if (!msg) {
    b.classList.add("hidden");
    b.textContent = "";
    return;
  }
  b.textContent = msg;
  b.classList.remove("hidden");
}

function showInfo(msg) {
  const b = el("banner-info");
  if (!msg) {
    b.classList.add("hidden");
    b.textContent = "";
    return;
  }
  b.textContent = msg;
  b.classList.remove("hidden");
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
  }
  return data;
}

window.DashboardApi = { apiJson };

function formatTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function applyStatusPill(node, status, labelOverride = null) {
  node.className = "status-pill";
  node.textContent = labelOverride || status;
  const s = String(status).toLowerCase();
  if (s === "synced" || s === "healthy" || s === "running" || s === "idle") {
    node.classList.add("status-ok");
  } else if (s === "pending" || s === "attention_needed") {
    node.classList.add("status-warn");
  } else if (s === "stopped") {
    node.classList.add("status-muted");
  } else if (s === "active") {
    node.classList.add("status-info");
  } else {
    node.classList.add("status-err");
  }
}

function makeCopyButton(valueToCopy) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn-copy";
  btn.textContent = "Copy";
  btn.title = `Copy: ${valueToCopy}`;
  btn.addEventListener("click", async () => {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(valueToCopy);
      }
      btn.textContent = "Copied";
      setTimeout(() => {
        btn.textContent = "Copy";
      }, 1400);
    } catch {
      btn.textContent = "Failed";
      setTimeout(() => {
        btn.textContent = "Copy";
      }, 1400);
    }
  });
  return btn;
}

function makeSvgIcon(pathD, cls = "ui-icon") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.4");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", pathD);
  svg.appendChild(p);
  return svg;
}

const LANG_COLORS = [
  "#00D5F2",
  "#7DD3FC",
  "#818CF8",
  "#A855F7",
  "#6366F1",
  "#64748B",
  "#22C55E",
];

function renderSummary(ov) {
  el("header-project-name").textContent = ov.name;
  el("header-project-name").title = ov.name;
  el("header-project-id").textContent = ov.project_id.slice(0, 8);
  el("header-project-id").title = ov.project_id;
  applyStatusPill(el("header-sync-pill"), ov.sync_status);
  el("header-last-sync").textContent = `Last sync: ${formatTime(ov.last_sync)}`;
  el("summary-type").textContent = ov.project_type;
  const inlineStats = el("header-inline-stats");
  if (inlineStats && ov.statistics) {
    inlineStats.textContent = `${ov.statistics.indexed_files} files · ${ov.statistics.total_memories} knowledge`;
  }

  el("ov-hero-name").textContent = ov.name;
  el("ov-hero-path").textContent = ov.root_path;
  el("ov-hero-path").title = ov.root_path;
  const pathCopySlot = el("ov-hero-path-copy-slot");
  if (pathCopySlot) {
    clearChildren(pathCopySlot);
    const copyBtn = makeCopyButton(ov.root_path);
    copyBtn.className = "ov-copy-icon";
    copyBtn.textContent = "";
    copyBtn.appendChild(makeSvgIcon("M5.5 5.5h7v8h-7zM3.5 10.5h-1v-8h7v1", "ui-icon"));
    pathCopySlot.appendChild(copyBtn);
  }

  const tagList = el("ov-hero-langs");
  clearChildren(tagList);
  if (ov.detected_languages.length) {
    for (const lang of ov.detected_languages) {
      const tag = document.createElement("span");
      tag.className = "lang-tag";
      tag.textContent = lang;
      tagList.appendChild(tag);
    }
  } else {
    const none = document.createElement("span");
    none.className = "meta-text";
    none.textContent = "None detected";
    tagList.appendChild(none);
  }

  const grid = el("project-summary-grid");
  clearChildren(grid);

  const fields = [
    {
      label: "Project ID",
      value: ov.project_id,
      copy: true,
      icon: "M8 7.5a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4ZM3.5 13.5a4.5 4.5 0 0 1 9 0",
    },
    {
      label: "Created",
      value: formatTime(ov.created_at),
      copy: false,
      icon: "M2.5 4.5h11v9h-11zM5 2.5v3M11 2.5v3M2.5 7h11",
    },
    {
      label: "Last Sync",
      value: formatTime(ov.last_sync),
      copy: false,
      icon: "M13 6.5A5.2 5.2 0 0 0 3.5 5M3 9.5a5.2 5.2 0 0 0 9.5 1.5M13 3v3.5H9.5M3 13V9.5h3.5",
    },
  ];

  for (const f of fields) {
    const row = document.createElement("div");
    row.className = "ov-meta-row";
    const lbl = document.createElement("span");
    lbl.className = "ov-meta-label";
    lbl.append(makeSvgIcon(f.icon, "ui-icon ui-icon-muted"), document.createTextNode(f.label));
    const valWrap = document.createElement("div");
    valWrap.className = "ov-meta-val-wrap";
    const v = document.createElement("span");
    v.className = "ov-meta-val";
    v.textContent = f.value;
    v.title = f.value;
    valWrap.appendChild(v);
    if (f.copy) {
      const cb = makeCopyButton(f.value);
      cb.className = "ov-copy-icon";
      cb.textContent = "";
      cb.appendChild(makeSvgIcon("M5.5 5.5h7v8h-7zM3.5 10.5h-1v-8h7v1", "ui-icon"));
      valWrap.appendChild(cb);
    }
    row.append(lbl, valWrap);
    grid.appendChild(row);
  }
}

function renderStatistics(stats) {
  const grid = el("stats-grid");
  clearChildren(grid);
  const items = [
    {
      label: "Indexed Files",
      val: stats.indexed_files,
      color: "#14B8A6",
      icon: "M4 2.5h5.5L12.5 5.5v8H4v-11Z",
      arrow: true,
      view: "architecture",
    },
    {
      label: "Total Memories",
      val: stats.total_memories,
      color: "#00D5F2",
      icon: "M8 2.5 13.5 5.5 8 8.5 2.5 5.5 8 2.5ZM2.5 8.5 8 11.5l5.5-3M2.5 11.2 8 14.2l5.5-3",
      view: "knowledge",
    },
    {
      label: "Explicit Memories",
      val: stats.explicit_memories,
      color: "#0EA5E9",
      icon: "M4 2.5h8v11l-4-2.8-4 2.8v-11Z",
      view: "knowledge",
    },
    {
      label: "Extracted Knowledge",
      val: stats.extracted_knowledge,
      color: "#A855F7",
      icon: "M8 2.5a3.5 3.5 0 0 0-3.5 3.5c0 1.4.8 2.3 1.3 3.2v1.8h4.4V9.2c.5-.9 1.3-1.8 1.3-3.2A3.5 3.5 0 0 0 8 2.5ZM6.2 13.2h3.6",
      view: "knowledge",
    },
    {
      label: "Architecture",
      val: stats.architecture_entries,
      color: "#00D5F2",
      icon: "M8 3v3M8 6 4 10M8 6l4 4M4 10v3M12 10v3",
      view: "architecture",
    },
    {
      label: "Implementation",
      val: stats.implementation_entries,
      color: "#2DD4BF",
      icon: "M5.5 4.5 2.5 8l3 3.5M10.5 4.5l3 3.5-3 3.5M9 3.5 7 12.5",
      view: "knowledge",
    },
    {
      label: "Constraints",
      val: stats.constraints,
      color: "#EAB308",
      icon: "M8 2.5 14 13H2L8 2.5ZM8 6.5v3M8 11.2h.01",
      view: "consistency",
    },
    {
      label: "Decisions",
      val: stats.decisions,
      color: "#F43F5E",
      icon: "M4.5 3v10M11.5 5.5v4a2 2 0 0 1-2 2h-5",
      view: "decisions",
    },
    {
      label: "Dependencies",
      val: stats.dependencies,
      color: "#94A3B8",
      icon: "M8 2 13.5 5v6L8 14l-5.5-3V5L8 2ZM8 8v6M2.5 5 8 8l5.5-3",
      view: "architecture",
    },
  ];
  for (const item of items) {
    const box = document.createElement("button");
    box.type = "button";
    box.className = "ov-kpi-card";
    box.title = `Open ${item.view}`;
    box.addEventListener("click", () => switchView(item.view));

    const iconWrap = document.createElement("div");
    iconWrap.className = "ov-kpi-icon";
    iconWrap.style.color = item.color;
    iconWrap.appendChild(makeSvgIcon(item.icon, "ui-icon"));

    const body = document.createElement("div");
    body.className = "ov-kpi-body";
    const valRow = document.createElement("div");
    valRow.className = "ov-kpi-val-row";
    const v = document.createElement("span");
    v.className = "ov-kpi-value";
    v.textContent = item.val === null || item.val === undefined ? "—" : String(item.val);
    valRow.appendChild(v);
    if (item.arrow) {
      const arr = document.createElement("span");
      arr.className = "ov-kpi-arrow";
      arr.textContent = "→";
      valRow.appendChild(arr);
    }
    const l = document.createElement("div");
    l.className = "ov-kpi-label";
    l.textContent = item.label;
    body.append(valRow, l);

    box.append(iconWrap, body);
    grid.appendChild(box);
  }
}

function renderKnowledgeBars(categories, totalCount) {
  const root = el("knowledge-bars");
  clearChildren(root);
  if (!categories.length) {
    const empty = document.createElement("div");
    empty.className = "compact-empty";
    empty.textContent = "No knowledge entries indexed yet.";
    root.appendChild(empty);
    return;
  }
  const denom = Math.max(1, totalCount);
  for (const item of categories) {
    const count = Number(item.count || 0);
    const pct = item.percentage !== undefined ? item.percentage : Math.round((count / denom) * 1000) / 10;
    const row = document.createElement("div");
    row.className = "ov-kbar-row";
    row.title = `${item.category}: ${count} (${pct}%)`;

    const name = document.createElement("span");
    name.className = "ov-kbar-label";
    name.textContent = item.category.charAt(0).toUpperCase() + item.category.slice(1);

    const track = document.createElement("div");
    track.className = "ov-kbar-track";
    const fill = document.createElement("div");
    fill.className = count === 0 ? "ov-kbar-fill is-zero" : "ov-kbar-fill";
    if (count > 0) {
      fill.style.width = `${Math.min(100, pct)}%`;
      fill.style.minWidth = "6px";
    }
    track.appendChild(fill);

    const cnt = document.createElement("span");
    cnt.className = "ov-kbar-count";
    cnt.textContent = `${count} (${pct}%)`;

    row.append(name, track, cnt);
    root.appendChild(row);
  }
}

function renderLanguageDistribution(languages, totalFiles) {
  const donutRoot = el("language-donut");
  const legendRoot = el("language-bars");
  clearChildren(donutRoot);
  clearChildren(legendRoot);

  if (!languages.length) {
    const empty = document.createElement("div");
    empty.className = "compact-empty";
    empty.textContent = "No indexed files available.";
    legendRoot.appendChild(empty);
    return;
  }

  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 140 140");
  svg.setAttribute("class", "ov-donut-svg");

  const r = 52;
  const circ = 2 * Math.PI * r;
  const denom = Math.max(1, totalFiles || languages.reduce((acc, l) => acc + (l.count || 0), 0));

  const bgCircle = document.createElementNS(ns, "circle");
  bgCircle.setAttribute("cx", "70");
  bgCircle.setAttribute("cy", "70");
  bgCircle.setAttribute("r", String(r));
  bgCircle.setAttribute("fill", "none");
  bgCircle.setAttribute("stroke", "#1E2530");
  bgCircle.setAttribute("stroke-width", "16");
  svg.appendChild(bgCircle);

  let offset = 0;
  languages.forEach((item, idx) => {
    const pct = Math.max(0, (item.count || 0) / denom);
    if (pct <= 0) return;
    const segLen = pct * circ;
    const color = LANG_COLORS[idx % LANG_COLORS.length];
    const seg = document.createElementNS(ns, "circle");
    seg.setAttribute("cx", "70");
    seg.setAttribute("cy", "70");
    seg.setAttribute("r", String(r));
    seg.setAttribute("fill", "none");
    seg.setAttribute("stroke", color);
    seg.setAttribute("stroke-width", "16");
    seg.setAttribute("stroke-dasharray", `${segLen} ${circ - segLen}`);
    seg.setAttribute("stroke-dashoffset", String(-offset));
    seg.setAttribute("transform", "rotate(-90 70 70)");
    svg.appendChild(seg);
    offset += segLen;
  });

  const center = document.createElement("div");
  center.className = "ov-donut-center";
  const num = document.createElement("div");
  num.className = "ov-donut-num";
  num.textContent = String(totalFiles);
  const sub = document.createElement("div");
  sub.className = "ov-donut-sub";
  sub.textContent = "Files";
  center.append(num, sub);

  donutRoot.append(svg, center);

  languages.forEach((item, idx) => {
    const color = LANG_COLORS[idx % LANG_COLORS.length];
    const pct = item.percentage !== undefined ? item.percentage : Math.round(((item.count || 0) / denom) * 1000) / 10;
    const row = document.createElement("div");
    row.className = "ov-lang-row";

    const left = document.createElement("div");
    left.className = "ov-lang-name";
    const dot = document.createElement("span");
    dot.className = "ov-lang-dot";
    dot.style.background = color;
    const label = document.createElement("span");
    label.textContent = item.language;
    left.append(dot, label);

    const right = document.createElement("span");
    right.className = "ov-lang-count";
    right.textContent = `${item.count} (${pct}%)`;

    row.append(left, right);
    legendRoot.appendChild(row);
  });
}

function renderKnowledgeSummary(know) {
  const row = el("knowledge-summary-row");
  clearChildren(row);
  const pills = [
    `Explicit: ${know.explicit_memories}`,
    `Extracted: ${know.extracted_knowledge}`,
  ];
  for (const text of pills) {
    const p = document.createElement("span");
    p.className = "mono-pill";
    p.textContent = text;
    row.appendChild(p);
  }
}

function renderIndexing(idx) {
  const root = el("indexing-details");
  clearChildren(root);

  const currentIndexingState =
    idx.failed_indexing_jobs > 0
      ? "failed"
      : idx.pending_dirty_files > 0
        ? "pending"
        : idx.indexing_status === "unavailable"
          ? "unavailable"
          : "idle";

  const cards = [
    {
      label: "Last Synchronization",
      value: idx.indexing_status,
      icon: "M2.5 4.5h11v9h-11zM5 2.5v3M11 2.5v3M2.5 7h11",
    },
    {
      label: "Current Indexing",
      value: currentIndexingState,
      icon: "M5 3.5 12 8l-7 4.5v-9Z",
    },
    {
      label: "Filesystem Watcher",
      value: idx.watcher_running ? "running" : "stopped",
      icon: "M1.5 8s2.5-4 6.5-4 6.5 4 6.5 4-2.5 4-6.5 4-6.5-4-6.5-4ZM8 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z",
    },
    {
      label: "Sync Worker",
      value: idx.worker_running ? "running" : "stopped",
      icon: "M8 5.8a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4ZM8 1.8v1.5M8 12.7v1.5M2.2 8h1.5M12.3 8h1.5",
    },
  ];

  const cardGrid = document.createElement("div");
  cardGrid.className = "ov-sync-cards";
  for (const c of cards) {
    const box = document.createElement("div");
    box.className = "ov-sync-card";
    const ic = document.createElement("div");
    ic.className = "ov-sync-card-icon";
    ic.appendChild(makeSvgIcon(c.icon, "ui-icon"));
    const body = document.createElement("div");
    body.className = "ov-sync-card-body";
    const l = document.createElement("span");
    l.className = "ov-sync-card-label";
    l.textContent = c.label;
    const p = document.createElement("span");
    applyStatusPill(p, c.value, c.value.charAt(0).toUpperCase() + c.value.slice(1));
    p.style.alignSelf = "flex-start";
    body.append(l, p);
    box.append(ic, body);
    cardGrid.appendChild(box);
  }

  const metrics = [
    { label: "Indexed Files", value: String(idx.indexed_files), icon: "M4 2.5h5.5L12.5 5.5v8H4v-11Z" },
    { label: "Pending Dirty Files", value: String(idx.pending_dirty_files), icon: "M13 6.5A5.2 5.2 0 0 0 3.5 5M3 9.5a5.2 5.2 0 0 0 9.5 1.5" },
    { label: "Failed Jobs", value: String(idx.failed_indexing_jobs), icon: "M4.5 4.5 11.5 11.5M11.5 4.5l-7 7" },
    { label: "Last Sync Time", value: formatTime(idx.last_sync), icon: "M8 3.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9ZM8 5.5v2.7l1.8 1.1" },
  ];

  const footerGrid = document.createElement("div");
  footerGrid.className = "ov-sync-metrics";
  for (const m of metrics) {
    const cell = document.createElement("div");
    cell.className = "ov-sync-metric";
    const ic = document.createElement("div");
    ic.className = "ov-sync-metric-icon";
    ic.appendChild(makeSvgIcon(m.icon, "ui-icon ui-icon-muted"));
    const textWrap = document.createElement("div");
    textWrap.className = "ov-sync-metric-text";
    const v = document.createElement("div");
    v.className = "ov-sync-metric-val";
    v.textContent = m.value;
    v.title = m.value;
    const l = document.createElement("div");
    l.className = "ov-sync-metric-label";
    l.textContent = m.label;
    textWrap.append(v, l);
    cell.append(ic, textWrap);
    footerGrid.appendChild(cell);
  }

  root.append(cardGrid, footerGrid);
}

function renderHealth(health) {
  const badge = el("health-badge");
  const statusText = String(health.health_status || "healthy").toUpperCase();
  applyStatusPill(badge, health.health_status, statusText);
  const ring = el("ov-health-ring");
  if (ring) {
    ring.classList.remove("is-ok", "is-warn", "is-err");
    if (health.health_status === "healthy" || health.health_status === "ok") {
      ring.classList.add("is-ok");
    } else if (health.health_status === "warning" || health.health_status === "degraded") {
      ring.classList.add("is-warn");
    } else {
      ring.classList.add("is-err");
    }
  }
  const summary = el("ov-health-summary");
  const list = el("health-warnings");
  clearChildren(list);
  if (!health.warnings.length) {
    if (summary) summary.textContent = "No consistency warnings detected.";
    list.classList.add("hidden");
    return;
  }
  if (summary) summary.textContent = `${health.warnings.length} consistency warning(s) detected.`;
  list.classList.remove("hidden");
  for (const w of health.warnings.slice(0, 3)) {
    const item = document.createElement("div");
    item.className = "warning-item";
    const title = document.createElement("div");
    title.textContent = `[${w.severity.toUpperCase()}] ${w.warning_type}: ${w.description}`;
    item.appendChild(title);
    list.appendChild(item);
  }
}

function renderActivity(events, append) {
  const list = el("activity-list");
  if (!append) clearChildren(list);
  if (!append && !events.length) {
    const empty = document.createElement("div");
    empty.className = "compact-empty";
    empty.textContent = "No recent activity recorded for this project.";
    list.appendChild(empty);
    el("activity-count").textContent = "0 events";
    return;
  }
  const activityIcons = [
    "M13 6.5A5.2 5.2 0 0 0 3.5 5M3 9.5a5.2 5.2 0 0 0 9.5 1.5",
    "M3.5 5a4.5 2 0 1 0 9 0 4.5 2 0 1 0-9 0ZM3.5 5v6c0 1.1 2 2 4.5 2s4.5-.9 4.5-2V5",
    "M2 4.5A1.5 1.5 0 0 1 3.5 3H6l1.2 1.4h5.3A1.5 1.5 0 0 1 14 5.9v6.6a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 12.5v-8Z",
  ];
  events.forEach((ev, idx) => {
    const row = document.createElement("div");
    row.className = "ov-timeline-item";

    const rail = document.createElement("div");
    rail.className = "ov-timeline-rail";
    const dot = document.createElement("span");
    dot.className = "ov-timeline-dot";
    rail.appendChild(dot);

    const badge = document.createElement("div");
    badge.className = "ov-timeline-icon";
    badge.appendChild(makeSvgIcon(activityIcons[idx % activityIcons.length], "ui-icon"));

    const copy = document.createElement("div");
    copy.className = "ov-timeline-copy";
    const title = document.createElement("div");
    title.className = "ov-timeline-title";
    title.textContent = ev.title || ev.event_type;
    title.title = ev.title || ev.event_type;
    const desc = document.createElement("div");
    desc.className = "ov-timeline-desc";
    desc.textContent = ev.summary || ev.description || ev.event_type;
    copy.append(title, desc);

    const ts = document.createElement("span");
    ts.className = "ov-timeline-ts";
    ts.textContent = formatTime(ev.created_at);

    row.append(rail, badge, copy, ts);
    list.appendChild(row);
  });
  el("activity-count").textContent = `${list.children.length} shown`;
}

let _lastOverviewKnowledge = null;
let _knowledgeDistMode = "extracted";

async function loadProjectOverview(projectId) {
  showError(null);
  state.activeProjectId = projectId;
  state.activityOffset = 0;

  clearChildren(el("activity-list"));
  clearChildren(el("health-warnings"));

  const [overview, activity] = await Promise.all([
    apiJson(`/api/dashboard/projects/${projectId}/overview`),
    apiJson(`/api/dashboard/projects/${projectId}/activity?limit=${state.activityLimit}&offset=0`),
  ]);

  el("empty-state").classList.add("hidden");
  el("overview-grid").classList.toggle("hidden", state.activeView !== "overview");

  renderSummary(overview);
  renderStatistics(overview.statistics);
  el("lang-total").textContent = `${overview.statistics.indexed_files} files`;
  renderLanguageDistribution(overview.languages, overview.statistics.indexed_files);
  el("know-total").textContent = `${overview.knowledge_distribution.total_memories} entries`;
  renderKnowledgeSummary(overview.knowledge_distribution);
  _lastOverviewKnowledge = overview.knowledge_distribution;
  renderKnowledgeBars(
    overview.knowledge_distribution.categories,
    _knowledgeDistMode === "extracted"
      ? overview.knowledge_distribution.extracted_knowledge || overview.knowledge_distribution.total_memories
      : overview.knowledge_distribution.total_memories
  );
  renderIndexing(overview.indexing);
  renderHealth(overview.health);
  renderActivity(activity.events, false);
  el("activity-footer").classList.toggle("hidden", !activity.has_more);
  loadOverviewMiniGraph(projectId);
}

let _ovMiniGraph = null;
async function loadOverviewMiniGraph(projectId) {
  if (!window.GraphShared || !el("ov-mini-canvas")) return;
  if (!_ovMiniGraph) {
    _ovMiniGraph = window.GraphShared.createGraphController({
      canvasId: "ov-mini-canvas",
      tooltipId: "ov-mini-tooltip",
      emptyId: "ov-mini-empty",
      statsId: "ov-graph-stats",
      layout: "force",
      nodeColor: (n) => {
        const map = { Architecture: "#00D5F2", Implementation: "#38BDF8", Constraints: "#EAB308", Decisions: "#F43F5E", Dependencies: "#A855F7", Errors: "#EF4444" };
        return map[n.category] || "#22C55E";
      },
      tooltipLines: (n) => ({ title: n.title || n.label, subtitle: `${n.category || "Knowledge"} • ${n.degree || 0} link(s)` }),
      onSelect: () => switchView("knowledge"),
    });
    el("ov-btn-open-know")?.addEventListener("click", () => switchView("knowledge"));
    el("ov-btn-open-arch")?.addEventListener("click", () => switchView("architecture"));
  }
  try {
    const g = await apiJson(`/api/dashboard/projects/${projectId}/knowledge/graph`);
    _ovMiniGraph.setData((g.nodes || []).slice(0, 120), g.edges || [], `${(g.nodes || []).length} nodes · ${(g.edges || []).length} edges`);
  } catch {
    _ovMiniGraph.clear();
  }
}

async function loadSystemAndProjects() {
  try {
    const [sys, projResp] = await Promise.all([
      apiJson("/api/dashboard/system/status"),
      apiJson("/api/dashboard/projects"),
    ]);
    el("system-status-text").textContent = "DB OK";
    el("system-status-bar").title = `${sys.registered_projects} project(s)`;
    state.projects = projResp.projects;

    const select = el("project-select");
    clearChildren(select);
    if (!state.projects.length) {
      el("overview-grid").classList.add("hidden");
      el("empty-state").classList.remove("hidden");
      el("project-select-meta").textContent = "No projects registered";
      return;
    }

    for (const p of state.projects) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = `${p.name} (${p.sync_status})`;
      select.appendChild(opt);
    }

    const initial = state.projects.find((p) => p.id === state.activeProjectId) || state.projects[0];
    select.value = initial.id;
    el("project-select-meta").textContent = `ID: ${initial.id.slice(0, 8)} • ${initial.indexed_files} files`;
    await loadProjectOverview(initial.id);
  } catch (err) {
    showError(`Failed to load dashboard: ${err.message}`);
  }
}

function switchView(view, pushHistory = true) {
  const target =
    view === "architecture"
      ? "architecture"
      : view === "knowledge"
        ? "knowledge"
        : view === "decisions"
          ? "decisions"
          : view === "timeline"
            ? "timeline"
            : view === "agents"
              ? "agents"
              : view === "consistency"
                ? "consistency"
                : view === "analytics"
                  ? "analytics"
                  : view === "system"
                    ? "system"
                    : "overview";
  state.activeView = target;

  const navOverview = el("nav-overview");
  const navArch = el("nav-architecture");
  const navKnow = el("nav-knowledge");
  const navDec = el("nav-decisions");
  const navTl = el("nav-timeline");
  const navAg = el("nav-agents");
  const navCon = el("nav-consistency");
  const navAn = el("nav-analytics");
  const navSys = el("nav-system");
  const overviewGrid = el("overview-grid");
  const archView = el("architecture-view");
  const knowView = el("knowledge-view");
  const decView = el("decisions-view");
  const tlView = el("timeline-view");
  const agView = el("agents-view");
  const conView = el("consistency-view");
  const anView = el("analytics-view");
  const sysView = el("system-view");

  if (navOverview) navOverview.classList.toggle("active", target === "overview");
  if (navArch) navArch.classList.toggle("active", target === "architecture");
  if (navKnow) navKnow.classList.toggle("active", target === "knowledge");
  if (navDec) navDec.classList.toggle("active", target === "decisions");
  if (navTl) navTl.classList.toggle("active", target === "timeline");
  if (navAg) navAg.classList.toggle("active", target === "agents");
  if (navCon) navCon.classList.toggle("active", target === "consistency");
  if (navAn) navAn.classList.toggle("active", target === "analytics");
  if (navSys) navSys.classList.toggle("active", target === "system");
  if (overviewGrid) overviewGrid.classList.toggle("hidden", target !== "overview");
  if (archView) archView.classList.toggle("hidden", target !== "architecture");
  if (knowView) knowView.classList.toggle("hidden", target !== "knowledge");
  if (decView) decView.classList.toggle("hidden", target !== "decisions");
  if (tlView) tlView.classList.toggle("hidden", target !== "timeline");
  if (agView) agView.classList.toggle("hidden", target !== "agents");
  if (conView) conView.classList.toggle("hidden", target !== "consistency");
  if (anView) anView.classList.toggle("hidden", target !== "analytics");
  if (sysView) sysView.classList.toggle("hidden", target !== "system");

  if (pushHistory && window.history && window.history.pushState) {
    const url = new URL(window.location.href);
    url.searchParams.set("view", target);
    window.history.pushState({ view: target }, "", url.toString());
  }

  if (target === "architecture" && state.activeProjectId && window.ArchitectureExplorer) {
    window.ArchitectureExplorer.open(state.activeProjectId);
  } else if (target === "knowledge" && state.activeProjectId && window.KnowledgeExplorer) {
    window.KnowledgeExplorer.open(state.activeProjectId);
  } else if (target === "decisions" && state.activeProjectId && window.DecisionsExplorer) {
    window.DecisionsExplorer.open(state.activeProjectId);
  } else if (target === "timeline" && state.activeProjectId && window.TimelineExplorer) {
    window.TimelineExplorer.open(state.activeProjectId);
  } else if (target === "agents" && state.activeProjectId && window.AgentsExplorer) {
    window.AgentsExplorer.open(state.activeProjectId);
  } else if (target === "consistency" && state.activeProjectId && window.ConsistencyExplorer) {
    window.ConsistencyExplorer.open(state.activeProjectId);
  } else if (target === "analytics" && state.activeProjectId && window.SearchAnalyticsObservatory) {
    window.SearchAnalyticsObservatory.open(state.activeProjectId);
  } else if (target === "system" && window.SystemSettingsConsole) {
    window.SystemSettingsConsole.open();
  }
}

window.switchDashboardView = switchView;

el("nav-overview")?.addEventListener("click", () => switchView("overview"));
el("nav-architecture")?.addEventListener("click", () => switchView("architecture"));
el("nav-knowledge")?.addEventListener("click", () => switchView("knowledge"));
el("nav-decisions")?.addEventListener("click", () => switchView("decisions"));
el("nav-timeline")?.addEventListener("click", () => switchView("timeline"));
el("nav-agents")?.addEventListener("click", () => switchView("agents"));
el("nav-consistency")?.addEventListener("click", () => switchView("consistency"));
el("nav-analytics")?.addEventListener("click", () => switchView("analytics"));
el("nav-system")?.addEventListener("click", () => switchView("system"));
el("btn-quick-settings")?.addEventListener("click", () => switchView("system"));
el("btn-view-timeline")?.addEventListener("click", () => switchView("timeline"));
el("know-mode-extracted")?.addEventListener("click", () => {
  _knowledgeDistMode = "extracted";
  el("know-mode-extracted")?.classList.add("active");
  el("know-mode-total")?.classList.remove("active");
  if (_lastOverviewKnowledge) {
    renderKnowledgeBars(
      _lastOverviewKnowledge.categories,
      _lastOverviewKnowledge.extracted_knowledge || _lastOverviewKnowledge.total_memories
    );
  }
});
el("know-mode-total")?.addEventListener("click", () => {
  _knowledgeDistMode = "total";
  el("know-mode-total")?.classList.add("active");
  el("know-mode-extracted")?.classList.remove("active");
  if (_lastOverviewKnowledge) {
    renderKnowledgeBars(_lastOverviewKnowledge.categories, _lastOverviewKnowledge.total_memories);
  }
});
window.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    el("global-search-input")?.focus();
  }
});
el("global-search-input")?.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  const q = e.target.value.trim();
  if (!q) return;
  switchView("knowledge");
  const kIn = el("know-search-input");
  if (kIn) {
    kIn.value = q;
    kIn.dispatchEvent(new Event("input", { bubbles: true }));
  }
});

window.addEventListener("popstate", () => {
  const params = new URLSearchParams(window.location.search);
  switchView(params.get("view") || "overview", false);
});

el("project-select").addEventListener("change", async (e) => {
  const pid = e.target.value;
  const p = state.projects.find((item) => item.id === pid);
  if (p) el("project-select-meta").textContent = `ID: ${p.id.slice(0, 8)} • ${p.indexed_files} files`;
  if (window.ArchitectureExplorer) window.ArchitectureExplorer.clear();
  if (window.KnowledgeExplorer) window.KnowledgeExplorer.clear();
  if (window.DecisionsExplorer) window.DecisionsExplorer.clear();
  if (window.TimelineExplorer) window.TimelineExplorer.clear();
  if (window.AgentsExplorer) window.AgentsExplorer.clear();
  if (window.ConsistencyExplorer) window.ConsistencyExplorer.clear();
  if (window.SearchAnalyticsObservatory) window.SearchAnalyticsObservatory.clear();
  try {
    await loadProjectOverview(pid);
    if (state.activeView === "architecture" && window.ArchitectureExplorer) {
      await window.ArchitectureExplorer.open(pid);
    } else if (state.activeView === "knowledge" && window.KnowledgeExplorer) {
      await window.KnowledgeExplorer.open(pid);
    } else if (state.activeView === "decisions" && window.DecisionsExplorer) {
      await window.DecisionsExplorer.open(pid);
    } else if (state.activeView === "timeline" && window.TimelineExplorer) {
      await window.TimelineExplorer.open(pid);
    } else if (state.activeView === "agents" && window.AgentsExplorer) {
      await window.AgentsExplorer.open(pid);
    } else if (state.activeView === "consistency" && window.ConsistencyExplorer) {
      await window.ConsistencyExplorer.open(pid);
    } else if (state.activeView === "analytics" && window.SearchAnalyticsObservatory) {
      await window.SearchAnalyticsObservatory.open(pid);
    }
  } catch (err) {
    showError(`Failed to switch project: ${err.message}`);
  }
});

el("btn-refresh").addEventListener("click", async () => {
  if (state.activeProjectId) {
    await loadProjectOverview(state.activeProjectId);
    if (state.activeView === "architecture" && window.ArchitectureExplorer) {
      await window.ArchitectureExplorer.open(state.activeProjectId);
    } else if (state.activeView === "knowledge" && window.KnowledgeExplorer) {
      await window.KnowledgeExplorer.open(state.activeProjectId);
    } else if (state.activeView === "decisions" && window.DecisionsExplorer) {
      await window.DecisionsExplorer.open(state.activeProjectId);
    } else if (state.activeView === "timeline" && window.TimelineExplorer) {
      await window.TimelineExplorer.open(state.activeProjectId);
    } else if (state.activeView === "agents" && window.AgentsExplorer) {
      await window.AgentsExplorer.open(state.activeProjectId);
    } else if (state.activeView === "consistency" && window.ConsistencyExplorer) {
      await window.ConsistencyExplorer.open(state.activeProjectId);
    } else if (state.activeView === "analytics" && window.SearchAnalyticsObservatory) {
      await window.SearchAnalyticsObservatory.open(state.activeProjectId);
    }
  } else {
    await loadSystemAndProjects();
  }
});

el("btn-sync").addEventListener("click", async () => {
  if (!state.activeProjectId) return;
  const btn = el("btn-sync");
  btn.disabled = true;
  btn.textContent = "Syncing...";
  showError(null);
  showInfo(null);
  try {
    const res = await apiJson(`/api/dashboard/projects/${state.activeProjectId}/sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ verification_mode: "incremental" }),
    });
    showInfo(
      `Sync complete: ${res.changed_files.length} changed, ${res.unchanged_files.length} unchanged, ${res.removed_files.length} removed.`
    );
    await loadProjectOverview(state.activeProjectId);
    if (state.activeView === "architecture" && window.ArchitectureExplorer) {
      await window.ArchitectureExplorer.open(state.activeProjectId);
    } else if (state.activeView === "knowledge" && window.KnowledgeExplorer) {
      await window.KnowledgeExplorer.open(state.activeProjectId);
    } else if (state.activeView === "decisions" && window.DecisionsExplorer) {
      await window.DecisionsExplorer.open(state.activeProjectId);
    } else if (state.activeView === "timeline" && window.TimelineExplorer) {
      await window.TimelineExplorer.open(state.activeProjectId);
    } else if (state.activeView === "agents" && window.AgentsExplorer) {
      await window.AgentsExplorer.open(state.activeProjectId);
    } else if (state.activeView === "consistency" && window.ConsistencyExplorer) {
      await window.ConsistencyExplorer.open(state.activeProjectId);
    } else if (state.activeView === "analytics" && window.SearchAnalyticsObservatory) {
      await window.SearchAnalyticsObservatory.open(state.activeProjectId);
    }
  } catch (err) {
    showError(`Sync failed: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Sync Now";
  }
});

el("btn-load-more").addEventListener("click", async () => {
  if (!state.activeProjectId) return;
  state.activityOffset += state.activityLimit;
  const activity = await apiJson(
    `/api/dashboard/projects/${state.activeProjectId}/activity?limit=${state.activityLimit}&offset=${state.activityOffset}`
  );
  renderActivity(activity.events, true);
  el("activity-footer").classList.toggle("hidden", !activity.has_more);
});

loadSystemAndProjects().then(() => {
  const params = new URLSearchParams(window.location.search);
  const v = params.get("view");
  if (v === "architecture" || v === "knowledge" || v === "decisions" || v === "timeline" || v === "agents" || v === "consistency" || v === "analytics" || v === "system") {
    switchView(v, false);
  }
});
