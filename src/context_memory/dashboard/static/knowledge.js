window.KnowledgeExplorer = (function () {
  const CATEGORY_COLORS = {
    Architecture: "#00D5F2",
    Implementation: "#38BDF8",
    Constraints: "#EAB308",
    Decisions: "#F43F5E",
    Dependencies: "#A855F7",
    Errors: "#EF4444",
    Conventions: "#22C55E",
  };

  const state = {
    projectId: null,
    nodes: [],
    edges: [],
    positions: new Map(),
    communities: new Map(),
    communityCount: 0,
    selectedNodeId: null,
    selectedDetail: null,
    selectedRels: null,
    hoverNodeId: null,
    searchTerm: "",
    category: "",
    origin: "all",
    status: "",
    formMode: null, // "create" | "edit" | null
    editingId: null,
    transform: { x: 0, y: 0, scale: 1 },
    dragging: false,
    dragMoved: false,
    dragStart: { x: 0, y: 0 },
    bound: false,
    rafPending: false,
    loadSeq: 0,
    metrics: { nodeCount: 0, edgeCount: 0, layoutMs: 0, labelMs: 0 },
  };

  function $(id) {
    return document.getElementById(id);
  }

  function engine() {
    return (window.ArchitectureExplorer && window.ArchitectureExplorer._internals) || null;
  }

  async function apiJson(url, options) {
    const resp = await fetch(url, options);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
    return data;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
  }

  function nodeColor(node) {
    return CATEGORY_COLORS[node.category] || "#94A3B8";
  }

  function nodeRadius(node, isSelected) {
    const deg = Math.max(0, Number(node.degree) || 0);
    const imp = Math.max(1, Number(node.importance) || 3);
    const base = 4.4 + Math.sqrt(deg) * 1.45 + (imp - 1) * 0.45;
    return Math.min(18, isSelected ? base + 2.5 : base);
  }

  function showBanner(msg, isError) {
    const banner = $("know-banner");
    if (!banner) return;
    if (!msg) {
      banner.classList.add("hidden");
      banner.textContent = "";
      return;
    }
    banner.textContent = msg;
    banner.classList.toggle("is-error", !!isError);
    banner.classList.remove("hidden");
  }

  function resizeCanvas() {
    const canvas = $("know-canvas");
    if (!canvas || !canvas.parentElement) return;
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(300, Math.floor(rect.width * dpr));
    canvas.height = Math.max(260, Math.floor(rect.height * dpr));
  }

  function scheduleDraw() {
    if (state.rafPending) return;
    state.rafPending = true;
    requestAnimationFrame(() => {
      state.rafPending = false;
      draw();
    });
  }

  function fitView() {
    const canvas = $("know-canvas");
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;
    if (!state.nodes.length) {
      state.transform = { x: w / 2, y: h / 2, scale: 1 };
      scheduleDraw();
      return;
    }

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of state.nodes) {
      const p = state.positions.get(n.id);
      if (!p) continue;
      const r = nodeRadius(n, false) + 18;
      if (p.x - r < minX) minX = p.x - r;
      if (p.x + r > maxX) maxX = p.x + r;
      if (p.y - r < minY) minY = p.y - r;
      if (p.y + r > maxY) maxY = p.y + r;
    }
    if (!Number.isFinite(minX)) {
      state.transform = { x: w / 2, y: h / 2, scale: 1 };
      scheduleDraw();
      return;
    }
    const eng = engine();
    const box = eng ? eng.getUsableViewport(w, h) : { left: 16, top: 56, width: Math.max(120, w - 32), height: Math.max(120, h - 96) };
    const spanX = Math.max(60, maxX - minX);
    const spanY = Math.max(60, maxY - minY);
    const scale = Math.max(0.18, Math.min(2.2, Math.min(box.width / spanX, box.height / spanY) * 0.92));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    state.transform = {
      x: box.left + box.width / 2 - cx * scale,
      y: box.top + box.height / 2 - cy * scale,
      scale,
    };
    scheduleDraw();
  }

  function applyZoomAtCenter(factor) {
    const canvas = $("know-canvas");
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const cx = canvas.width / (2 * dpr);
    const cy = canvas.height / (2 * dpr);
    const nextScale = Math.max(0.15, Math.min(4.0, state.transform.scale * factor));
    const ratio = nextScale / state.transform.scale;
    state.transform.x = cx - (cx - state.transform.x) * ratio;
    state.transform.y = cy - (cy - state.transform.y) * ratio;
    state.transform.scale = nextScale;
    scheduleDraw();
  }

  function computeLayout() {
    const canvas = $("know-canvas");
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;
    const eng = engine();
    if (!eng) return;

    const t0 = performance.now();
    eng.buildAdjacency(state.nodes, state.edges);
    eng.assignCommunities(state.nodes, state.edges);
    state.communities = new Map(eng.archState.communities);
    state.communityCount = new Set(state.communities.values()).size;
    state.positions = eng.layoutNodes(state.nodes, state.edges, w, h);
    state.metrics.layoutMs = Math.round((performance.now() - t0) * 10) / 10;
  }

  function draw() {
    const canvas = $("know-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#0D1014";
    ctx.fillRect(0, 0, w, h);

    if (!state.nodes.length) {
      ctx.restore();
      return;
    }

    const { x: tx, y: ty, scale } = state.transform;
    const selectedId = state.selectedNodeId;
    const hoverId = state.hoverNodeId;
    const term = state.searchTerm.toLowerCase();

    const connectedIds = new Set();
    if (selectedId) {
      connectedIds.add(selectedId);
      for (const e of state.edges) {
        if (e.source === selectedId) connectedIds.add(e.target);
        if (e.target === selectedId) connectedIds.add(e.source);
      }
    }

    const searchMatches = new Set();
    if (term) {
      for (const n of state.nodes) {
        const hay = `${n.title} ${n.category} ${(n.source_files || []).join(" ")}`.toLowerCase();
        if (hay.includes(term)) searchMatches.add(n.id);
      }
    }

    ctx.save();
    ctx.translate(tx, ty);
    ctx.scale(scale, scale);

    // Subtle community halos when <= 1200 nodes
    if (state.nodes.length <= 1200 && state.communityCount > 1) {
      const clusters = new Map();
      for (const n of state.nodes) {
        if ((n.degree || 0) === 0) continue;
        const cid = state.communities.get(n.id);
        const p = state.positions.get(n.id);
        if (cid === undefined || !p) continue;
        if (!clusters.has(cid)) clusters.set(cid, []);
        clusters.get(cid).push(p);
      }
      for (const pts of clusters.values()) {
        if (pts.length < 2) continue;
        let cx = 0, cy = 0;
        for (const p of pts) { cx += p.x; cy += p.y; }
        cx /= pts.length;
        cy /= pts.length;
        let maxR = 24;
        for (const p of pts) {
          const d = Math.hypot(p.x - cx, p.y - cy) + 22;
          if (d > maxR) maxR = d;
        }
        ctx.beginPath();
        ctx.arc(cx, cy, maxR, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(0, 213, 242, 0.025)";
        ctx.fill();
        ctx.strokeStyle = "rgba(0, 213, 242, 0.08)";
        ctx.lineWidth = 1 / scale;
        ctx.stroke();
      }
    }

    // Draw edges
    const denseMode = state.edges.length > 2500;
    for (const e of state.edges) {
      const p1 = state.positions.get(e.source);
      const p2 = state.positions.get(e.target);
      if (!p1 || !p2) continue;
      const isActiveEdge = selectedId && (e.source === selectedId || e.target === selectedId);
      if (denseMode && !isActiveEdge && selectedId) continue;

      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);

      if (isActiveEdge) {
        ctx.strokeStyle = e.origin === "explicit_relation" ? "rgba(244, 63, 94, 0.9)" : "rgba(0, 213, 242, 0.78)";
        ctx.lineWidth = 1.8 / scale;
      } else if (selectedId) {
        ctx.strokeStyle = "rgba(148, 163, 184, 0.05)";
        ctx.lineWidth = 0.7 / scale;
      } else if (e.origin === "explicit_relation") {
        ctx.strokeStyle = "rgba(244, 63, 94, 0.35)";
        ctx.lineWidth = 1.1 / scale;
      } else {
        ctx.strokeStyle = denseMode ? "rgba(148, 163, 184, 0.1)" : "rgba(148, 163, 184, 0.2)";
        ctx.lineWidth = 0.85 / scale;
      }
      ctx.stroke();
    }

    // Draw nodes
    const labelCandidates = [];
    for (const n of state.nodes) {
      const p = state.positions.get(n.id);
      if (!p) continue;
      const isSelected = n.id === selectedId;
      const isHovered = n.id === hoverId;
      const isNeighbor = selectedId && connectedIds.has(n.id);
      const isSearchHit = term && searchMatches.has(n.id);
      const dimmed =
        (selectedId && !isNeighbor) ||
        (term && !isSearchHit && !isSelected && !isNeighbor);

      const r = nodeRadius(n, isSelected);
      const color = nodeColor(n);

      ctx.globalAlpha = dimmed ? 0.14 : 1.0;

      // Explicit memory outer ring indicator
      if (n.record_kind === "explicit") {
        ctx.beginPath();
        ctx.arc(p.x, p.y, r + 3.2 / Math.max(0.6, Math.sqrt(scale)), 0, Math.PI * 2);
        ctx.strokeStyle = isSelected ? "#FFFFFF" : "rgba(248, 250, 252, 0.85)";
        ctx.lineWidth = 1.4 / Math.max(0.6, Math.sqrt(scale));
        ctx.stroke();
      }

      if (isSelected || isHovered || isSearchHit) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, r + 5 / Math.max(0.6, Math.sqrt(scale)), 0, Math.PI * 2);
        ctx.fillStyle = isSelected ? "rgba(0, 213, 242, 0.25)" : "rgba(250, 204, 21, 0.2)";
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = isSelected ? "#FFFFFF" : "#0D1014";
      ctx.lineWidth = (isSelected ? 2 : 1) / Math.max(0.6, Math.sqrt(scale));
      ctx.stroke();

      // Stale / warning subtle indicator
      if (n.status_badge && n.status_badge !== "current_evidence" && !dimmed) {
        ctx.beginPath();
        ctx.arc(p.x + r * 0.65, p.y - r * 0.65, Math.max(2.2, r * 0.28), 0, Math.PI * 2);
        ctx.fillStyle = "#D29922";
        ctx.fill();
      }

      if (!dimmed && (isSelected || isHovered || isNeighbor || isSearchHit || scale > 0.72 || (n.degree || 0) >= 2)) {
        const rawLabel = n.label || n.title || "";
        labelCandidates.push({
          node: n,
          label: rawLabel.length > 34 ? rawLabel.slice(0, 33) + "…" : rawLabel,
          isSelected,
          isHovered,
          prio: isSelected ? 1000 : isHovered ? 900 : isSearchHit ? 800 : isNeighbor ? 700 : (n.degree || 0) * 10 + (n.importance || 3),
        });
      }
    }

    ctx.globalAlpha = 1.0;

    // Collision-free label placement using ArchitectureExplorer spatial grid
    const eng = engine();
    const lt0 = performance.now();
    if (eng && eng.placeLabels) {
      const placed = eng.placeLabels(labelCandidates, state.nodes, state.positions, scale, (txt, fs) => {
        ctx.font = `${fs}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
        return ctx.measureText(txt).width;
      });
      for (const pl of placed) {
        ctx.font = `${pl.fontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
        ctx.fillStyle = pl.isSelected ? "#FFFFFF" : "rgba(226, 232, 240, 0.9)";
        ctx.textAlign = pl.align || "center";
        ctx.textBaseline = "middle";
        ctx.fillText(pl.label, pl.lx, pl.ly);
      }
    }
    state.metrics.labelMs = Math.round((performance.now() - lt0) * 10) / 10;

    ctx.restore();
    ctx.restore();
  }

  function hitTest(clientX, clientY) {
    const canvas = $("know-canvas");
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    const wx = (sx - state.transform.x) / state.transform.scale;
    const wy = (sy - state.transform.y) / state.transform.scale;

    let best = null;
    let bestDist = Infinity;
    for (const n of state.nodes) {
      const p = state.positions.get(n.id);
      if (!p) continue;
      const r = nodeRadius(n, n.id === state.selectedNodeId) + 5 / state.transform.scale;
      const d = Math.hypot(p.x - wx, p.y - wy);
      if (d <= r && d < bestDist) {
        best = n;
        bestDist = d;
      }
    }
    return best;
  }

  function updateTooltip(node, clientX, clientY) {
    const tip = $("know-tooltip");
    if (!tip) return;
    if (!node) {
      tip.classList.add("hidden");
      return;
    }
    const wrapRect = $("know-canvas").parentElement.getBoundingClientRect();
    tip.innerHTML = "";
    const title = document.createElement("div");
    title.style.fontWeight = "600";
    title.textContent = node.title;
    const sub = document.createElement("div");
    sub.className = "meta-text";
    sub.textContent = `${node.category} • ${node.record_kind} • ${node.degree} link(s) • ${node.source_count} file(s)`;
    tip.append(title, sub);
    tip.style.left = `${Math.min(wrapRect.width - 240, Math.max(12, clientX - wrapRect.left + 12))}px`;
    tip.style.top = `${Math.min(wrapRect.height - 64, Math.max(12, clientY - wrapRect.top + 12))}px`;
    tip.classList.remove("hidden");
  }

  async function selectNode(memoryId) {
    if (!state.projectId || !memoryId) return;
    state.selectedNodeId = memoryId;
    state.formMode = null;
    scheduleDraw();

    try {
      const [detail, rels] = await Promise.all([
        apiJson(`/api/dashboard/projects/${state.projectId}/knowledge/${memoryId}`),
        apiJson(`/api/dashboard/projects/${state.projectId}/knowledge/${memoryId}/relationships`),
      ]);
      state.selectedDetail = detail;
      state.selectedRels = rels;
      renderDetailInspector(detail, rels);
    } catch (err) {
      showBanner(`Failed to load knowledge details: ${err.message}`, true);
    }
  }

  function clearSelection() {
    state.selectedNodeId = null;
    state.selectedDetail = null;
    state.selectedRels = null;
    state.formMode = null;
    $("know-inspector")?.classList.add("hidden");
    $("know-detail-view")?.classList.add("hidden");
    $("know-form-view")?.classList.add("hidden");
    $("know-delete-confirm")?.classList.add("hidden");
    scheduleDraw();
  }

  function renderDetailInspector(detail, rels) {
    $("know-inspector").classList.remove("hidden");
    $("know-detail-view").classList.remove("hidden");
    $("know-form-view").classList.add("hidden");
    $("know-delete-confirm").classList.add("hidden");

    $("know-det-title").textContent = detail.title;

    const badges = $("know-det-badges");
    badges.innerHTML = "";
    const pillData = [
      { text: detail.record_kind === "extracted" ? "Extracted" : "Explicit", cls: "mono-pill" },
      { text: detail.category, cls: "lang-tag" },
      { text: detail.status_badge.replace(/_/g, " "), cls: `status-pill ${detail.status_badge === "current_evidence" ? "status-ok" : "status-warn"}` },
    ];
    for (const b of pillData) {
      const span = document.createElement("span");
      span.className = b.cls;
      span.textContent = b.text;
      badges.appendChild(span);
    }

    const meta = $("know-det-meta");
    meta.innerHTML = `
      <div class="kv-label">Origin: <span class="mono-text">${detail.source_type}</span> • Confidence: <span class="mono-text">${detail.confidence}</span> • Importance: <span class="mono-text">${detail.importance}/5</span></div>
      <div class="kv-label">Created: <span class="mono-text">${formatTime(detail.created_at)}</span></div>
      <div class="kv-label">Modified: <span class="mono-text">${formatTime(detail.updated_at)}</span></div>
    `;

    const isExplicit = detail.record_kind === "explicit";
    $("know-det-actions").classList.toggle("hidden", !isExplicit);

    $("know-det-content").textContent = detail.content || "";

    const srcRoot = $("know-det-sources");
    srcRoot.innerHTML = "";
    const sources = detail.sources || [];
    if (!sources.length) {
      const empty = document.createElement("div");
      empty.className = "meta-text";
      empty.textContent = "No source files recorded.";
      srcRoot.appendChild(empty);
    } else {
      for (const s of sources) {
        const chip = document.createElement("div");
        chip.className = "dep-chip";
        const pathTxt = s.relative_path || s.file_id || "(unlinked path)";
        const hashTxt = s.source_hash ? ` • hash:${s.source_hash.slice(0, 8)}` : "";
        const matchTxt = s.hash_matches === false ? " [STALE HASH]" : "";
        chip.textContent = `${pathTxt}${hashTxt}${matchTxt}`;
        srcRoot.appendChild(chip);
      }
    }

    const relRoot = $("know-det-related");
    relRoot.innerHTML = "";
    const related = (rels && rels.related_memories) || [];
    if (!related.length) {
      const empty = document.createElement("div");
      empty.className = "meta-text";
      empty.textContent = "No related knowledge entries.";
      relRoot.appendChild(empty);
    } else {
      for (const rm of related) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "dep-chip";
        btn.style.cursor = "pointer";
        btn.style.textAlign = "left";
        btn.textContent = `${rm.title} (${rm.relation_type})`;
        btn.addEventListener("click", () => selectNode(rm.id));
        relRoot.appendChild(btn);
      }
    }

    const fbRoot = $("know-det-feedback");
    if (fbRoot) {
      fbRoot.innerHTML = "";
      const fb = detail.feedback || [];
      if (!fb.length) {
        const empty = document.createElement("div");
        empty.className = "meta-text";
        empty.textContent = "No feedback recorded.";
        fbRoot.appendChild(empty);
      } else {
        for (const item of fb) {
          const chip = document.createElement("div");
          chip.className = "dep-chip";
          chip.textContent = `[${item.feedback_type}] ${item.explanation || ""} (${formatTime(item.created_at)})`;
          fbRoot.appendChild(chip);
        }
      }
    }
  }

  function openMemoryForm(mode, existing) {
    state.formMode = mode;
    state.editingId = existing ? existing.id : null;
    $("know-inspector").classList.remove("hidden");
    $("know-detail-view").classList.add("hidden");
    $("know-form-view").classList.remove("hidden");
    $("know-form-error").classList.add("hidden");

    $("know-form-title").textContent = mode === "edit" ? "Edit Explicit Memory" : "New Explicit Memory";
    $("know-f-title").value = existing ? existing.title : "";
    $("know-f-category").value = existing ? existing.category : "Architecture";
    $("know-f-importance").value = existing ? String(existing.importance) : "3";
    $("know-f-confidence").value = existing ? String(existing.confidence) : "0.9";
    $("know-f-content").value = existing ? existing.content : "";
    $("know-f-sources").value = "";
    $("know-f-reason").value = "";
    $("know-f-sources-wrap").classList.toggle("hidden", mode === "edit");
    $("know-f-reason-wrap").classList.toggle("hidden", mode !== "edit");
  }

  function renderCompactList() {
    const list = $("know-list");
    if (!list) return;
    list.innerHTML = "";
    for (const n of state.nodes.slice(0, 200)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `know-compact-item${n.id === state.selectedNodeId ? " active" : ""}`;
      const title = document.createElement("div");
      title.className = "know-compact-title";
      title.textContent = n.title;
      const meta = document.createElement("div");
      meta.className = "know-compact-meta";
      meta.textContent = `${n.category} · ${n.record_kind} · ${n.degree} links`;
      btn.append(title, meta);
      btn.addEventListener("click", () => selectNode(n.id));
      list.appendChild(btn);
    }
  }

  async function loadGraph(projectId) {
    if (!projectId) return;
    const seq = ++state.loadSeq;
    state.projectId = projectId;
    showBanner(null, false);

    const qs = new URLSearchParams();
    if (state.origin && state.origin !== "all") qs.set("origin", state.origin);
    if (state.category) qs.set("category", state.category);
    if (state.status) qs.set("status", state.status);
    if (state.searchTerm) qs.set("q", state.searchTerm);

    try {
      const data = await apiJson(`/api/dashboard/projects/${projectId}/knowledge/graph?${qs.toString()}`);
      if (seq !== state.loadSeq) return;

      state.nodes = (data.nodes || []).map((n) => ({
        ...n,
        file_path: (n.source_files && n.source_files[0])
          ? `${n.source_files[0]}#${n.id}`
          : `${n.category || "knowledge"}/${n.title || n.id}#${n.id}`,
        language: n.category || "knowledge",
      }));
      state.edges = data.edges || [];
      state.metrics.nodeCount = state.nodes.length;
      state.metrics.edgeCount = state.edges.length;

      $("know-graph-stats").textContent = `${state.nodes.length} nodes · ${state.edges.length} edges${data.truncated ? " (truncated)" : ""}`;
      $("know-empty").classList.toggle("hidden", state.nodes.length > 0);

      resizeCanvas();
      computeLayout();
      fitView();
      renderCompactList();
    } catch (err) {
      if (seq !== state.loadSeq) return;
      showBanner(`Failed to load knowledge graph: ${err.message}`, true);
    }
  }

  function bindEvents() {
    if (state.bound) return;
    state.bound = true;

    const canvas = $("know-canvas");
    if (canvas) {
      canvas.addEventListener("mousedown", (e) => {
        state.dragging = true;
        state.dragMoved = false;
        state.dragStart = { x: e.clientX - state.transform.x, y: e.clientY - state.transform.y };
      });
      window.addEventListener("mousemove", (e) => {
        if (state.dragging) {
          const nx = e.clientX - state.dragStart.x;
          const ny = e.clientY - state.dragStart.y;
          if (Math.hypot(nx - state.transform.x, ny - state.transform.y) > 3) state.dragMoved = true;
          state.transform.x = nx;
          state.transform.y = ny;
          scheduleDraw();
          return;
        }
        if ($("knowledge-view")?.classList.contains("hidden")) return;
        const hit = hitTest(e.clientX, e.clientY);
        const nextHover = hit ? hit.id : null;
        if (nextHover !== state.hoverNodeId) {
          state.hoverNodeId = nextHover;
          scheduleDraw();
        }
        canvas.style.cursor = hit ? "pointer" : "grab";
        updateTooltip(hit, e.clientX, e.clientY);
      });
      window.addEventListener("mouseup", (e) => {
        if (!state.dragging) return;
        const moved = state.dragMoved;
        state.dragging = false;
        if (!moved && !$("knowledge-view")?.classList.contains("hidden")) {
          const hit = hitTest(e.clientX, e.clientY);
          if (hit) selectNode(hit.id);
          else if (e.target === canvas) clearSelection();
        }
      });
      canvas.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          const rect = canvas.getBoundingClientRect();
          const mx = e.clientX - rect.left;
          const my = e.clientY - rect.top;
          const factor = e.deltaY < 0 ? 1.12 : 0.89;
          const nextScale = Math.max(0.15, Math.min(4.0, state.transform.scale * factor));
          const ratio = nextScale / state.transform.scale;
          state.transform.x = mx - (mx - state.transform.x) * ratio;
          state.transform.y = my - (my - state.transform.y) * ratio;
          state.transform.scale = nextScale;
          scheduleDraw();
        },
        { passive: false }
      );
    }

    $("know-zoom-in")?.addEventListener("click", () => applyZoomAtCenter(1.22));
    $("know-zoom-out")?.addEventListener("click", () => applyZoomAtCenter(0.8));
    $("know-btn-fit")?.addEventListener("click", fitView);
    $("know-btn-reset")?.addEventListener("click", () => {
      clearSelection();
      state.searchTerm = "";
      state.category = "";
      state.origin = "all";
      state.status = "";
      if ($("know-search-input")) $("know-search-input").value = "";
      if ($("know-category-filter")) $("know-category-filter").value = "";
      if ($("know-origin-filter")) $("know-origin-filter").value = "all";
      if ($("know-status-filter")) $("know-status-filter").value = "";
      loadGraph(state.projectId);
    });

    $("know-search-input")?.addEventListener("input", (e) => {
      state.searchTerm = e.target.value.trim();
      scheduleDraw();
    });
    $("know-search-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadGraph(state.projectId);
    });
    $("know-category-filter")?.addEventListener("change", (e) => {
      state.category = e.target.value;
      loadGraph(state.projectId);
    });
    $("know-origin-filter")?.addEventListener("change", (e) => {
      state.origin = e.target.value;
      loadGraph(state.projectId);
    });
    $("know-status-filter")?.addEventListener("change", (e) => {
      state.status = e.target.value;
      loadGraph(state.projectId);
    });

    $("know-btn-list-toggle")?.addEventListener("click", () => {
      $("know-list-drawer")?.classList.toggle("hidden");
    });
    $("know-list-close")?.addEventListener("click", () => {
      $("know-list-drawer")?.classList.add("hidden");
    });

    $("know-det-close")?.addEventListener("click", clearSelection);
    $("know-btn-new")?.addEventListener("click", () => openMemoryForm("create", null));
    $("know-form-close")?.addEventListener("click", () => {
      if (state.selectedDetail) renderDetailInspector(state.selectedDetail, state.selectedRels);
      else clearSelection();
    });

    $("know-btn-edit")?.addEventListener("click", () => {
      if (state.selectedDetail) openMemoryForm("edit", state.selectedDetail);
    });
    $("know-btn-delete")?.addEventListener("click", () => {
      $("know-delete-confirm")?.classList.remove("hidden");
    });
    $("know-btn-delete-no")?.addEventListener("click", () => {
      $("know-delete-confirm")?.classList.add("hidden");
    });
    $("know-btn-delete-yes")?.addEventListener("click", async () => {
      if (!state.projectId || !state.selectedDetail) return;
      try {
        await apiJson(`/api/dashboard/projects/${state.projectId}/knowledge/memories/${state.selectedDetail.id}`, {
          method: "DELETE",
        });
        clearSelection();
        await loadGraph(state.projectId);
      } catch (err) {
        showBanner(`Delete failed: ${err.message}`, true);
      }
    });

    $("know-form-view")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.projectId) return;
      const errBox = $("know-form-error");
      errBox.classList.add("hidden");
      try {
        const title = $("know-f-title").value.trim();
        const category = $("know-f-category").value;
        const importance = Number($("know-f-importance").value || 3);
        const confidence = Number($("know-f-confidence").value || 0.9);
        const content = $("know-f-content").value.trim();

        let saved;
        if (state.formMode === "edit" && state.editingId) {
          const updateReason = $("know-f-reason").value.trim();
          saved = await apiJson(
            `/api/dashboard/projects/${state.projectId}/knowledge/memories/${state.editingId}`,
            {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ title, category, importance, confidence, content, update_reason: updateReason }),
            }
          );
        } else {
          const sourcePaths = $("know-f-sources")
            .value.split(",")
            .map((s) => s.trim())
            .filter(Boolean);
          saved = await apiJson(`/api/dashboard/projects/${state.projectId}/knowledge/memories`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title, category, importance, confidence, content, source_paths: sourcePaths }),
          });
        }
        await loadGraph(state.projectId);
        if (saved && saved.id) await selectNode(saved.id);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });

    window.addEventListener("resize", () => {
      if (!$("knowledge-view")?.classList.contains("hidden")) {
        resizeCanvas();
        fitView();
      }
    });
  }

  return {
    async open(projectId) {
      bindEvents();
      await loadGraph(projectId);
    },
    clear() {
      state.nodes = [];
      state.edges = [];
      clearSelection();
    },
    getMetrics() {
      return { ...state.metrics };
    },
    _internals: {
      computeLayout,
      fitView,
      state,
    },
  };
})();
