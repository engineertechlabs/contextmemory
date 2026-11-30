/* Milestone 7.8 — Search Analytics & Context Retrieval Observatory */
(function () {
  "use strict";

  const sState = {
    projectId: null,
    mode: "graph",
    section: "retrievals", // overview | retrievals | quality | packages | performance
    search: "",
    outcome: "",
    cacheStatus: "",
    limit: 50,
    offset: 0,
    total: 0,
    hasMore: false,
    selectedId: null,
    overview: null,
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
    const node = el("an-state");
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

  function renderStats(ov) {
    sState.overview = ov;
    const wrap = el("an-stats");
    if (!wrap) return;
    clear(wrap);
    if (!ov) return;
    const ra = ov.retrieval_activity || {};
    const cp = ov.context_preparation || {};
    const ta = ov.token_analytics || {};
    const chips = [
      `${ra.total_requests ?? 0} retrievals`,
      `hit rate ${Math.round((cp.cache_hit_ratio ?? 0) * 100)}%`,
      `median ${ra.median_latency_ms ?? 0}ms / p95 ${ra.p95_latency_ms ?? 0}ms`,
      `${ta.estimated_tokens_prepared ?? 0} est. tokens`,
      ta.measured_tokens_injected != null
        ? `${ta.measured_tokens_injected} measured tokens`
        : "measured tokens: unavailable",
    ];
    for (const c of chips) wrap.appendChild(pill(c, "mono-pill"));
  }

  function renderPagination() {
    const pag = el("an-pagination");
    if (!pag) return;
    pag.classList.toggle("hidden", sState.total <= sState.limit && sState.offset === 0);
    const page = Math.floor(sState.offset / sState.limit) + 1;
    const pages = Math.max(1, Math.ceil(sState.total / sState.limit));
    el("an-page-info").textContent = `Page ${page} of ${pages} (${sState.total} items)`;
    el("an-prev-page").disabled = sState.offset <= 0;
    el("an-next-page").disabled = !sState.hasMore;
  }

  async function openRetrievalInspector(retrievalId) {
    sState.selectedId = retrievalId;
    const ins = el("an-inspector");
    ins.classList.remove("hidden");
    el("an-det-title").textContent = "Loading retrieval...";
    clear(el("an-det-badges"));
    clear(el("an-det-meta"));
    clear(el("an-det-actions"));
    clear(el("an-det-sections"));

    try {
      const [det, rank] = await Promise.all([
        window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/retrievals/${encodeURIComponent(retrievalId)}`),
        window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/retrievals/${encodeURIComponent(retrievalId)}/ranking`),
      ]);
      el("an-det-title").textContent = det.query_preview || `Retrieval ${det.id.slice(0, 8)}`;
      const badges = el("an-det-badges");
      badges.appendChild(pill(det.outcome, `lang-tag ag-st-${det.outcome === "success" ? "completed" : det.outcome === "empty" ? "idle" : "failed"}`));
      badges.appendChild(pill(`cache:${det.cache_status}`));
      badges.appendChild(pill(`${det.duration_ms}ms`));
      if (det.feedback_rating) badges.appendChild(pill(`feedback:${det.feedback_rating}`));

      const meta = el("an-det-meta");
      addMetaRow(meta, "Retrieval ID", det.id);
      addMetaRow(meta, "Timestamp", fmtDate(det.completed_at));
      addMetaRow(meta, "Normalized Query", det.normalized_query);
      addMetaRow(meta, "Intent", det.intent);
      addMetaRow(meta, "Agent / Session", `${det.agent_name || "—"} / ${det.session_id ? det.session_id.slice(0, 8) : "—"}`);
      addMetaRow(meta, "Candidates -> Selected", `${det.candidate_count} -> ${det.selected_count} (${det.excluded_count} excluded, ${det.duplicates_suppressed} dedup)`);
      addMetaRow(meta, "Estimated Tokens", `${det.estimated_tokens} / budget ${det.context_budget}`);
      addMetaRow(meta, "Measured Tokens", det.measured_tokens != null ? det.measured_tokens : "Unavailable (not reported)");

      const actions = el("an-det-actions");
      for (const [rating, label] of [
        ["relevant", "Relevant"],
        ["partially_relevant", "Partial"],
        ["irrelevant", "Irrelevant"],
        ["missing_info", "Missing Info"],
      ]) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = `btn btn-sm ${det.feedback_rating === rating ? "btn-primary" : "btn-secondary"}`;
        b.textContent = label;
        b.addEventListener("click", async () => {
          await window.DashboardApi.apiJson(
            `/api/dashboard/projects/${sState.projectId}/analytics/retrievals/${encodeURIComponent(det.id)}/feedback`,
            { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rating }) }
          );
          await Promise.all([loadActiveSection(), openRetrievalInspector(det.id)]);
        });
        actions.appendChild(b);
      }

      const secs = el("an-det-sections");
      const stSec = addSection(secs, "Ranking Pipeline Stages");
      for (const st of rank.pipeline_stages || []) {
        const item = document.createElement("div");
        item.className = "ag-subitem";
        item.textContent = `${st.stage}: in=${st.input_count}, out=${st.output_count}, excluded=${st.excluded_count}${st.duration_ms != null ? ` (${st.duration_ms}ms)` : ""}`;
        stSec.appendChild(item);
      }
      const fRow = document.createElement("div");
      fRow.className = "meta-text mono-text";
      fRow.textContent = `Formula: ${rank.ranking_formula}`;
      stSec.appendChild(fRow);

      const selSec = addSection(secs, `Selected Items & Ranking Evidence (${(det.selected_items || []).length})`);
      for (const it of det.selected_items || []) {
        const box = document.createElement("div");
        box.className = "ag-subitem";
        const t = document.createElement("div");
        t.textContent = `[${it.category}] ${it.title} (score: ${it.relevance_score ?? "—"})`;
        box.appendChild(t);
        if (it.ranking_evidence) {
          const ev = document.createElement("div");
          ev.className = "meta-text mono-text";
          ev.textContent = `bm25=${it.ranking_evidence.bm25_score}, imp=${it.ranking_evidence.importance_normalized}, conf=${it.ranking_evidence.confidence}, fresh=${it.ranking_evidence.freshness}(x${it.ranking_evidence.freshness_weight})`;
          box.appendChild(ev);
        }
        selSec.appendChild(box);
      }

      if ((det.excluded_items || []).length) {
        const exSec = addSection(secs, `Excluded Items (${det.excluded_items.length})`);
        for (const ex of det.excluded_items.slice(0, 8)) {
          const item = document.createElement("div");
          item.className = "meta-text";
          item.textContent = `[${ex.category}] ${ex.title} — ${ex.reason}`;
          exSec.appendChild(item);
        }
      }
    } catch (err) {
      el("an-det-title").textContent = "Failed to load retrieval";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("an-det-sections").appendChild(p);
    }
  }

  async function openPackageInspector(packageId) {
    sState.selectedId = `pkg:${packageId}`;
    const ins = el("an-inspector");
    ins.classList.remove("hidden");
    el("an-det-title").textContent = "Loading context package...";
    clear(el("an-det-badges"));
    clear(el("an-det-meta"));
    clear(el("an-det-actions"));
    clear(el("an-det-sections"));
    try {
      const pkg = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/context-packages/${encodeURIComponent(packageId)}`);
      el("an-det-title").textContent = pkg.task_description || `Package ${pkg.id.slice(0, 8)}`;
      const badges = el("an-det-badges");
      badges.appendChild(pill(pkg.freshness, `lang-tag ag-st-${pkg.invalidated ? "failed" : "completed"}`));
      badges.appendChild(pill(`fp:${pkg.fingerprint}`));
      const meta = el("an-det-meta");
      addMetaRow(meta, "Package ID", pkg.id);
      addMetaRow(meta, "Created", fmtDate(pkg.created_at));
      addMetaRow(meta, "Estimated Tokens", pkg.estimated_tokens);
      addMetaRow(meta, "Actual Tokens", pkg.actual_tokens != null ? pkg.actual_tokens : "Unavailable (not reported)");
      addMetaRow(meta, "Tracked Files", pkg.dependency_files_count);

      const secs = el("an-det-sections");
      const mSec = addSection(secs, `Included Memories (${(pkg.included_memories || []).length})`);
      for (const m of (pkg.included_memories || []).slice(0, 12)) {
        const d = document.createElement("div");
        d.className = "meta-text";
        d.textContent = `[${m.category}] ${m.title}`;
        mSec.appendChild(d);
      }
      const fSec = addSection(secs, `Included Files (${(pkg.included_files || []).length})`);
      for (const f of (pkg.included_files || []).slice(0, 12)) {
        const d = document.createElement("div");
        d.className = "meta-text mono-text";
        d.textContent = f.relative_path;
        fSec.appendChild(d);
      }
    } catch (err) {
      el("an-det-title").textContent = "Failed to load package";
      const p = document.createElement("div");
      p.className = "meta-text";
      p.textContent = err.message;
      el("an-det-sections").appendChild(p);
    }
  }

  function renderRetrievals(items) {
    const list = el("an-list");
    clear(list);
    if (!items.length) {
      setBanner("No retrieval events recorded yet for this project or filter.");
      return;
    }
    setBanner(null);
    for (const r of items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = `know-card${sState.selectedId === r.id ? " selected" : ""}`;

      const top = document.createElement("div");
      top.className = "know-card-top";
      const title = document.createElement("div");
      title.className = "know-card-title";
      title.textContent = r.query_preview || "(empty query)";
      const badges = document.createElement("div");
      badges.className = "know-card-badges";
      badges.appendChild(pill(r.outcome, `lang-tag ag-st-${r.outcome === "success" ? "completed" : r.outcome === "empty" ? "idle" : "failed"}`));
      badges.appendChild(pill(`cache:${r.cache_status}`));
      badges.appendChild(pill(`${r.duration_ms}ms`));
      badges.appendChild(pill(`~${r.estimated_tokens} tok`));
      if (r.feedback_rating) badges.appendChild(pill(r.feedback_rating));
      top.appendChild(title);
      top.appendChild(badges);
      card.appendChild(top);

      const prev = document.createElement("div");
      prev.className = "know-card-preview";
      prev.textContent = `Selected: ${r.selected_count}/${r.candidate_count} (${r.memory_count} memories, ${r.file_count} files) • Intent: ${r.intent || "general"}`;
      card.appendChild(prev);

      const meta = document.createElement("div");
      meta.className = "know-card-meta";
      const idSpan = document.createElement("span");
      idSpan.textContent = `fp:${r.query_fingerprint} • ${r.agent_name || "direct/mcp"}`;
      const tsSpan = document.createElement("span");
      tsSpan.textContent = fmtDate(r.completed_at);
      meta.appendChild(idSpan);
      meta.appendChild(tsSpan);
      card.appendChild(meta);
      card.addEventListener("click", () => openRetrievalInspector(r.id));
      list.appendChild(card);
    }
  }

  function renderOverviewPanel() {
    const list = el("an-list");
    clear(list);
    setBanner(null);
    const ov = sState.overview;
    if (!ov) {
      setBanner("No analytics overview available.");
      return;
    }
    const panel = document.createElement("div");
    panel.className = "panel";
    const s1 = addSection(panel, "Retrieval Activity");
    const ra = ov.retrieval_activity || {};
    addMetaRow(s1, "Total / Successful / Empty / Failed", `${ra.total_requests} / ${ra.successful} / ${ra.empty} / ${ra.failed}`);
    addMetaRow(s1, "Unique Query Fingerprints", ra.unique_queries);
    addMetaRow(s1, "Latency (Avg / Median / P95)", `${ra.avg_latency_ms}ms / ${ra.median_latency_ms}ms / ${ra.p95_latency_ms}ms`);

    const s2 = addSection(panel, "Context Preparation & Caching");
    const cp = ov.context_preparation || {};
    addMetaRow(s2, "Packages (Total / Invalidated)", `${cp.total_packages} / ${cp.invalidated_packages}`);
    addMetaRow(s2, "Cache Hits / Misses / Hit Ratio", `${cp.cache_hits} / ${cp.cache_misses} / ${Math.round((cp.cache_hit_ratio || 0) * 100)}%`);
    addMetaRow(s2, "Avg Package Tokens / Memories / Files", `${cp.avg_package_tokens} / ${cp.avg_memories_retrieved} / ${cp.avg_files_included}`);

    const s3 = addSection(panel, "Token Efficiency (Estimated vs Measured)");
    const ta = ov.token_analytics || {};
    addMetaRow(s3, "Estimated Indexed Knowledge Tokens", ta.estimated_indexed_tokens);
    addMetaRow(s3, "Estimated Tokens Prepared", ta.estimated_tokens_prepared);
    addMetaRow(s3, "Estimated Compression Delta", ta.estimated_tokens_saved);
    addMetaRow(s3, "Agent-Reported Tokens Injected", ta.measured_tokens_injected != null ? ta.measured_tokens_injected : "Unavailable");
    addMetaRow(s3, "Agent-Reported Tokens Consumed", ta.measured_tokens_consumed != null ? ta.measured_tokens_consumed : "Unavailable");
    addMetaRow(s3, "Measured Tokens Saved", ta.measured_tokens_saved != null ? ta.measured_tokens_saved : "Unavailable (no baseline)");
    list.appendChild(panel);
    el("an-pagination")?.classList.add("hidden");
  }

  async function loadActiveSection() {
    if (!sState.projectId) return;
    if (sState.section === "overview") {
      renderOverviewPanel();
      return;
    }
    setBanner(`Loading ${sState.section}...`);
    const params = new URLSearchParams();
    params.set("limit", String(sState.limit));
    params.set("offset", String(sState.offset));
    if (sState.search) params.set("search", sState.search);
    if (sState.outcome) params.set("outcome", sState.outcome);
    if (sState.cacheStatus) params.set("cache_status", sState.cacheStatus);

    try {
      if (sState.section === "retrievals") {
        const data = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/retrievals?${params.toString()}`);
        sState.total = data.total || 0;
        sState.hasMore = Boolean(data.has_more);
        renderRetrievals(data.items || []);
        renderPagination();
      } else if (sState.section === "packages") {
        const data = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/context-packages?${params.toString()}`);
        sState.total = data.total || 0;
        sState.hasMore = Boolean(data.has_more);
        const list = el("an-list");
        clear(list);
        if (!(data.items || []).length) {
          setBanner("No cached context packages generated yet.");
        } else {
          setBanner(null);
          for (const p of data.items) {
            const card = document.createElement("button");
            card.type = "button";
            card.className = "know-card";
            const top = document.createElement("div");
            top.className = "know-card-top";
            const title = document.createElement("div");
            title.className = "know-card-title";
            title.textContent = p.task_description || p.fingerprint;
            const badges = document.createElement("div");
            badges.className = "know-card-badges";
            badges.appendChild(pill(p.freshness, `lang-tag ag-st-${p.invalidated ? "failed" : "completed"}`));
            badges.appendChild(pill(`~${p.estimated_tokens} tok`));
            badges.appendChild(pill(`${p.dependency_files_count} files`));
            top.appendChild(title);
            top.appendChild(badges);
            card.appendChild(top);
            card.addEventListener("click", () => openPackageInspector(p.id));
            list.appendChild(card);
          }
        }
        renderPagination();
      } else if (sState.section === "quality") {
        const q = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/quality`);
        const list = el("an-list");
        clear(list);
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const sec = addSection(panel, `Search Quality Indicators (${q.total_evaluated} evaluated)`);
        addMetaRow(sec, "Zero-Result Retrievals", q.zero_result_count);
        addMetaRow(sec, "Low-Confidence Only Retrievals", q.low_confidence_only_count);
        addMetaRow(sec, "Slow Queries (>100ms)", q.slow_query_count);
        addMetaRow(sec, "Budget-Exhausted Retrievals", q.budget_exhausted_count);
        addMetaRow(sec, "Duplicate-Heavy Retrievals", q.duplicate_heavy_count);
        addMetaRow(sec, "Stale-Provenance Retrievals", q.stale_provenance_retrievals);
        addMetaRow(sec, "Feedback Summary", JSON.stringify(q.feedback_summary || {}));
        list.appendChild(panel);
        el("an-pagination")?.classList.add("hidden");
      } else {
        const [perf, tok] = await Promise.all([
          window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/performance`),
          window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/tokens`),
        ]);
        const list = el("an-list");
        clear(list);
        setBanner(null);
        const panel = document.createElement("div");
        panel.className = "panel";
        const pSec = addSection(panel, "Latency Breakdown & Bottlenecks");
        addMetaRow(pSec, "Sample Count", perf.sample_count);
        addMetaRow(pSec, "Avg / Median / P95", `${perf.avg_latency_ms}ms / ${perf.median_latency_ms}ms / ${perf.p95_latency_ms}ms`);
        addMetaRow(pSec, "Stage Averages (FTS / Ranking / Assembly)", `${perf.stage_averages_ms?.fts_ms ?? 0}ms / ${perf.stage_averages_ms?.ranking_ms ?? 0}ms / ${perf.stage_averages_ms?.assembly_ms ?? 0}ms`);
        const benchBtn = document.createElement("button");
        benchBtn.type = "button";
        benchBtn.className = "btn btn-secondary btn-sm";
        benchBtn.textContent = "Run Explicit Benchmark (5x)";
        benchBtn.addEventListener("click", async () => {
          benchBtn.disabled = true;
          benchBtn.textContent = "Running...";
          const b = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/benchmarks/run`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ query: sState.search || "architecture overview" }),
          });
          addMetaRow(pSec, "Last Benchmark (min/median/max)", `${b.min_ms}ms / ${b.median_ms}ms / ${b.max_ms}ms`);
          benchBtn.disabled = false;
          benchBtn.textContent = "Run Explicit Benchmark (5x)";
        });
        pSec.appendChild(benchBtn);

        const tSec = addSection(panel, "Token Efficiency (Estimated vs Measured)");
        addMetaRow(tSec, "Estimated Tokens Prepared", tok.estimated_tokens_prepared);
        addMetaRow(tSec, "Estimated Compression Delta", tok.estimated_tokens_saved);
        addMetaRow(tSec, "Agent-Reported Tokens Injected", tok.measured_tokens_injected != null ? tok.measured_tokens_injected : "Unavailable");
        addMetaRow(tSec, "Agent-Reported Tokens Consumed", tok.measured_tokens_consumed != null ? tok.measured_tokens_consumed : "Unavailable");
        const note = document.createElement("div");
        note.className = "meta-text";
        note.textContent = tok.distinction_note || "";
        tSec.appendChild(note);
        list.appendChild(panel);
        el("an-pagination")?.classList.add("hidden");
      }
    } catch (err) {
      clear(el("an-list"));
      setBanner(`Failed to load ${sState.section}: ${err.message}`, true);
    }
  }

  function switchSection(section) {
    sState.section = section;
    sState.offset = 0;
    for (const tab of document.querySelectorAll("#analytics-view .know-tab")) {
      tab.classList.toggle("active", tab.dataset.section === section);
    }
    loadActiveSection();
  }

  function applyPresentationMode(mode) {
    sState.mode = mode === "table" ? "table" : "graph";
    const graphStage = el("an-graph-stage");
    const tableStage = el("an-table-stage");
    const inspector = el("an-inspector");
    const tableWorkspace = el("an-table-workspace");
    if (graphStage) graphStage.classList.toggle("hidden", sState.mode !== "graph");
    if (tableStage) tableStage.classList.toggle("hidden", sState.mode !== "table");
    if (inspector) {
      if (sState.mode === "graph" && graphStage) {
        inspector.classList.add("arch-detail-overlay");
        graphStage.appendChild(inspector);
      } else if (tableWorkspace) {
        inspector.classList.remove("arch-detail-overlay");
        tableWorkspace.appendChild(inspector);
      }
    }
    if (sState.mode === "graph" && sState.graphCtrl) {
      loadGraph();
    }
  }

  async function loadGraph() {
    if (!sState.projectId || !sState.graphCtrl) return;
    const pid = sState.projectId;
    const params = new URLSearchParams({ limit: "200", offset: "0" });
    if (sState.search) params.set("query", sState.search);
    if (sState.outcome) params.set("outcome", sState.outcome);
    if (sState.cacheStatus) params.set("cache_status", sState.cacheStatus);
    try {
      sState.graphCtrl.showBanner(null);
      const res = await window.DashboardApi.apiJson(`/api/dashboard/projects/${pid}/analytics/retrievals?${params.toString()}`);
      const items = res.items || [];
      const nodes = [];
      const edges = [];
      const nodeIds = new Set();

      const addNode = (n) => {
        if (!nodeIds.has(n.id)) {
          nodeIds.add(n.id);
          nodes.push(n);
        }
      };

      for (const r of items) {
        const retId = r.id || r.retrieval_id;
        if (!retId) continue;
        const rid = `ret:${retId}`;
        const intent = r.intent || r.query_intent || "general";
        const intentId = `intent:${intent}`;
        const isHit = r.cache_status === "hit" || Boolean(r.cache_hit);
        const cacheKey = isHit ? "cache:hit" : "cache:miss";
        const qText = r.query_preview || r.normalized_query || r.query || retId.slice(0, 8);
        addNode({
          id: rid,
          kind: "retrieval",
          rawId: retId,
          title: qText,
          label: qText.slice(0, 32),
          outcome: r.outcome || "success",
          latency_ms: r.duration_ms ?? r.latency_ms,
          token_count: r.measured_tokens ?? r.estimated_tokens ?? r.actual_tokens ?? 0,
          result_count: r.selected_count ?? r.result_count ?? 0,
          cache_hit: isHit,
          degree: 0,
        });
        addNode({
          id: intentId,
          kind: "intent",
          rawId: intent,
          title: `Intent: ${intent}`,
          label: intent,
          degree: 0,
        });
        edges.push({ source: rid, target: intentId, relation_type: "classified_intent" });

        addNode({
          id: cacheKey,
          kind: "cache",
          rawId: cacheKey,
          title: isHit ? "Cache Hit" : "Cache Miss",
          label: isHit ? "Cache Hit" : "Cache Miss",
          cache_hit: isHit,
          degree: 0,
        });
        edges.push({ source: rid, target: cacheKey, relation_type: "cache_state" });
      }

      const deg = new Map();
      for (const e of edges) {
        deg.set(e.source, (deg.get(e.source) || 0) + 1);
        deg.set(e.target, (deg.get(e.target) || 0) + 1);
      }
      for (const n of nodes) n.degree = deg.get(n.id) || 0;
      sState.graphCtrl.setData(nodes, edges, `${items.length} queries · ${nodes.length} nodes · ${edges.length} links`);
    } catch (err) {
      sState.graphCtrl.showBanner(`Failed to load analytics graph: ${err.message}`, true);
    }
  }

  let searchTimer = null;
  function bindControls() {
    if (window.GraphShared) {
      sState.modeToggle = window.GraphShared.createModeToggle({
        viewKey: "analytics",
        container: el("an-mode-toggle"),
        onChange: (mode) => applyPresentationMode(mode),
      });
      sState.mode = sState.modeToggle.getMode();
      sState.graphCtrl = window.GraphShared.createGraphController({
        canvasId: "an-canvas",
        tooltipId: "an-tooltip",
        emptyId: "an-empty",
        bannerId: "an-banner",
        statsId: "an-graph-stats",
        zoomInId: "an-zoom-in",
        zoomOutId: "an-zoom-out",
        fitId: "an-btn-fit",
        resetId: "an-btn-reset",
        searchInputId: "an-graph-search",
        layout: "force",
        nodeColor: (n) => {
          if (n.kind === "intent") return "#A855F7";
          if (n.kind === "cache") return n.cache_hit ? "#22C55E" : "#64748B";
          if (n.outcome === "failed") return "#EF4444";
          if (n.outcome === "empty") return "#EAB308";
          return "#00D5F2";
        },
        edgeStyle: (e, isActive, isDimmed) => ({
          color: isActive
            ? "rgba(0, 213, 242, 0.9)"
            : isDimmed
            ? "rgba(148, 163, 184, 0.06)"
            : e.relation_type === "classified_intent"
            ? "rgba(168, 85, 247, 0.35)"
            : "rgba(34, 197, 94, 0.28)",
          width: isActive ? 1.8 : 1.0,
          directed: true,
        }),
        searchText: (n) => `${n.title} ${n.kind} ${n.outcome || ""}`,
        tooltipLines: (n) => ({
          title: n.title,
          subtitle:
            n.kind === "retrieval"
              ? `${n.outcome || "success"} • ${n.result_count ?? 0} results • ${n.latency_ms ?? "—"}ms • ${n.token_count ?? 0} tok`
              : `${n.kind} • ${n.degree || 0} query link(s)`,
        }),
        onSelect: (n) => {
          if (n.kind === "retrieval") {
            openRetrievalInspector(n.rawId);
          }
        },
        onClearSelection: () => {
          sState.selectedId = null;
          el("an-inspector")?.classList.add("hidden");
        },
        onReset: () => {
          sState.selectedId = null;
          sState.search = "";
          sState.outcome = "";
          sState.cacheStatus = "";
          if (el("an-graph-search")) el("an-graph-search").value = "";
          if (el("an-search")) el("an-search").value = "";
          if (el("an-graph-outcome")) el("an-graph-outcome").value = "";
          if (el("an-outcome")) el("an-outcome").value = "";
          if (el("an-graph-cache")) el("an-graph-cache").value = "";
          if (el("an-cache")) el("an-cache").value = "";
          el("an-inspector")?.classList.add("hidden");
          loadActiveSection();
          loadGraph();
        },
      });
    }

    el("an-graph-search")?.addEventListener("input", (e) => {
      sState.search = e.target.value.trim();
      if (el("an-search")) el("an-search").value = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadActiveSection, 220);
    });
    el("an-graph-outcome")?.addEventListener("change", (e) => {
      sState.outcome = e.target.value;
      if (el("an-outcome")) el("an-outcome").value = e.target.value;
      sState.offset = 0;
      loadActiveSection();
      loadGraph();
    });
    el("an-graph-cache")?.addEventListener("change", (e) => {
      sState.cacheStatus = e.target.value;
      if (el("an-cache")) el("an-cache").value = e.target.value;
      sState.offset = 0;
      loadActiveSection();
      loadGraph();
    });

    for (const tab of document.querySelectorAll("#analytics-view .know-tab")) {
      tab.addEventListener("click", () => switchSection(tab.dataset.section));
    }
    el("an-search")?.addEventListener("input", (e) => {
      sState.search = e.target.value.trim();
      if (el("an-graph-search")) el("an-graph-search").value = e.target.value;
      sState.graphCtrl?.setSearchTerm(sState.search);
      sState.offset = 0;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        loadActiveSection();
        if (sState.mode === "graph") loadGraph();
      }, 220);
    });
    el("an-outcome")?.addEventListener("change", (e) => {
      sState.outcome = e.target.value;
      if (el("an-graph-outcome")) el("an-graph-outcome").value = e.target.value;
      sState.offset = 0;
      loadActiveSection();
      if (sState.mode === "graph") loadGraph();
    });
    el("an-cache")?.addEventListener("change", (e) => {
      sState.cacheStatus = e.target.value;
      if (el("an-graph-cache")) el("an-graph-cache").value = e.target.value;
      sState.offset = 0;
      loadActiveSection();
      if (sState.mode === "graph") loadGraph();
    });
    el("an-btn-diag")?.addEventListener("click", async () => {
      if (!sState.projectId) return;
      const q = (el("an-search")?.value || el("an-graph-search")?.value || "").trim() || "architecture overview";
      const ins = el("an-inspector");
      ins.classList.remove("hidden");
      el("an-det-title").textContent = `Diagnostic: ${q}`;
      clear(el("an-det-badges"));
      clear(el("an-det-meta"));
      clear(el("an-det-actions"));
      clear(el("an-det-sections"));
      try {
        const res = await window.DashboardApi.apiJson(`/api/dashboard/projects/${sState.projectId}/analytics/diagnostics/run`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: q, record: false }),
        });
        el("an-det-badges").appendChild(pill(`intent:${res.query_plan?.intent || "general"}`));
        el("an-det-badges").appendChild(pill(`${res.context_retrieval_latency_ms}ms`));
        el("an-det-badges").appendChild(pill(`~${res.estimated_token_count} tok`));
        el("an-det-badges").appendChild(pill("unrecorded diagnostic"));
        const stSec = addSection(el("an-det-sections"), "Pipeline Stages");
        for (const st of res.pipeline_stages || []) {
          const item = document.createElement("div");
          item.className = "ag-subitem";
          item.textContent = `${st.stage}: in=${st.input_count}, out=${st.output_count}, excluded=${st.excluded_count}`;
          stSec.appendChild(item);
        }
        const selSec = addSection(el("an-det-sections"), `Matched Candidates (${(res.selected_items || []).length})`);
        for (const it of (res.selected_items || []).slice(0, 12)) {
          const item = document.createElement("div");
          item.className = "ag-subitem";
          item.textContent = `[${it.category}] ${it.title} (score: ${it.relevance_score ?? "—"})`;
          selSec.appendChild(item);
        }
      } catch (err) {
        setBanner(`Diagnostic failed: ${err.message}`, true);
      }
    });
    el("an-prev-page")?.addEventListener("click", () => {
      if (sState.offset > 0) {
        sState.offset = Math.max(0, sState.offset - sState.limit);
        loadActiveSection();
      }
    });
    el("an-next-page")?.addEventListener("click", () => {
      if (sState.hasMore) {
        sState.offset += sState.limit;
        loadActiveSection();
      }
    });
    el("an-det-close")?.addEventListener("click", () => {
      sState.selectedId = null;
      sState.graphCtrl?.selectId(null);
      el("an-inspector").classList.add("hidden");
      loadActiveSection();
    });
  }

  let bound = false;
  window.SearchAnalyticsObservatory = {
    async open(projectId) {
      if (!bound) {
        bindControls();
        bound = true;
      }
      sState.projectId = projectId;
      sState.offset = 0;
      const proj = (window.DashboardApi?.state?.projects || []).find((p) => p.id === projectId);
      const pillEl = el("an-project-pill");
      if (pillEl) pillEl.textContent = proj ? proj.name : projectId.slice(0, 8);
      try {
        const ov = await window.DashboardApi.apiJson(`/api/dashboard/projects/${projectId}/analytics/overview`);
        renderStats(ov);
      } catch {
        renderStats(null);
      }
      applyPresentationMode(sState.mode);
      await loadActiveSection();
    },
    clear() {
      sState.projectId = null;
      sState.selectedId = null;
      sState.graphCtrl?.clear();
      clear(el("an-list"));
      clear(el("an-stats"));
      el("an-inspector")?.classList.add("hidden");
      setBanner(null);
    },
  };
})();
