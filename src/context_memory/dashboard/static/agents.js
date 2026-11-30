/* Milestone 7.6 — Agent & Session Explorer */
(function () {
  "use strict";

  const aState = {
    projectId: null,
    mode: "graph",
    section: "agents", // agents | sessions | tasks | handoffs | activity
    search: "",
    status: "",
    agentFilter: "",
    sessionFilter: "",
    taskFilter: "",
    limit: 50,
    offset: 0,
    total: 0,
    hasMore: false,
    selectedKey: null,
    modeToggle: null,
    graphCtrl: null,
  };

  const AG_COLORS = {
    project: "#818CF8",
    agent: "#00D5F2",
    session: "#22C55E",
    task: "#38BDF8",
    handoff: "#A855F7",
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
    const node = el("ag-state");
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

  function statusTag(text, statusKey) {
    const span = document.createElement("span");
    span.className = `lang-tag ag-st-${(statusKey || "unknown").toLowerCase()}`;
    span.textContent = text;
    return span;
  }

  function plainTag(text) {
    const span = document.createElement("span");
    span.className = "lang-tag";
    span.textContent = text;
    return span;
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

  function renderStats(stats) {
    const wrap = el("ag-stats");
    if (!wrap) return;
    clear(wrap);
    if (!stats) return;
    const chips = [
      `${stats.total_agents} agents (${stats.active_agents} active)`,
      `${stats.total_sessions} sessions (${stats.active_sessions} active)`,
      `${stats.total_tasks} tasks (${stats.running_tasks} running)`,
      `${stats.total_checkpoints} checkpoints`,
      `${stats.total_handoffs} handoffs`,
      stats.measured_tokens_total != null
        ? `${stats.measured_tokens_total} measured tokens`
        : `~${stats.estimated_tokens_total} est. tokens`,
    ];
    for (const text of chips) {
      const s = document.createElement("span");
      s.className = "mono-pill";
      s.textContent = text;
      wrap.appendChild(s);
    }
  }

  function syncStatusDropdown() {
    const sel = el("ag-status-filter");
    if (!sel) return;
    const optsBySection = {
      agents: ["", "active", "idle", "inactive", "unknown"],
      sessions: ["", "active", "completed", "interrupted", "restored", "unknown"],
      tasks: ["", "pending", "running", "completed", "failed", "cancelled", "interrupted"],
      handoffs: ["", "created", "accepted", "restored", "failed", "pending"],
      activity: ["", "agents", "sessions", "tasks"],
    };
    const opts = optsBySection[aState.section] || [""];
    clear(sel);
    for (const o of opts) {
      const opt = document.createElement("option");
      opt.value = o;
      opt.textContent = o ? o.charAt(0).toUpperCase() + o.slice(1) : "All statuses";
      sel.appendChild(opt);
    }
    sel.value = opts.includes(aState.status) ? aState.status : "";
    aState.status = sel.value;

    const clr = el("ag-clear-filter");
    if (clr) {
      clr.classList.toggle("hidden", !(aState.agentFilter || aState.sessionFilter || aState.taskFilter));
    }
  }

  function renderPagination() {
    const pag = el("ag-pagination");
    if (!pag) return;
    pag.classList.toggle("hidden", aState.total <= aState.limit && aState.offset === 0);
    const page = Math.floor(aState.offset / aState.limit) + 1;
    const pages = Math.max(1, Math.ceil(aState.total / aState.limit));
    el("ag-page-info").textContent = `Page ${page} of ${pages} (${aState.total} items)`;
    el("ag-prev-page").disabled = aState.offset <= 0;
    el("ag-next-page").disabled = !aState.hasMore;
  }

  function renderCheckpointsList(parent, cps, title = "Checkpoints") {
    const sec = addSection(parent, `${title} (${cps.length})`);
    if (!cps.length) {
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = "No checkpoints recorded.";
      sec.appendChild(p);
      return;
    }
    const list = document.createElement("div");
    list.className = "ag-sublist";
    for (const cp of cps) {
      const item = document.createElement("div");
      item.className = "ag-subitem";
      const top = document.createElement("div");
      top.className = "know-card-top";
      const t = document.createElement("span");
      t.className = "mono-text";
      t.textContent = `${cp.id.slice(0, 8)} • ${cp.checkpoint_type.replace(/_/g, " ")}`;
      top.appendChild(t);
      top.appendChild(statusTag(cp.checkpoint_status, cp.checkpoint_status));
      item.appendChild(top);

      const sum = document.createElement("div");
      sum.textContent = cp.summary || "(No summary)";
      item.appendChild(sum);

      const meta = document.createElement("div");
      meta.className = "meta-text mono-text";
      meta.textContent = `${fmtDate(cp.created_at)} • ${(cp.modified_files || []).length} file(s)`;
      item.appendChild(meta);

      if (cp.implementation_state || (cp.pending_work && cp.pending_work.length)) {
        const pre = document.createElement("pre");
        pre.className = "know-content-full";
        pre.textContent = JSON.stringify(
          {
            implementation_state: cp.implementation_state || undefined,
            completed_work: cp.completed_work,
            pending_work: cp.pending_work,
            next_actions: cp.next_actions,
            context_package: cp.context_package,
          },
          null,
          2
        );
        item.appendChild(pre);
      }
      list.appendChild(item);
    }
    sec.appendChild(list);
  }

  async function openInspectorForAgent(agentId) {
    aState.selectedKey = `agent:${agentId}`;
    const ins = el("ag-inspector");
    ins.classList.remove("hidden");
    el("ag-det-title").textContent = "Loading agent...";
    clear(el("ag-det-badges"));
    clear(el("ag-det-meta"));
    clear(el("ag-det-actions"));
    clear(el("ag-det-sections"));

    try {
      const d = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${aState.projectId}/agents/${encodeURIComponent(agentId)}`
      );
      const ag = d.agent;
      el("ag-det-title").textContent = ag.name;
      const badges = el("ag-det-badges");
      badges.appendChild(statusTag(ag.status, ag.status));
      badges.appendChild(plainTag(`connectivity: ${ag.connectivity}`));
      badges.appendChild(plainTag(ag.adapter_type));

      const meta = el("ag-det-meta");
      addMetaRow(meta, "Agent ID", ag.id);
      addMetaRow(meta, "Client ID", ag.client_id);
      addMetaRow(meta, "Type / Version", `${ag.agent_type} v${ag.version}`);
      addMetaRow(meta, "Registered", fmtDate(ag.registered_at));
      addMetaRow(meta, "Last Activity", fmtDate(ag.last_activity));
      addMetaRow(meta, "Connectivity", ag.connectivity_note);

      const actions = el("ag-det-actions");
      const viewSessBtn = document.createElement("button");
      viewSessBtn.className = "btn btn-secondary btn-sm";
      viewSessBtn.type = "button";
      viewSessBtn.textContent = "View Agent Sessions";
      viewSessBtn.addEventListener("click", () => {
        aState.agentFilter = ag.id;
        switchSection("sessions");
      });
      actions.appendChild(viewSessBtn);

      const viewActBtn = document.createElement("button");
      viewActBtn.className = "btn btn-secondary btn-sm";
      viewActBtn.type = "button";
      viewActBtn.textContent = "View Agent Activity";
      viewActBtn.addEventListener("click", () => {
        aState.agentFilter = ag.id;
        switchSection("activity");
      });
      actions.appendChild(viewActBtn);

      const secs = el("ag-det-sections");
      const capSec = addSection(secs, "Capabilities");
      const capPre = document.createElement("pre");
      capPre.className = "know-content-full";
      capPre.textContent = JSON.stringify(ag.capabilities || {}, null, 2);
      capSec.appendChild(capPre);

      const perf = d.performance || {};
      const perfSec = addSection(secs, "Measured vs Estimated Metrics");
      addMetaRow(perfSec, "Tasks Completed (measured)", perf.tasks_completed ?? 0);
      addMetaRow(perfSec, "Tasks Failed (measured)", perf.tasks_failed ?? 0);
      addMetaRow(
        perfSec,
        "Avg Task Duration (measured)",
        perf.avg_task_duration_seconds != null ? `${perf.avg_task_duration_seconds}s` : "Not enough completed timestamps"
      );
      addMetaRow(
        perfSec,
        "Avg Session Duration (measured)",
        perf.avg_session_duration_seconds != null ? `${perf.avg_session_duration_seconds}s` : "Not enough completed timestamps"
      );
      addMetaRow(perfSec, "Checkpoints / Context Preps", `${perf.checkpoint_count ?? 0} / ${perf.context_preparations_count ?? 0}`);
      addMetaRow(
        perfSec,
        "Token Usage",
        perf.measured_tokens_total != null
          ? `${perf.measured_tokens_total} measured`
          : `${perf.estimated_tokens_total ?? 0} estimated (no measured usage reported)`
      );

      const sessSec = addSection(secs, `Recent Sessions (${d.recent_sessions.length})`);
      if (!d.recent_sessions.length) {
        const p = document.createElement("div");
        p.className = "meta-text";
        p.textContent = "No sessions recorded.";
        sessSec.appendChild(p);
      } else {
        const ul = document.createElement("div");
        ul.className = "ag-sublist";
        for (const s of d.recent_sessions.slice(0, 8)) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "dep-link";
          btn.textContent = `[${s.status}] ${s.task_title} (${s.id.slice(0, 8)})`;
          btn.addEventListener("click", () => openInspectorForSession(s.id));
          ul.appendChild(btn);
        }
        sessSec.appendChild(ul);
      }

      renderCheckpointsList(secs, d.recent_checkpoints || [], "Recent Checkpoints");
    } catch (err) {
      el("ag-det-title").textContent = "Failed to load agent";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("ag-det-sections").appendChild(p);
    }
  }

  async function openInspectorForSession(sessionId) {
    aState.selectedKey = `session:${sessionId}`;
    const ins = el("ag-inspector");
    ins.classList.remove("hidden");
    el("ag-det-title").textContent = "Loading session...";
    clear(el("ag-det-badges"));
    clear(el("ag-det-meta"));
    clear(el("ag-det-actions"));
    clear(el("ag-det-sections"));

    try {
      const d = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${aState.projectId}/agents/sessions/${encodeURIComponent(sessionId)}`
      );
      const s = d.session;
      el("ag-det-title").textContent = s.task_title || `Session ${s.id.slice(0, 8)}`;
      const badges = el("ag-det-badges");
      badges.appendChild(statusTag(s.status, s.status));
      if (s.restored) badges.appendChild(statusTag("restored", "restored"));
      badges.appendChild(plainTag(s.agent_name));

      const meta = el("ag-det-meta");
      addMetaRow(meta, "Session ID", s.id);
      addMetaRow(meta, "Agent", s.agent_id ? `${s.agent_name} (${s.agent_id.slice(0, 8)})` : "Unassigned");
      addMetaRow(meta, "Started", fmtDate(s.started_at));
      addMetaRow(meta, "Ended", fmtDate(s.ended_at));
      addMetaRow(meta, "Restoration", d.context_state?.restoration_status || "not_restored");
      addMetaRow(meta, "Context Fingerprint", d.context_state?.latest_fingerprint || "—");

      const actions = el("ag-det-actions");
      const restoreBtn = document.createElement("button");
      restoreBtn.className = "btn btn-primary btn-sm";
      restoreBtn.type = "button";
      restoreBtn.textContent = "Restore Session";
      restoreBtn.addEventListener("click", async () => {
        if (!window.confirm(`Restore session ${s.id.slice(0, 8)} and record a restoration event?`)) return;
        restoreBtn.disabled = true;
        try {
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${aState.projectId}/agents/sessions/${encodeURIComponent(s.id)}/restore`,
            { method: "POST" }
          );
          await Promise.all([loadActiveSection(), openInspectorForSession(s.id)]);
        } catch (err) {
          setBanner(`Restore failed: ${err.message}`, true);
        } finally {
          restoreBtn.disabled = false;
        }
      });
      actions.appendChild(restoreBtn);

      if (s.agent_id) {
        const agBtn = document.createElement("button");
        agBtn.className = "btn btn-secondary btn-sm";
        agBtn.type = "button";
        agBtn.textContent = "Inspect Agent";
        agBtn.addEventListener("click", () => openInspectorForAgent(s.agent_id));
        actions.appendChild(agBtn);
      }

      const secs = el("ag-det-sections");
      const tasksSec = addSection(secs, `Session Tasks (${(d.tasks || []).length})`);
      if (!(d.tasks || []).length) {
        const p = document.createElement("div");
        p.className = "meta-text";
        p.textContent = "No tasks linked to this session.";
        tasksSec.appendChild(p);
      } else {
        for (const t of d.tasks) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "dep-link";
          btn.textContent = `[${t.status_normalized}] ${t.description}`;
          btn.addEventListener("click", () => openInspectorForTask(t.id));
          tasksSec.appendChild(btn);
        }
      }

      renderCheckpointsList(secs, d.checkpoints || [], "Session Checkpoints");
    } catch (err) {
      el("ag-det-title").textContent = "Failed to load session";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("ag-det-sections").appendChild(p);
    }
  }

  async function openInspectorForTask(taskId) {
    aState.selectedKey = `task:${taskId}`;
    const ins = el("ag-inspector");
    ins.classList.remove("hidden");
    el("ag-det-title").textContent = "Loading task...";
    clear(el("ag-det-badges"));
    clear(el("ag-det-meta"));
    clear(el("ag-det-actions"));
    clear(el("ag-det-sections"));

    try {
      const d = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${aState.projectId}/agents/tasks/${encodeURIComponent(taskId)}`
      );
      const t = d.task;
      el("ag-det-title").textContent = t.description;
      const badges = el("ag-det-badges");
      badges.appendChild(statusTag(t.status_normalized, t.status_normalized));
      badges.appendChild(plainTag(`raw: ${t.status}`));
      badges.appendChild(plainTag(`${t.checkpoint_count} checkpoint(s)`));

      const meta = el("ag-det-meta");
      addMetaRow(meta, "Task ID", t.id);
      addMetaRow(meta, "Agent", t.agent_name);
      addMetaRow(meta, "Session", t.session_id ? t.session_id.slice(0, 8) : "—");
      addMetaRow(meta, "Started", fmtDate(t.started_at));
      addMetaRow(meta, "Updated", fmtDate(t.updated_at));
      addMetaRow(meta, "Completed", fmtDate(t.completed_at));

      const actions = el("ag-det-actions");
      if (t.status_normalized !== "running" && t.status_normalized !== "completed") {
        const resBtn = document.createElement("button");
        resBtn.className = "btn btn-primary btn-sm";
        resBtn.type = "button";
        resBtn.textContent = "Resume Task";
        resBtn.addEventListener("click", async () => {
          if (!window.confirm(`Resume task "${t.description}"?`)) return;
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${aState.projectId}/agents/tasks/${encodeURIComponent(t.id)}/resume`,
            { method: "POST" }
          );
          await Promise.all([loadActiveSection(), openInspectorForTask(t.id)]);
        });
        actions.appendChild(resBtn);
      }
      if (t.status_normalized !== "cancelled" && t.status_normalized !== "completed") {
        const canBtn = document.createElement("button");
        canBtn.className = "btn btn-danger btn-sm";
        canBtn.type = "button";
        canBtn.textContent = "Cancel Task";
        canBtn.addEventListener("click", async () => {
          if (!window.confirm(`Cancel task "${t.description}"? This marks the task cancelled.`)) return;
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${aState.projectId}/agents/tasks/${encodeURIComponent(t.id)}/cancel`,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: "Cancelled from dashboard" }) }
          );
          await Promise.all([loadActiveSection(), openInspectorForTask(t.id)]);
        });
        actions.appendChild(canBtn);
      }

      const secs = el("ag-det-sections");
      if (t.related_files && t.related_files.length) {
        const fSec = addSection(secs, "Related Files");
        for (const f of t.related_files) {
          const item = document.createElement("div");
          item.className = "meta-text mono-text";
          item.textContent = f;
          fSec.appendChild(item);
        }
      }
      renderCheckpointsList(secs, d.checkpoints || [], "Task Checkpoints");
    } catch (err) {
      el("ag-det-title").textContent = "Failed to load task";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("ag-det-sections").appendChild(p);
    }
  }

  async function openInspectorForHandoff(handoffId) {
    aState.selectedKey = `handoff:${handoffId}`;
    const ins = el("ag-inspector");
    ins.classList.remove("hidden");
    el("ag-det-title").textContent = "Loading handoff...";
    clear(el("ag-det-badges"));
    clear(el("ag-det-meta"));
    clear(el("ag-det-actions"));
    clear(el("ag-det-sections"));

    try {
      const h = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${aState.projectId}/agents/handoffs/${encodeURIComponent(handoffId)}`
      );
      el("ag-det-title").textContent = `${h.from_agent_name || "Unknown"} -> ${h.to_agent_name || "Pending"}`;
      const badges = el("ag-det-badges");
      badges.appendChild(statusTag(h.status, h.status));
      badges.appendChild(plainTag(h.id.slice(0, 8)));

      const meta = el("ag-det-meta");
      addMetaRow(meta, "Handoff ID", h.id);
      addMetaRow(meta, "Timestamp", fmtDate(h.created_at));
      addMetaRow(meta, "From Session", h.from_session_id ? `${h.from_session_id.slice(0, 8)} (${h.from_session_title || ""})` : "—");
      addMetaRow(meta, "To Session", h.to_session_id ? `${h.to_session_id.slice(0, 8)} (${h.to_session_title || ""})` : "—");
      addMetaRow(meta, "Context Package", h.context_package ? `${h.context_package.id.slice(0, 8)} (fp:${h.context_package.fingerprint})` : "—");

      const actions = el("ag-det-actions");
      if (h.from_agent_id) {
        const b = document.createElement("button");
        b.className = "btn btn-secondary btn-sm";
        b.type = "button";
        b.textContent = "From Agent";
        b.addEventListener("click", () => openInspectorForAgent(h.from_agent_id));
        actions.appendChild(b);
      }
      if (h.to_agent_id) {
        const b = document.createElement("button");
        b.className = "btn btn-secondary btn-sm";
        b.type = "button";
        b.textContent = "To Agent";
        b.addEventListener("click", () => openInspectorForAgent(h.to_agent_id));
        actions.appendChild(b);
      }
      if (h.from_session_id) {
        const b = document.createElement("button");
        b.className = "btn btn-secondary btn-sm";
        b.type = "button";
        b.textContent = "Source Session";
        b.addEventListener("click", () => openInspectorForSession(h.from_session_id));
        actions.appendChild(b);
      }
      if (h.to_session_id) {
        const b = document.createElement("button");
        b.className = "btn btn-secondary btn-sm";
        b.type = "button";
        b.textContent = "Target Session";
        b.addEventListener("click", () => openInspectorForSession(h.to_session_id));
        actions.appendChild(b);
      }
      if (h.task_id) {
        const b = document.createElement("button");
        b.className = "btn btn-primary btn-sm";
        b.type = "button";
        b.textContent = "Open Task";
        b.addEventListener("click", () => openInspectorForTask(h.task_id));
        actions.appendChild(b);
      }

      const secs = el("ag-det-sections");
      renderCheckpointsList(secs, h.checkpoint ? [h.checkpoint] : [], "Transferred Checkpoint State");
    } catch (err) {
      el("ag-det-title").textContent = "Failed to load handoff";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("ag-det-sections").appendChild(p);
    }
  }

  function renderCards(items) {
    const list = el("ag-list");
    clear(list);
    if (!items.length) {
      setBanner(`No ${aState.section} found for the current project or filter.`);
      return;
    }
    setBanner(null);

    for (const item of items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "know-card";

      if (aState.section === "agents") {
        card.classList.toggle("selected", aState.selectedKey === `agent:${item.id}`);
        const top = document.createElement("div");
        top.className = "know-card-top";
        const title = document.createElement("div");
        title.className = "know-card-title";
        title.textContent = item.name;
        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        badges.appendChild(statusTag(item.status, item.status));
        badges.appendChild(plainTag(`conn:${item.connectivity}`));
        badges.appendChild(plainTag(item.adapter_type));
        top.appendChild(title);
        top.appendChild(badges);
        card.appendChild(top);

        const prev = document.createElement("div");
        prev.className = "know-card-preview";
        prev.textContent = `Sessions: ${item.active_sessions} active / ${item.total_sessions} total • Tasks: ${item.active_tasks} active / ${item.completed_tasks} completed`;
        card.appendChild(prev);

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const idSpan = document.createElement("span");
        idSpan.textContent = `agent:${item.id.slice(0, 8)} • ${item.client_id}`;
        const tsSpan = document.createElement("span");
        tsSpan.textContent = `Last activity: ${fmtDate(item.last_activity)}`;
        meta.appendChild(idSpan);
        meta.appendChild(tsSpan);
        card.appendChild(meta);
        card.addEventListener("click", () => openInspectorForAgent(item.id));
      } else if (aState.section === "sessions") {
        card.classList.toggle("selected", aState.selectedKey === `session:${item.id}`);
        const top = document.createElement("div");
        top.className = "know-card-top";
        const title = document.createElement("div");
        title.className = "know-card-title";
        title.textContent = item.task_title || `Session ${item.id.slice(0, 8)}`;
        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        badges.appendChild(statusTag(item.status, item.status));
        badges.appendChild(plainTag(item.agent_name));
        top.appendChild(title);
        top.appendChild(badges);
        card.appendChild(top);

        const prev = document.createElement("div");
        prev.className = "know-card-preview";
        prev.textContent = `Tasks: ${item.task_count} • Checkpoints: ${item.checkpoint_count} • Handoffs: ${item.handoff_count}`;
        card.appendChild(prev);

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const idSpan = document.createElement("span");
        idSpan.textContent = `session:${item.id.slice(0, 8)}`;
        const tsSpan = document.createElement("span");
        tsSpan.textContent = `Started: ${fmtDate(item.started_at)}`;
        meta.appendChild(idSpan);
        meta.appendChild(tsSpan);
        card.appendChild(meta);
        card.addEventListener("click", () => openInspectorForSession(item.id));
      } else if (aState.section === "tasks") {
        card.classList.toggle("selected", aState.selectedKey === `task:${item.id}`);
        const top = document.createElement("div");
        top.className = "know-card-top";
        const title = document.createElement("div");
        title.className = "know-card-title";
        title.textContent = item.description;
        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        badges.appendChild(statusTag(item.status_normalized, item.status_normalized));
        badges.appendChild(plainTag(item.agent_name));
        badges.appendChild(plainTag(`${item.checkpoint_count} cp`));
        top.appendChild(title);
        top.appendChild(badges);
        card.appendChild(top);

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const idSpan = document.createElement("span");
        idSpan.textContent = `task:${item.id.slice(0, 8)}`;
        const tsSpan = document.createElement("span");
        tsSpan.textContent = `Updated: ${fmtDate(item.updated_at)}`;
        meta.appendChild(idSpan);
        meta.appendChild(tsSpan);
        card.appendChild(meta);
        card.addEventListener("click", () => openInspectorForTask(item.id));
      } else if (aState.section === "handoffs") {
        card.classList.toggle("selected", aState.selectedKey === `handoff:${item.id}`);
        const top = document.createElement("div");
        top.className = "know-card-top";
        const flow = document.createElement("div");
        flow.className = "ag-handoff-flow";
        flow.textContent = `${item.from_agent_name || "Unknown"}  -->  ${item.to_agent_name || "Pending"}`;
        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        badges.appendChild(statusTag(item.status, item.status));
        if (item.context_fingerprint) badges.appendChild(plainTag(`fp:${item.context_fingerprint}`));
        top.appendChild(flow);
        top.appendChild(badges);
        card.appendChild(top);

        const prev = document.createElement("div");
        prev.className = "know-card-preview";
        prev.textContent = item.transferred_summary || "No checkpoint summary attached.";
        card.appendChild(prev);

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const idSpan = document.createElement("span");
        idSpan.textContent = `handoff:${item.id.slice(0, 8)}`;
        const tsSpan = document.createElement("span");
        tsSpan.textContent = fmtDate(item.created_at);
        meta.appendChild(idSpan);
        meta.appendChild(tsSpan);
        card.appendChild(meta);
        card.addEventListener("click", () => openInspectorForHandoff(item.id));
      } else {
        // Unified Activity
        const top = document.createElement("div");
        top.className = "know-card-top";
        const title = document.createElement("div");
        title.className = "know-card-title";
        title.textContent = item.title;
        const badges = document.createElement("div");
        badges.className = "know-card-badges";
        badges.appendChild(plainTag(item.category));
        badges.appendChild(plainTag(item.event_type));
        badges.appendChild(plainTag((item.provenance_origin || "").replace(/_/g, " ")));
        top.appendChild(title);
        top.appendChild(badges);
        card.appendChild(top);

        const prev = document.createElement("div");
        prev.className = "know-card-preview";
        prev.textContent = item.description || "";
        card.appendChild(prev);

        const meta = document.createElement("div");
        meta.className = "know-card-meta";
        const idSpan = document.createElement("span");
        idSpan.textContent = item.entity_id ? `${item.entity_type}:${item.entity_id.slice(0, 8)}` : item.event_type;
        const tsSpan = document.createElement("span");
        tsSpan.textContent = fmtDate(item.timestamp);
        meta.appendChild(idSpan);
        meta.appendChild(tsSpan);
        card.appendChild(meta);
      }

      list.appendChild(card);
    }
  }

  async function loadActiveSection() {
    if (!aState.projectId) return;
    setBanner(`Loading ${aState.section}...`);
    const params = new URLSearchParams();
    params.set("limit", String(aState.limit));
    params.set("offset", String(aState.offset));
    if (aState.search) params.set("search", aState.search);
    if (aState.status) {
      params.set(aState.section === "activity" ? "activity_type" : "status", aState.status);
    }
    if (aState.agentFilter) params.set("agent_id", aState.agentFilter);
    if (aState.sessionFilter) params.set("session_id", aState.sessionFilter);
    if (aState.taskFilter) params.set("task_id", aState.taskFilter);

    const pathMap = {
      agents: `/api/dashboard/projects/${aState.projectId}/agents?${params.toString()}`,
      sessions: `/api/dashboard/projects/${aState.projectId}/agents/sessions?${params.toString()}`,
      tasks: `/api/dashboard/projects/${aState.projectId}/agents/tasks?${params.toString()}`,
      handoffs: `/api/dashboard/projects/${aState.projectId}/agents/handoffs?${params.toString()}`,
      activity: `/api/dashboard/projects/${aState.projectId}/agents/activity?${params.toString()}`,
    };

    try {
      const data = await window.DashboardApi.apiJson(pathMap[aState.section]);
      aState.total = data.total || 0;
      aState.hasMore = Boolean(data.has_more);
      renderCards(data.items || []);
      renderPagination();
    } catch (err) {
      clear(el("ag-list"));
      setBanner(`Failed to load ${aState.section}: ${err.message}`, true);
    }
  }

  function applyPresentationMode(mode) {
    aState.mode = mode === "table" ? "table" : "graph";
    const graphStage = el("ag-graph-stage");
    const tableStage = el("ag-table-stage");
    const inspector = el("ag-inspector");
    const tableWorkspace = el("ag-table-workspace");
    if (graphStage) graphStage.classList.toggle("hidden", aState.mode !== "graph");
    if (tableStage) tableStage.classList.toggle("hidden", aState.mode !== "table");
    if (inspector) {
      if (aState.mode === "graph" && graphStage) {
        inspector.classList.add("arch-detail-overlay");
        graphStage.appendChild(inspector);
      } else if (tableWorkspace) {
        inspector.classList.remove("arch-detail-overlay");
        tableWorkspace.appendChild(inspector);
      }
    }
    if (aState.mode === "graph" && aState.graphCtrl) {
      loadGraph();
    }
  }

  async function loadGraph() {
    if (!aState.projectId || !aState.graphCtrl) return;
    const pid = aState.projectId;
    try {
      aState.graphCtrl.showBanner(null);
      const [agentsRes, sessionsRes, tasksRes, handoffsRes] = await Promise.all([
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/agents?limit=200`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/agents/sessions?limit=200`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/agents/tasks?limit=200`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/agents/handoffs?limit=200`),
      ]);
      const nodes = [];
      const edges = [];
      const nodeIds = new Set();
      const projLabel = el("ag-project-pill")?.textContent || pid.slice(0, 8);
      const projNodeId = `project:${pid}`;
      nodes.push({ id: projNodeId, kind: "project", rawId: pid, title: projLabel, label: projLabel, level: 0, status: "active", degree: 0 });
      nodeIds.add(projNodeId);

      const statusFilter = (aState.status || "").toLowerCase();
      const matchStatus = (st) => !statusFilter || String(st || "").toLowerCase() === statusFilter;

      for (const ag of agentsRes.items || []) {
        const agId = ag.id || ag.agent_id;
        if (!agId || !matchStatus(ag.status)) continue;
        const nid = `agent:${agId}`;
        nodes.push({
          id: nid,
          kind: "agent",
          rawId: agId,
          title: ag.name || ag.display_name || ag.agent_name || agId,
          label: ag.name || ag.display_name || ag.agent_name || agId,
          level: 1,
          status: ag.status || "active",
          degree: 0,
        });
        nodeIds.add(nid);
        edges.push({ source: projNodeId, target: nid, relation_type: "owns_agent" });
      }

      for (const s of sessionsRes.items || []) {
        const sid = s.id || s.session_id;
        if (!sid || !matchStatus(s.status)) continue;
        const nid = `session:${sid}`;
        const sTitle = s.task_title || s.goal || sid.slice(0, 8);
        nodes.push({
          id: nid,
          kind: "session",
          rawId: sid,
          title: sTitle,
          label: sTitle.slice(0, 32),
          level: 2,
          status: s.status || "active",
          degree: 0,
        });
        nodeIds.add(nid);
        const agNid = s.agent_id ? `agent:${s.agent_id}` : projNodeId;
        edges.push({ source: nodeIds.has(agNid) ? agNid : projNodeId, target: nid, relation_type: "runs_session" });
      }

      for (const t of tasksRes.items || []) {
        const tid = t.id || t.task_id;
        if (!tid || !matchStatus(t.status)) continue;
        const nid = `task:${tid}`;
        nodes.push({
          id: nid,
          kind: "task",
          rawId: tid,
          title: t.title || tid.slice(0, 8),
          label: t.title || tid.slice(0, 10),
          level: 3,
          status: t.status || "pending",
          degree: 0,
        });
        nodeIds.add(nid);
        const parentNid = t.session_id && nodeIds.has(`session:${t.session_id}`) ? `session:${t.session_id}` : t.agent_id && nodeIds.has(`agent:${t.agent_id}`) ? `agent:${t.agent_id}` : projNodeId;
        edges.push({ source: parentNid, target: nid, relation_type: "executes_task" });
      }

      for (const h of handoffsRes.items || []) {
        const hid = h.id || h.handoff_id;
        if (!hid) continue;
        const nid = `handoff:${hid}`;
        nodes.push({
          id: nid,
          kind: "handoff",
          rawId: hid,
          title: h.summary || `Handoff ${hid.slice(0, 8)}`,
          label: `Handoff ${(h.from_agent || h.from_agent_id || "").slice(0, 8)} → ${(h.to_agent || h.to_agent_id || "").slice(0, 8)}`,
          level: 3,
          status: h.status || "completed",
          degree: 0,
        });
        nodeIds.add(nid);
        if (h.session_id && nodeIds.has(`session:${h.session_id}`)) {
          edges.push({ source: `session:${h.session_id}`, target: nid, relation_type: "handoff" });
        } else if (h.from_agent && nodeIds.has(`agent:${h.from_agent}`)) {
          edges.push({ source: `agent:${h.from_agent}`, target: nid, relation_type: "handoff" });
        }
        if (h.to_agent && nodeIds.has(`agent:${h.to_agent}`)) {
          edges.push({ source: nid, target: `agent:${h.to_agent}`, relation_type: "handoff_to" });
        }
      }

      const deg = new Map();
      for (const e of edges) {
        deg.set(e.source, (deg.get(e.source) || 0) + 1);
        deg.set(e.target, (deg.get(e.target) || 0) + 1);
      }
      for (const n of nodes) n.degree = deg.get(n.id) || 0;

      aState.graphCtrl.setData(nodes, edges, `${nodes.length} entities · ${edges.length} links`);
    } catch (err) {
      aState.graphCtrl.showBanner(`Failed to load agent graph: ${err.message}`, true);
    }
  }

  function switchSection(section) {
    aState.section = section;
    aState.offset = 0;
    for (const tab of document.querySelectorAll("#agents-view .know-tab")) {
      tab.classList.toggle("active", tab.dataset.section === section);
    }
    syncStatusDropdown();
    loadActiveSection();
  }

  let searchTimer = null;
  function bindControls() {
    if (window.GraphShared) {
      aState.modeToggle = window.GraphShared.createModeToggle({
        viewKey: "agents",
        container: el("ag-mode-toggle"),
        onChange: (mode) => applyPresentationMode(mode),
      });
      aState.mode = aState.modeToggle.getMode();
      aState.graphCtrl = window.GraphShared.createGraphController({
        canvasId: "ag-canvas",
        tooltipId: "ag-tooltip",
        emptyId: "ag-empty",
        bannerId: "ag-banner",
        statsId: "ag-graph-stats",
        zoomInId: "ag-zoom-in",
        zoomOutId: "ag-zoom-out",
        fitId: "ag-btn-fit",
        resetId: "ag-btn-reset",
        searchInputId: "ag-graph-search",
        layout: "hierarchical",
        hierarchicalConfig: {
          getLevel: (n) => Number(n.level) || 0,
          levelLabels: { 0: "Project", 1: "Agents", 2: "Sessions", 3: "Tasks & Handoffs" },
        },
        nodeColor: (n) => AG_COLORS[n.kind] || "#94A3B8",
        nodeBadge: (n) => {
          const st = String(n.status || "").toLowerCase();
          if (st === "failed") return { dotColor: "#EF4444" };
          if (st === "active" || st === "in_progress") return { ringColor: "rgba(34, 197, 94, 0.75)" };
          return null;
        },
        edgeStyle: (e, isActive, isDimmed) => ({
          color: isActive ? "rgba(0, 213, 242, 0.9)" : isDimmed ? "rgba(148, 163, 184, 0.06)" : e.relation_type === "handoff" || e.relation_type === "handoff_to" ? "rgba(168, 85, 247, 0.55)" : "rgba(148, 163, 184, 0.25)",
          width: isActive ? 1.8 : 1.0,
          directed: true,
        }),
        searchText: (n) => `${n.title} ${n.kind} ${n.status}`,
        tooltipLines: (n) => ({
          title: n.title,
          subtitle: `${String(n.kind || "").toUpperCase()} • ${n.status} • ${n.degree || 0} link(s)`,
        }),
        onSelect: (n) => {
          if (n.kind === "agent") openInspectorForAgent(n.rawId);
          else if (n.kind === "session") openInspectorForSession(n.rawId);
          else if (n.kind === "task") openInspectorForTask(n.rawId);
          else if (n.kind === "handoff") openInspectorForHandoff(n.rawId);
        },
        onClearSelection: () => {
          aState.selectedKey = null;
          el("ag-inspector")?.classList.add("hidden");
        },
        onReset: () => {
          aState.selectedKey = null;
          aState.search = "";
          aState.status = "";
          if (el("ag-graph-search")) el("ag-graph-search").value = "";
          if (el("ag-search")) el("ag-search").value = "";
          if (el("ag-graph-status")) el("ag-graph-status").value = "";
          if (el("ag-status-filter")) el("ag-status-filter").value = "";
          el("ag-inspector")?.classList.add("hidden");
          loadActiveSection();
          loadGraph();
        },
      });
    }

    el("ag-graph-search")?.addEventListener("input", (e) => {
      aState.search = e.target.value.trim();
      if (el("ag-search")) el("ag-search").value = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveSection, 220);
    });
    el("ag-graph-status")?.addEventListener("change", (e) => {
      aState.status = e.target.value;
      if (el("ag-status-filter")) el("ag-status-filter").value = e.target.value;
      aState.offset = 0;
      loadActiveSection();
      loadGraph();
    });

    for (const tab of document.querySelectorAll("#agents-view .know-tab")) {
      tab.addEventListener("click", () => switchSection(tab.dataset.section));
    }
    el("ag-search")?.addEventListener("input", (e) => {
      aState.search = e.target.value.trim();
      if (el("ag-graph-search")) el("ag-graph-search").value = e.target.value;
      aState.graphCtrl?.setSearchTerm(aState.search);
      aState.offset = 0;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveSection, 220);
    });
    el("ag-status-filter")?.addEventListener("change", (e) => {
      aState.status = e.target.value;
      if (el("ag-graph-status")) el("ag-graph-status").value = e.target.value;
      aState.offset = 0;
      loadActiveSection();
      if (aState.mode === "graph") loadGraph();
    });
    el("ag-clear-filter")?.addEventListener("click", () => {
      aState.agentFilter = "";
      aState.sessionFilter = "";
      aState.taskFilter = "";
      syncStatusDropdown();
      loadActiveSection();
    });
    el("ag-prev-page")?.addEventListener("click", () => {
      if (aState.offset > 0) {
        aState.offset = Math.max(0, aState.offset - aState.limit);
        loadActiveSection();
      }
    });
    el("ag-next-page")?.addEventListener("click", () => {
      if (aState.hasMore) {
        aState.offset += aState.limit;
        loadActiveSection();
      }
    });
    el("ag-det-close")?.addEventListener("click", () => {
      aState.selectedKey = null;
      aState.graphCtrl?.selectId(null);
      el("ag-inspector").classList.add("hidden");
      loadActiveSection();
    });
  }

  let bound = false;
  window.AgentsExplorer = {
    async open(projectId) {
      if (!bound) {
        bindControls();
        bound = true;
      }
      aState.projectId = projectId;
      aState.offset = 0;
      const proj = (window.DashboardApi?.state?.projects || []).find((p) => p.id === projectId);
      const pill = el("ag-project-pill");
      if (pill) pill.textContent = proj ? proj.name : projectId.slice(0, 8);
      syncStatusDropdown();
      try {
        const stats = await window.DashboardApi.apiJson(`/api/dashboard/projects/${projectId}/agents/statistics`);
        renderStats(stats);
      } catch {
        renderStats(null);
      }
      applyPresentationMode(aState.mode);
      await loadActiveSection();
    },
    clear() {
      aState.projectId = null;
      aState.selectedKey = null;
      aState.agentFilter = "";
      aState.sessionFilter = "";
      aState.taskFilter = "";
      aState.graphCtrl?.clear();
      clear(el("ag-list"));
      clear(el("ag-stats"));
      el("ag-inspector")?.classList.add("hidden");
      setBanner(null);
    },
  };
})();
