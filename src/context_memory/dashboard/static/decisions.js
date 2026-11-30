"use strict";

window.DecisionsExplorer = (() => {
  const dState = {
    projectId: null,
    mode: "graph",
    status: "",
    category: "",
    relation: "",
    query: "",
    sort: "updated_desc",
    limit: 20,
    offset: 0,
    total: 0,
    selectedId: null,
    editingId: null,
    debounceTimer: null,
    initialized: false,
    modeToggle: null,
    graphCtrl: null,
  };

  const DEC_CAT_COLORS = {
    Architecture: "#00D5F2",
    "Technology Selection": "#38BDF8",
    "Database Design": "#A855F7",
    Security: "#22C55E",
    "API Design": "#818CF8",
    Performance: "#EAB308",
    Infrastructure: "#F59E0B",
    "UI/UX": "#EC4899",
    "Development Process": "#14B8A6",
    Other: "#94A3B8",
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

  function statusBadgeClass(st) {
    if (st === "active") return "know-badge-current";
    if (st === "historical") return "know-badge-historical";
    if (st === "proposed") return "dec-badge-proposed";
    if (st === "superseded") return "dec-badge-superseded";
    if (st === "conflicting") return "dec-badge-conflicting";
    if (st === "rejected") return "dec-badge-rejected";
    return "know-badge-stale";
  }

  function setStateBanner(msg, isError = false) {
    const el = $("dec-state");
    if (!msg) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.style.borderColor = isError ? "var(--danger)" : "var(--border)";
    el.style.color = isError ? "var(--danger)" : "var(--text-muted)";
    el.classList.remove("hidden");
  }

  function renderStats(stats) {
    const sel = $("project-select");
    const opt = sel && sel.selectedOptions && sel.selectedOptions[0];
    $("dec-project-pill").textContent = opt ? opt.textContent.replace(/\s*\([^)]*\)\s*$/, "") : dState.projectId.slice(0, 8);
    $("dec-stat-total").textContent = `${stats.total_decisions} total`;
    $("dec-stat-active").textContent = `${stats.active_count} active`;
    $("dec-stat-historical").textContent = `${stats.historical_count} historical`;
    $("dec-stat-superseded").textContent = `${stats.superseded_count} superseded`;
    $("dec-stat-conflicting").textContent = `${stats.conflicting_count} conflicting`;
    $("dec-stat-unverified").textContent = `${stats.unverified_count} unverified`;
  }

  function renderList(res) {
    dState.total = res.total;
    const list = $("dec-list");
    while (list.firstChild) list.removeChild(list.firstChild);

    if (!res.items.length) {
      setStateBanner("No decisions match the current project or filters.");
      $("dec-pagination").classList.add("hidden");
      return;
    }

    setStateBanner(null);
    for (const item of res.items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = `know-card${dState.selectedId === item.id ? " selected" : ""}`;

      const top = document.createElement("div");
      top.className = "know-card-top";
      const title = document.createElement("span");
      title.className = "know-card-title";
      title.textContent = item.title;

      const badges = document.createElement("div");
      badges.className = "know-card-badges";

      const catTag = document.createElement("span");
      catTag.className = "lang-tag";
      catTag.textContent = item.decision_category;

      const stTag = document.createElement("span");
      stTag.className = `lang-tag ${statusBadgeClass(item.status)}`;
      stTag.textContent = item.status.toUpperCase();

      const kindTag = document.createElement("span");
      kindTag.className = `lang-tag ${item.record_kind === "extracted" ? "know-badge-extracted" : "know-badge-explicit"}`;
      kindTag.textContent = item.record_kind === "extracted" ? "Extracted" : "Explicit";

      badges.append(catTag, stTag, kindTag);
      top.append(title, badges);

      const preview = document.createElement("div");
      preview.className = "know-card-preview";
      preview.textContent = item.summary || "—";

      const meta = document.createElement("div");
      meta.className = "know-card-meta";
      const left = document.createElement("span");
      left.textContent = `${item.source_count} source(s)${item.superseded_by_id ? " • Superseded" : ""}`;
      const ts = document.createElement("span");
      ts.textContent = `Decided: ${fmtDate(item.decided_at)}`;
      meta.append(left, ts);

      card.append(top, preview, meta);
      card.addEventListener("click", () => openDetail(item.id));
      list.appendChild(card);
    }

    const totalPages = Math.max(1, Math.ceil(res.total / dState.limit));
    const curPage = Math.floor(dState.offset / dState.limit) + 1;
    $("dec-page-info").textContent = `Page ${curPage} of ${totalPages} (${res.total} decisions)`;
    $("dec-prev-page").disabled = dState.offset <= 0;
    $("dec-next-page").disabled = !res.has_more;
    $("dec-pagination").classList.toggle("hidden", res.total <= dState.limit);
  }

  function askTransitionConfirm(message, onConfirm) {
    const bar = $("dec-confirm-bar");
    $("dec-confirm-msg").textContent = message;
    $("dec-confirm-reason").value = "";
    bar.classList.remove("hidden");
    $("dec-confirm-no").onclick = () => bar.classList.add("hidden");
    $("dec-confirm-yes").onclick = async () => {
      const reason = $("dec-confirm-reason").value.trim();
      bar.classList.add("hidden");
      await onConfirm(reason);
    };
  }

  async function executeTransition(decisionId, toStatus, reason) {
    try {
      await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${dState.projectId}/decisions/${decisionId}/transition`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ to_status: toStatus, reason }),
        }
      );
      await loadAll();
      await openDetail(decisionId);
    } catch (err) {
      setStateBanner(`Lifecycle transition failed: ${err.message}`, true);
    }
  }

  async function openDetail(decisionId) {
    dState.selectedId = decisionId;
    dState.editingId = null;
    $("dec-inspector").classList.remove("hidden");
    $("dec-form-view").classList.add("hidden");
    $("dec-detail-view").classList.remove("hidden");
    $("dec-confirm-bar").classList.add("hidden");

    const [detail, hist, rels] = await Promise.all([
      window.DashboardApi.apiJson(`/api/dashboard/projects/${dState.projectId}/decisions/${decisionId}`),
      window.DashboardApi.apiJson(`/api/dashboard/projects/${dState.projectId}/decisions/${decisionId}/history`),
      window.DashboardApi.apiJson(`/api/dashboard/projects/${dState.projectId}/decisions/${decisionId}/relationships`),
    ]);

    $("dec-det-title").textContent = detail.title;
    const badges = $("dec-det-badges");
    while (badges.firstChild) badges.removeChild(badges.firstChild);
    for (const [txt, cls] of [
      [detail.decision_category, ""],
      [detail.status.toUpperCase(), statusBadgeClass(detail.status)],
      [detail.record_kind === "extracted" ? "Extracted" : "Explicit", detail.record_kind === "extracted" ? "know-badge-extracted" : "know-badge-explicit"],
    ]) {
      const b = document.createElement("span");
      b.className = `lang-tag ${cls}`;
      b.textContent = txt;
      badges.appendChild(b);
    }

    const meta = $("dec-det-meta");
    while (meta.firstChild) meta.removeChild(meta.firstChild);
    for (const [k, v] of [
      ["Importance / Conf.", `${detail.importance} / ${detail.confidence}`],
      ["Evidence freshness", detail.freshness],
      ["Decided", fmtDate(detail.decided_at)],
      ["Updated", fmtDate(detail.updated_at)],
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

    const actRoot = $("dec-det-actions");
    while (actRoot.firstChild) actRoot.removeChild(actRoot.firstChild);
    const addActBtn = (label, fn) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn btn-secondary btn-sm";
      b.textContent = label;
      b.addEventListener("click", fn);
      actRoot.appendChild(b);
    };

    if (detail.record_kind === "explicit" && !["historical", "superseded"].includes(detail.status)) {
      addActBtn("Edit", () => openForm(detail));
    }
    if (detail.status === "proposed" || detail.status === "unverified") {
      addActBtn("Activate", () =>
        askTransitionConfirm("Mark this decision as Active?", (r) => executeTransition(detail.id, "active", r))
      );
      addActBtn("Reject", () =>
        askTransitionConfirm("Reject this proposed decision?", (r) => executeTransition(detail.id, "rejected", r))
      );
    }
    if (detail.status === "active") {
      addActBtn("Mark Historical", () =>
        askTransitionConfirm("Mark this decision as Historical? Historical decisions are preserved permanently.", (r) =>
          executeTransition(detail.id, "historical", r)
        )
      );
    }
    if (detail.status === "conflicting") {
      addActBtn("Resolve as Active", () =>
        askTransitionConfirm("Resolve conflict and mark this decision Active?", (r) =>
          executeTransition(detail.id, "active", r)
        )
      );
    }

    $("dec-det-statement").textContent = detail.decision_statement;

    const ctxParts = [
      detail.problem_context ? `Context: ${detail.problem_context}` : "",
      detail.constraints_text ? `Constraints: ${detail.constraints_text}` : "",
      detail.rationale ? `Rationale: ${detail.rationale}` : "",
    ].filter(Boolean);
    $("dec-det-context-wrap").classList.toggle("hidden", ctxParts.length === 0);
    $("dec-det-context").textContent = ctxParts.join("\n\n");

    const altsRoot = $("dec-det-alts");
    while (altsRoot.firstChild) altsRoot.removeChild(altsRoot.firstChild);
    $("dec-det-alts-wrap").classList.toggle("hidden", !detail.alternatives.length);
    for (const a of detail.alternatives) {
      const box = document.createElement("div");
      box.className = "warning-item";
      box.textContent = `${a.title}${a.rejection_reason ? ` — Rejected: ${a.rejection_reason}` : ""}`;
      altsRoot.appendChild(box);
    }

    const csq = detail.consequences || {};
    const csqParts = [
      csq.positive ? `Positive: ${csq.positive}` : "",
      csq.trade_offs ? `Trade-offs: ${csq.trade_offs}` : "",
      csq.risks ? `Risks: ${csq.risks}` : "",
      csq.implications ? `Implications: ${csq.implications}` : "",
    ].filter(Boolean);
    $("dec-det-csq-wrap").classList.toggle("hidden", csqParts.length === 0);
    $("dec-det-csq").textContent = csqParts.join("\n");

    const srcRoot = $("dec-det-sources");
    while (srcRoot.firstChild) srcRoot.removeChild(srcRoot.firstChild);
    if (!detail.sources.length) {
      const none = document.createElement("div");
      none.className = "meta-text";
      none.textContent = "No linked evidence files.";
      srcRoot.appendChild(none);
    } else {
      for (const s of detail.sources) {
        const row = document.createElement("div");
        row.className = "dep-link";
        const pSpan = document.createElement("span");
        pSpan.textContent = s.relative_path || "(unlinked)";
        const hSpan = document.createElement("span");
        const hs = s.source_hash ? s.source_hash.slice(0, 8) : "—";
        hSpan.textContent = s.hash_matches === false ? `${hs} (modified)` : hs;
        row.append(pSpan, hSpan);
        srcRoot.appendChild(row);
      }
    }

    const chainRoot = $("dec-det-chain");
    while (chainRoot.firstChild) chainRoot.removeChild(chainRoot.firstChild);
    for (const cn of hist.supersession_chain) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `dec-chain-node${cn.is_current ? " current" : ""}`;
      const tSpan = document.createElement("span");
      tSpan.textContent = cn.title;
      const sSpan = document.createElement("span");
      sSpan.textContent = cn.status.toUpperCase();
      btn.append(tSpan, sSpan);
      btn.addEventListener("click", () => openDetail(cn.id));
      chainRoot.appendChild(btn);
    }

    const histRoot = $("dec-det-history");
    while (histRoot.firstChild) histRoot.removeChild(histRoot.firstChild);
    for (const ev of hist.events) {
      const item = document.createElement("div");
      item.className = "warning-item";
      item.textContent = `${ev.from_status ? `${ev.from_status} → ` : ""}${ev.to_status}${ev.reason ? `: ${ev.reason}` : ""} (${fmtDate(ev.created_at)})`;
      histRoot.appendChild(item);
    }

    const relRoot = $("dec-det-rels");
    while (relRoot.firstChild) relRoot.removeChild(relRoot.firstChild);
    const allRels = [
      ...rels.superseded_by.map((r) => ({ ...r, label: "Superseded by" })),
      ...rels.supersedes.map((r) => ({ ...r, label: "Supersedes" })),
      ...rels.conflicts.map((r) => ({ ...r, label: "Conflicts with" })),
      ...rels.related.map((r) => ({ ...r, label: "Related" })),
    ];
    if (!allRels.length) {
      const none = document.createElement("div");
      none.className = "meta-text";
      none.textContent = "No linked decisions.";
      relRoot.appendChild(none);
    } else {
      for (const r of allRels) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "dep-link";
        const lSpan = document.createElement("span");
        lSpan.textContent = `${r.label}: ${r.title}`;
        const sSpan = document.createElement("span");
        sSpan.textContent = r.status.toUpperCase();
        btn.append(lSpan, sSpan);
        btn.addEventListener("click", () => openDetail(r.id));
        relRoot.appendChild(btn);
      }
    }
  }

  function openForm(existing = null) {
    dState.editingId = existing ? existing.id : null;
    $("dec-inspector").classList.remove("hidden");
    $("dec-detail-view").classList.add("hidden");
    $("dec-form-view").classList.remove("hidden");
    $("dec-form-error").classList.add("hidden");

    $("dec-form-title").textContent = existing ? "Edit Decision" : "New Decision";
    $("dec-f-title").value = existing ? existing.title : "";
    $("dec-f-category").value = existing ? existing.decision_category : "Architecture";
    $("dec-f-status").value = existing ? existing.status : "active";
    $("dec-f-status-wrap").classList.toggle("hidden", Boolean(existing));
    $("dec-f-importance").value = existing ? String(existing.importance) : "4";
    $("dec-f-statement").value = existing ? existing.decision_statement : "";
    $("dec-f-context").value = existing ? existing.problem_context : "";
    $("dec-f-rationale").value = existing ? existing.rationale : "";
    $("dec-f-alts").value = existing ? existing.alternatives.map((a) => a.title).join("\n") : "";
    $("dec-f-csq").value = existing ? (existing.consequences?.trade_offs || existing.consequences?.positive || "") : "";
    $("dec-f-sources").value = "";
    $("dec-f-sources-wrap").classList.toggle("hidden", Boolean(existing));
  }

  async function saveForm(e) {
    e.preventDefault();
    const errEl = $("dec-form-error");
    errEl.classList.add("hidden");

    const title = $("dec-f-title").value.trim();
    const decision_category = $("dec-f-category").value;
    const status = $("dec-f-status").value;
    const importance = parseInt($("dec-f-importance").value, 10) || 4;
    const statement = $("dec-f-statement").value.trim();
    const problem_context = $("dec-f-context").value.trim();
    const rationale = $("dec-f-rationale").value.trim();
    const alternatives = $("dec-f-alts").value
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean)
      .map((t) => ({ title: t }));
    const csqText = $("dec-f-csq").value.trim();
    const consequences = csqText ? { trade_offs: csqText } : {};

    try {
      let saved;
      if (dState.editingId) {
        saved = await window.DashboardApi.apiJson(
          `/api/dashboard/projects/${dState.projectId}/decisions/${dState.editingId}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title, decision_category, importance, statement, problem_context, rationale, alternatives, consequences }),
          }
        );
      } else {
        const source_paths = $("dec-f-sources").value
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        saved = await window.DashboardApi.apiJson(
          `/api/dashboard/projects/${dState.projectId}/decisions`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title,
              decision_category,
              status,
              importance,
              statement,
              problem_context,
              rationale,
              alternatives,
              consequences,
              source_paths,
            }),
          }
        );
      }
      await loadAll();
      await openDetail(saved.id);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  }

  async function loadList() {
    if (!dState.projectId) return;
    const params = new URLSearchParams({
      sort: dState.sort,
      limit: String(dState.limit),
      offset: String(dState.offset),
    });
    if (dState.status) params.set("status", dState.status);
    if (dState.category) params.set("category", dState.category);
    if (dState.query) params.set("q", dState.query);

    try {
      const res = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${dState.projectId}/decisions?${params.toString()}`
      );
      renderList(res);
    } catch (err) {
      setStateBanner(`Failed to load decisions: ${err.message}`, true);
    }
  }

  function applyPresentationMode(mode) {
    dState.mode = mode === "table" ? "table" : "graph";
    const graphStage = $("dec-graph-stage");
    const tableStage = $("dec-table-stage");
    const inspector = $("dec-inspector");
    const tableWorkspace = $("dec-table-workspace");
    if (graphStage) graphStage.classList.toggle("hidden", dState.mode !== "graph");
    if (tableStage) tableStage.classList.toggle("hidden", dState.mode !== "table");
    if (inspector) {
      if (dState.mode === "graph" && graphStage) {
        inspector.classList.add("arch-detail-overlay");
        graphStage.appendChild(inspector);
      } else if (tableWorkspace) {
        inspector.classList.remove("arch-detail-overlay");
        tableWorkspace.appendChild(inspector);
      }
    }
    if (dState.mode === "graph" && dState.graphCtrl) {
      loadGraph();
    }
  }

  async function loadGraph() {
    if (!dState.projectId || !dState.graphCtrl) return;
    const params = new URLSearchParams({ limit: "300" });
    if (dState.status) params.set("status", dState.status);
    if (dState.category) params.set("category", dState.category);
    if (dState.query) params.set("query", dState.query);
    try {
      dState.graphCtrl.showBanner(null);
      const data = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${dState.projectId}/decisions/graph?${params.toString()}`
      );
      let edges = data.edges || [];
      if (dState.relation) {
        edges = edges.filter((e) => e.relation_type === dState.relation);
      }
      const nodes = data.nodes || [];
      dState.graphCtrl.setData(nodes, edges, `${nodes.length} decisions · ${edges.length} relations`);
      if (dState.selectedId) {
        dState.graphCtrl.selectId(dState.selectedId);
      }
    } catch (err) {
      dState.graphCtrl.showBanner(`Failed to load decisions graph: ${err.message}`, true);
    }
  }

  async function loadAll() {
    if (!dState.projectId) return;
    setStateBanner("Loading decisions...");
    try {
      const stats = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${dState.projectId}/decisions/statistics`
      );
      renderStats(stats);
      await loadList();
      if (dState.mode === "graph") {
        await loadGraph();
      }
    } catch (err) {
      setStateBanner(`Failed to load decisions: ${err.message}`, true);
    }
  }

  function bindEvents() {
    if (dState.initialized) return;
    dState.initialized = true;

    if (window.GraphShared) {
      dState.modeToggle = window.GraphShared.createModeToggle({
        viewKey: "decisions",
        container: $("dec-mode-toggle"),
        onChange: (mode) => applyPresentationMode(mode),
      });
      dState.mode = dState.modeToggle.getMode();
      dState.graphCtrl = window.GraphShared.createGraphController({
        canvasId: "dec-canvas",
        tooltipId: "dec-tooltip",
        emptyId: "dec-empty",
        bannerId: "dec-banner",
        statsId: "dec-graph-stats",
        zoomInId: "dec-zoom-in",
        zoomOutId: "dec-zoom-out",
        fitId: "dec-btn-fit",
        resetId: "dec-btn-reset",
        searchInputId: "dec-graph-search",
        layout: "force",
        nodeColor: (n) => {
          if (n.status === "conflicting") return "#EF4444";
          return DEC_CAT_COLORS[n.decision_category] || "#94A3B8";
        },
        nodeBadge: (n) => {
          if (n.status === "superseded" || n.status === "historical") {
            return { ringColor: "rgba(148, 163, 184, 0.7)", dashed: true };
          }
          if (n.status === "conflicting") {
            return { ringColor: "#EF4444", dotColor: "#EF4444" };
          }
          if (n.status === "unverified") {
            return { dotColor: "#D29922" };
          }
          return null;
        },
        edgeStyle: (e, isActive, isDimmed) => {
          const isConflict = e.relation_type === "conflicts_with";
          const isSup = e.relation_type === "supersedes" || e.relation_type === "superseded_by";
          return {
            color: isActive
              ? isConflict
                ? "rgba(239, 68, 68, 0.95)"
                : "rgba(0, 213, 242, 0.9)"
              : isDimmed
              ? "rgba(148, 163, 184, 0.06)"
              : isConflict
              ? "rgba(239, 68, 68, 0.55)"
              : isSup
              ? "rgba(234, 179, 8, 0.48)"
              : "rgba(148, 163, 184, 0.28)",
            width: isActive ? 2.0 : isConflict ? 1.3 : 1.0,
            directed: true,
            dashed: isConflict,
          };
        },
        searchText: (n) => `${n.title} ${n.decision_category} ${n.status} ${n.summary || ""}`,
        tooltipLines: (n) => ({
          title: n.title,
          subtitle: `${n.decision_category} • ${String(n.status || "").toUpperCase()} • ${n.degree || 0} relation(s)`,
        }),
        onSelect: (n) => openDetail(n.id),
        onClearSelection: () => {
          dState.selectedId = null;
          $("dec-inspector")?.classList.add("hidden");
        },
        onReset: () => {
          dState.selectedId = null;
          dState.query = "";
          dState.status = "";
          dState.category = "";
          dState.relation = "";
          if ($("dec-graph-search")) $("dec-graph-search").value = "";
          if ($("dec-search-input")) $("dec-search-input").value = "";
          if ($("dec-status-filter")) $("dec-status-filter").value = "";
          if ($("dec-category-filter")) $("dec-category-filter").value = "";
          if ($("dec-graph-rel")) $("dec-graph-rel").value = "";
          $("dec-inspector")?.classList.add("hidden");
          loadList();
          loadGraph();
        },
      });
    }

    $("dec-graph-search")?.addEventListener("input", (e) => {
      dState.query = e.target.value.trim();
      if ($("dec-search-input")) $("dec-search-input").value = e.target.value;
      clearTimeout(dState.debounceTimer);
      dState.debounceTimer = setTimeout(() => {
        dState.offset = 0;
        loadList();
      }, 220);
    });
    $("dec-graph-rel")?.addEventListener("change", (e) => {
      dState.relation = e.target.value;
      loadGraph();
    });

    $("dec-search-input").addEventListener("input", (e) => {
      dState.query = e.target.value.trim();
      if ($("dec-graph-search")) $("dec-graph-search").value = e.target.value;
      dState.graphCtrl?.setSearchTerm(dState.query);
      clearTimeout(dState.debounceTimer);
      dState.debounceTimer = setTimeout(() => {
        dState.offset = 0;
        loadList();
        if (dState.mode === "graph") loadGraph();
      }, 220);
    });
    $("dec-status-filter").addEventListener("change", (e) => {
      dState.status = e.target.value;
      dState.offset = 0;
      loadList();
      if (dState.mode === "graph") loadGraph();
    });
    $("dec-category-filter").addEventListener("change", (e) => {
      dState.category = e.target.value;
      dState.offset = 0;
      loadList();
      if (dState.mode === "graph") loadGraph();
    });
    $("dec-sort-select").addEventListener("change", (e) => {
      dState.sort = e.target.value;
      dState.offset = 0;
      loadList();
    });
    $("dec-prev-page").addEventListener("click", () => {
      dState.offset = Math.max(0, dState.offset - dState.limit);
      loadList();
    });
    $("dec-next-page").addEventListener("click", () => {
      dState.offset += dState.limit;
      loadList();
    });
    $("dec-det-close").addEventListener("click", () => {
      dState.selectedId = null;
      dState.graphCtrl?.selectId(null);
      $("dec-inspector").classList.add("hidden");
    });
    $("dec-btn-new").addEventListener("click", () => openForm(null));
    $("dec-form-close").addEventListener("click", () => {
      $("dec-form-view").classList.add("hidden");
      if (!dState.selectedId) $("dec-inspector").classList.add("hidden");
      else $("dec-detail-view").classList.remove("hidden");
    });
    $("dec-form-view").addEventListener("submit", saveForm);
  }

  return {
    open(projectId) {
      bindEvents();
      dState.projectId = projectId;
      dState.offset = 0;
      dState.selectedId = null;
      $("dec-inspector").classList.add("hidden");
      applyPresentationMode(dState.mode);
      return loadAll();
    },
    clear() {
      dState.selectedId = null;
      dState.offset = 0;
      dState.graphCtrl?.clear();
      $("dec-inspector").classList.add("hidden");
      const list = $("dec-list");
      if (list) while (list.firstChild) list.removeChild(list.firstChild);
    },
  };
})();
