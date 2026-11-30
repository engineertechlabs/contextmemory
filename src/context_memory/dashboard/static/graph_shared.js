"use strict";

window.GraphShared = (() => {
  const MODE_STORAGE_PREFIX = "cm_explorer_mode_";

  function createModeToggle({ viewKey, container, onChange }) {
    if (!container) return { getMode: () => "graph", setMode: () => {}, syncUi: () => {} };
    const storageKey = `${MODE_STORAGE_PREFIX}${viewKey}`;
    let saved = null;
    try {
      saved = window.localStorage.getItem(storageKey);
    } catch {
      saved = null;
    }
    let currentMode = saved === "table" ? "table" : "graph";

    const wrap = document.createElement("div");
    wrap.className = "graph-table-toggle";
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", `${viewKey} presentation mode`);

    const btnGraph = document.createElement("button");
    btnGraph.type = "button";
    btnGraph.className = "gt-btn";
    btnGraph.dataset.mode = "graph";
    btnGraph.textContent = "Graph";

    const btnTable = document.createElement("button");
    btnTable.type = "button";
    btnTable.className = "gt-btn";
    btnTable.dataset.mode = "table";
    btnTable.textContent = "Table";

    wrap.append(btnGraph, btnTable);
    container.appendChild(wrap);

    function syncUi() {
      btnGraph.classList.toggle("active", currentMode === "graph");
      btnTable.classList.toggle("active", currentMode === "table");
      btnGraph.setAttribute("aria-pressed", currentMode === "graph" ? "true" : "false");
      btnTable.setAttribute("aria-pressed", currentMode === "table" ? "true" : "false");
    }

    function setMode(mode, notify = true) {
      const next = mode === "table" ? "table" : "graph";
      currentMode = next;
      try {
        window.localStorage.setItem(storageKey, next);
      } catch {
        // ignore storage errors
      }
      syncUi();
      if (notify && typeof onChange === "function") {
        onChange(next);
      }
    }

    btnGraph.addEventListener("click", () => {
      if (currentMode !== "graph") setMode("graph", true);
    });
    btnTable.addEventListener("click", () => {
      if (currentMode !== "table") setMode("table", true);
    });

    syncUi();
    return {
      getMode: () => currentMode,
      setMode,
      syncUi,
    };
  }

  function createGraphController(config) {
    const gState = {
      nodes: [],
      edges: [],
      positions: new Map(),
      communities: new Map(),
      selectedNodeId: null,
      hoverNodeId: null,
      searchTerm: "",
      transform: { x: 0, y: 0, scale: 1 },
      dragging: false,
      dragMoved: false,
      dragStart: { x: 0, y: 0 },
      bound: false,
      rafPending: false,
      layout: config.layout || "force",
      axisTicks: [],
      laneHeaders: [],
      metrics: { nodeCount: 0, edgeCount: 0, layoutMs: 0 },
    };

    const $ = (id) => (id ? document.getElementById(id) : null);

    function eng() {
      return (window.ArchitectureExplorer && window.ArchitectureExplorer._internals) || null;
    }

    function getRadius(node, isSelected) {
      if (typeof config.nodeRadius === "function") return config.nodeRadius(node, isSelected);
      const deg = Math.max(0, Number(node.degree) || 0);
      const base = 5.2 + Math.sqrt(deg) * 1.5;
      return Math.min(18, isSelected ? base + 2.5 : base);
    }

    function getColor(node) {
      if (typeof config.nodeColor === "function") return config.nodeColor(node);
      return "#00D5F2";
    }

    function showBanner(msg, isError) {
      const banner = $(config.bannerId);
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
      const canvas = $(config.canvasId);
      if (!canvas || !canvas.parentElement) return;
      const rect = canvas.parentElement.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.max(300, Math.floor(rect.width * dpr));
      canvas.height = Math.max(260, Math.floor(rect.height * dpr));
    }

    function scheduleDraw() {
      if (gState.rafPending) return;
      gState.rafPending = true;
      requestAnimationFrame(() => {
        gState.rafPending = false;
        draw();
      });
    }

    function layoutChronological(nodes, width, height) {
      const pos = new Map();
      gState.axisTicks = [];
      gState.laneHeaders = [];
      if (!nodes.length) return pos;

      const e = eng();
      const box = e ? e.getUsableViewport(width, height) : { left: 32, top: 64, width: width - 64, height: height - 110 };
      const getTs = config.chronologicalConfig?.getTimestamp || ((n) => n.timestamp || n.created_at || "");
      const getLane = config.chronologicalConfig?.getLane || ((n) => n.category || "default");
      const laneOrder = config.chronologicalConfig?.laneOrder || [];

      const parsed = nodes.map((n, idx) => {
        const raw = getTs(n);
        const ms = raw ? Date.parse(raw) : NaN;
        return { node: n, ms: Number.isFinite(ms) ? ms : idx * 1000, lane: String(getLane(n) || "other") };
      });

      let minT = Infinity;
      let maxT = -Infinity;
      for (const p of parsed) {
        if (p.ms < minT) minT = p.ms;
        if (p.ms > maxT) maxT = p.ms;
      }
      const spanT = Math.max(1, maxT - minT);

      const lanesSet = new Set(parsed.map((p) => p.lane));
      const lanes = [...lanesSet].sort((a, b) => {
        const ia = laneOrder.indexOf(a);
        const ib = laneOrder.indexOf(b);
        if (ia !== -1 && ib !== -1) return ia - ib;
        if (ia !== -1) return -1;
        if (ib !== -1) return 1;
        return a.localeCompare(b);
      });

      const leftPad = box.left + 90;
      const rightPad = box.left + box.width - 30;
      const usableW = Math.max(260, rightPad - leftPad);
      const topPad = box.top + 34;
      const usableH = Math.max(180, box.height - 64);
      const laneH = usableH / Math.max(1, lanes.length);

      lanes.forEach((ln, idx) => {
        const y = topPad + (idx + 0.5) * laneH;
        gState.laneHeaders.push({ label: ln, y });
      });

      // Place along X by timestamp, with collision-free local spread within lane so every record has its own plot
      const placed = [];
      const minDist = 18;
      const maxOffsetY = Math.max(8, laneH * 0.38);
      for (const item of parsed) {
        const laneIdx = Math.max(0, lanes.indexOf(item.lane));
        const baseY = topPad + (laneIdx + 0.5) * laneH;
        const normX = spanT > 1 ? (item.ms - minT) / spanT : 0.5;
        const baseX = leftPad + normX * usableW;

        let x = baseX;
        let y = baseY;
        let step = 0;
        while (step < 48) {
          let collides = false;
          for (let i = placed.length - 1; i >= Math.max(0, placed.length - 40); i--) {
            const dx = placed[i].x - x;
            const dy = placed[i].y - y;
            if (dx * dx + dy * dy < minDist * minDist) {
              collides = true;
              break;
            }
          }
          if (!collides) break;
          step++;
          const angle = step * 2.3999632; // golden angle
          const rad = 8 + Math.sqrt(step) * 8;
          x = baseX + Math.cos(angle) * rad;
          y = baseY + Math.max(-maxOffsetY, Math.min(maxOffsetY, Math.sin(angle) * rad * 0.65));
        }
        placed.push({ x, y });
        pos.set(item.node.id, { x, y });
      }

      // Generate 5 chronological axis ticks
      const tickCount = 5;
      for (let i = 0; i < tickCount; i++) {
        const frac = i / (tickCount - 1);
        const x = leftPad + frac * usableW;
        const tMs = minT + frac * spanT;
        const d = new Date(tMs);
        const label = Number.isNaN(d.getTime())
          ? ""
          : d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) +
            " " +
            d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
        gState.axisTicks.push({ x, label });
      }
      return pos;
    }

    function layoutHierarchical(nodes, edges, width, height) {
      const pos = new Map();
      gState.axisTicks = [];
      gState.laneHeaders = [];
      if (!nodes.length) return pos;

      const e = eng();
      const box = e ? e.getUsableViewport(width, height) : { left: 32, top: 64, width: width - 64, height: height - 110 };
      const getLevel = config.hierarchicalConfig?.getLevel || ((n) => Number(n.level) || 0);
      const levelLabels = config.hierarchicalConfig?.levelLabels || {};

      const byLevel = new Map();
      for (const n of nodes) {
        const lvl = getLevel(n);
        if (!byLevel.has(lvl)) byLevel.set(lvl, []);
        byLevel.get(lvl).push(n);
      }
      const levels = [...byLevel.keys()].sort((a, b) => a - b);
      const topPad = box.top + 36;
      const usableH = Math.max(180, box.height - 64);
      const rowH = usableH / Math.max(1, levels.length);
      const leftPad = box.left + 84;
      const usableW = Math.max(240, box.width - 110);

      levels.forEach((lvl, rIdx) => {
        const group = byLevel.get(lvl);
        const baseY = topPad + (rIdx + 0.5) * rowH;
        if (levelLabels[lvl]) {
          gState.laneHeaders.push({ label: levelLabels[lvl], y: baseY });
        }
        const maxPerRow = 14;
        const subRows = Math.max(1, Math.ceil(group.length / maxPerRow));
        const subRowStep = Math.min(28, (rowH * 0.72) / subRows);
        group.forEach((n, idx) => {
          const sr = Math.floor(idx / maxPerRow);
          const sc = idx % maxPerRow;
          const colsInThisRow = sr === subRows - 1 ? group.length - sr * maxPerRow : maxPerRow;
          const stepX = usableW / Math.max(1, colsInThisRow);
          const x = colsInThisRow === 1 ? leftPad + usableW / 2 : leftPad + (sc + 0.5) * stepX;
          const y = baseY + (sr - (subRows - 1) / 2) * subRowStep;
          pos.set(n.id, { x, y });
        });
      });
      return pos;
    }

    function computeLayout() {
      const canvas = $(config.canvasId);
      if (!canvas) return;
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.width / dpr;
      const h = canvas.height / dpr;
      const t0 = performance.now();

      if (gState.layout === "chronological") {
        gState.positions = layoutChronological(gState.nodes, w, h);
      } else if (gState.layout === "hierarchical") {
        gState.positions = layoutHierarchical(gState.nodes, gState.edges, w, h);
      } else {
        const e = eng();
        gState.axisTicks = [];
        gState.laneHeaders = [];
        if (e) {
          // Ensure nodes have file_path/language fallback for ArchitectureExplorer's deterministic sorter
          const compatNodes = gState.nodes.map((n) => ({
            ...n,
            file_path: n.file_path || n.label || n.title || n.id,
            language: n.language || n.category || "default",
            is_unresolved: !!n.is_unresolved,
          }));
          e.buildAdjacency(compatNodes, gState.edges);
          e.assignCommunities(compatNodes, gState.edges);
          gState.communities = new Map(e.archState.communities);
          gState.positions = e.layoutNodes(compatNodes, gState.edges, w, h);
        }
      }
      gState.metrics.layoutMs = Math.round((performance.now() - t0) * 10) / 10;
    }

    function fitView() {
      const canvas = $(config.canvasId);
      if (!canvas) return;
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.width / dpr;
      const h = canvas.height / dpr;
      if (!gState.nodes.length) {
        gState.transform = { x: w / 2, y: h / 2, scale: 1 };
        scheduleDraw();
        return;
      }

      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const n of gState.nodes) {
        const p = gState.positions.get(n.id);
        if (!p) continue;
        const r = getRadius(n, false) + 22;
        if (p.x - r < minX) minX = p.x - r;
        if (p.x + r > maxX) maxX = p.x + r;
        if (p.y - r < minY) minY = p.y - r;
        if (p.y + r > maxY) maxY = p.y + r;
      }
      if (!Number.isFinite(minX)) {
        gState.transform = { x: w / 2, y: h / 2, scale: 1 };
        scheduleDraw();
        return;
      }
      const e = eng();
      const box = e ? e.getUsableViewport(w, h) : { left: 16, top: 56, width: Math.max(120, w - 32), height: Math.max(120, h - 96) };
      const spanX = Math.max(80, maxX - minX);
      const spanY = Math.max(80, maxY - minY);
      const scale = Math.max(0.18, Math.min(2.1, Math.min(box.width / spanX, box.height / spanY) * 0.9));
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2;
      gState.transform = {
        x: box.left + box.width / 2 - cx * scale,
        y: box.top + box.height / 2 - cy * scale,
        scale,
      };
      scheduleDraw();
    }

    function applyZoomAtCenter(factor) {
      const canvas = $(config.canvasId);
      if (!canvas) return;
      const dpr = window.devicePixelRatio || 1;
      const cx = canvas.width / (2 * dpr);
      const cy = canvas.height / (2 * dpr);
      const nextScale = Math.max(0.15, Math.min(4.0, gState.transform.scale * factor));
      const ratio = nextScale / gState.transform.scale;
      gState.transform.x = cx - (cx - gState.transform.x) * ratio;
      gState.transform.y = cy - (cy - gState.transform.y) * ratio;
      gState.transform.scale = nextScale;
      scheduleDraw();
    }

    function drawArrowhead(ctx, x1, y1, x2, y2, targetRadius, color, scale) {
      const dx = x2 - x1;
      const dy = y2 - y1;
      const dist = Math.hypot(dx, dy);
      if (dist < targetRadius + 8) return;
      const ux = dx / dist;
      const uy = dy / dist;
      const tipX = x2 - ux * (targetRadius + 3 / scale);
      const tipY = y2 - uy * (targetRadius + 3 / scale);
      const len = Math.max(5, 7 / Math.sqrt(scale));
      const angle = Math.atan2(uy, ux);
      ctx.beginPath();
      ctx.moveTo(tipX, tipY);
      ctx.lineTo(tipX - len * Math.cos(angle - Math.PI / 7), tipY - len * Math.sin(angle - Math.PI / 7));
      ctx.lineTo(tipX - len * Math.cos(angle + Math.PI / 7), tipY - len * Math.sin(angle + Math.PI / 7));
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
    }

    function draw() {
      const canvas = $(config.canvasId);
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.width / dpr;
      const h = canvas.height / dpr;

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = "#0D1014";
      ctx.fillRect(0, 0, w, h);

      if (!gState.nodes.length) {
        ctx.restore();
        return;
      }

      const { x: tx, y: ty, scale } = gState.transform;
      const selectedId = gState.selectedNodeId;
      const hoverId = gState.hoverNodeId;
      const term = (gState.searchTerm || "").toLowerCase();

      const connectedIds = new Set();
      if (selectedId) {
        connectedIds.add(selectedId);
        for (const e of gState.edges) {
          if (e.source === selectedId) connectedIds.add(e.target);
          if (e.target === selectedId) connectedIds.add(e.source);
        }
      }

      const searchMatches = new Set();
      if (term) {
        for (const n of gState.nodes) {
          const hay = (typeof config.searchText === "function" ? config.searchText(n) : `${n.label || n.title || ""} ${n.category || ""}`).toLowerCase();
          if (hay.includes(term)) searchMatches.add(n.id);
        }
      }

      ctx.save();
      ctx.translate(tx, ty);
      ctx.scale(scale, scale);

      // Lane guides & chronological axis ticks
      if (gState.laneHeaders.length) {
        ctx.font = `${10 / Math.max(0.65, Math.sqrt(scale))}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        for (const lh of gState.laneHeaders) {
          ctx.beginPath();
          ctx.moveTo(-2000, lh.y);
          ctx.lineTo(4000, lh.y);
          ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
          ctx.lineWidth = 1 / scale;
          ctx.stroke();

          ctx.fillStyle = "rgba(148, 163, 184, 0.58)";
          ctx.fillText(lh.label, 14, lh.y - 12 / scale);
        }
      }

      if (gState.axisTicks.length) {
        ctx.font = `${10 / Math.max(0.65, Math.sqrt(scale))}px ui-monospace, SFMono-Regular, Menlo, monospace`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        for (const tk of gState.axisTicks) {
          ctx.beginPath();
          ctx.moveTo(tk.x, 40);
          ctx.lineTo(tk.x, h);
          ctx.strokeStyle = "rgba(0, 213, 242, 0.08)";
          ctx.lineWidth = 1 / scale;
          ctx.stroke();
          ctx.fillStyle = "rgba(148, 163, 184, 0.65)";
          ctx.fillText(tk.label, tk.x, h - 38);
        }
      }

      // Draw edges
      const denseMode = gState.edges.length > 2500;
      const nodeById = new Map(gState.nodes.map((n) => [n.id, n]));
      for (const e of gState.edges) {
        const p1 = gState.positions.get(e.source);
        const p2 = gState.positions.get(e.target);
        if (!p1 || !p2) continue;
        const isActive = !!(selectedId && (e.source === selectedId || e.target === selectedId));
        const isDimmed = !!(selectedId && !isActive);
        if (denseMode && isDimmed) continue;

        const style =
          typeof config.edgeStyle === "function"
            ? config.edgeStyle(e, isActive, isDimmed)
            : {
                color: isActive ? "rgba(0, 213, 242, 0.85)" : isDimmed ? "rgba(148, 163, 184, 0.06)" : "rgba(148, 163, 184, 0.24)",
                width: isActive ? 1.8 : 0.9,
                directed: false,
                dashed: false,
              };

        ctx.save();
        if (style.dashed) ctx.setLineDash([4 / scale, 4 / scale]);
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.strokeStyle = style.color;
        ctx.lineWidth = (style.width || 1) / scale;
        ctx.stroke();
        ctx.restore();

        if (style.directed && !isDimmed) {
          const tgt = nodeById.get(e.target);
          const rTgt = tgt ? getRadius(tgt, tgt.id === selectedId) : 6;
          drawArrowhead(ctx, p1.x, p1.y, p2.x, p2.y, rTgt, style.color, scale);
        }
      }

      // Draw nodes
      const labelCandidates = [];
      for (const n of gState.nodes) {
        const p = gState.positions.get(n.id);
        if (!p) continue;
        const isSelected = n.id === selectedId;
        const isHovered = n.id === hoverId;
        const isNeighbor = !!(selectedId && connectedIds.has(n.id));
        const isSearchHit = !!(term && searchMatches.has(n.id));
        const dimmed = (selectedId && !isNeighbor) || (term && !isSearchHit && !isSelected && !isNeighbor);

        const r = getRadius(n, isSelected);
        const color = getColor(n);
        const badge = typeof config.nodeBadge === "function" ? config.nodeBadge(n) : null;

        ctx.globalAlpha = dimmed ? (n.dimmedAlpha ?? 0.14) : n.nodeAlpha ?? 1.0;

        if (badge && badge.ringColor) {
          ctx.save();
          if (badge.dashed) ctx.setLineDash([3 / scale, 3 / scale]);
          ctx.beginPath();
          ctx.arc(p.x, p.y, r + 3.2 / Math.max(0.6, Math.sqrt(scale)), 0, Math.PI * 2);
          ctx.strokeStyle = isSelected ? "#FFFFFF" : badge.ringColor;
          ctx.lineWidth = 1.4 / Math.max(0.6, Math.sqrt(scale));
          ctx.stroke();
          ctx.restore();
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

        if (badge && badge.dotColor && !dimmed) {
          ctx.beginPath();
          ctx.arc(p.x + r * 0.68, p.y - r * 0.68, Math.max(2.4, r * 0.3), 0, Math.PI * 2);
          ctx.fillStyle = badge.dotColor;
          ctx.fill();
        }

        if (!dimmed && (isSelected || isHovered || isNeighbor || isSearchHit || gState.layout === "chronological" || scale > 0.72 || (n.degree || 0) >= 2 || gState.nodes.length <= 45)) {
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

      const e = eng();
      if (e && e.placeLabels) {
        const placed = e.placeLabels(labelCandidates, gState.nodes, gState.positions, scale, (txt, fs) => {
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

      ctx.restore();
      ctx.restore();
    }

    function hitTest(clientX, clientY) {
      const canvas = $(config.canvasId);
      if (!canvas) return null;
      const rect = canvas.getBoundingClientRect();
      const sx = clientX - rect.left;
      const sy = clientY - rect.top;
      const wx = (sx - gState.transform.x) / gState.transform.scale;
      const wy = (sy - gState.transform.y) / gState.transform.scale;

      let best = null;
      let bestDist = Infinity;
      for (const n of gState.nodes) {
        const p = gState.positions.get(n.id);
        if (!p) continue;
        const r = getRadius(n, n.id === gState.selectedNodeId) + 6 / gState.transform.scale;
        const d = Math.hypot(p.x - wx, p.y - wy);
        if (d <= r && d < bestDist) {
          best = n;
          bestDist = d;
        }
      }
      return best;
    }

    function updateTooltip(node, clientX, clientY) {
      const tip = $(config.tooltipId);
      const canvas = $(config.canvasId);
      if (!tip || !canvas) return;
      if (!node) {
        tip.classList.add("hidden");
        return;
      }
      const wrapRect = canvas.parentElement.getBoundingClientRect();
      const lines = typeof config.tooltipLines === "function"
        ? config.tooltipLines(node)
        : { title: node.label || node.title || node.id, subtitle: `${node.category || ""} • ${node.degree || 0} link(s)` };
      tip.innerHTML = "";
      const title = document.createElement("div");
      title.style.fontWeight = "600";
      title.textContent = lines.title || "";
      const sub = document.createElement("div");
      sub.className = "meta-text";
      sub.textContent = lines.subtitle || "";
      tip.append(title, sub);
      tip.style.left = `${Math.min(wrapRect.width - 250, Math.max(12, clientX - wrapRect.left + 12))}px`;
      tip.style.top = `${Math.min(wrapRect.height - 68, Math.max(12, clientY - wrapRect.top + 12))}px`;
      tip.classList.remove("hidden");
    }

    function bindEvents() {
      if (gState.bound) return;
      gState.bound = true;
      const canvas = $(config.canvasId);
      if (!canvas) return;

      canvas.addEventListener("mousedown", (e) => {
        gState.dragging = true;
        gState.dragMoved = false;
        gState.dragStart = { x: e.clientX, y: e.clientY };
      });
      window.addEventListener("mousemove", (e) => {
        if (gState.dragging) {
          const dx = e.clientX - gState.dragStart.x;
          const dy = e.clientY - gState.dragStart.y;
          if (Math.abs(dx) > 3 || Math.abs(dy) > 3) gState.dragMoved = true;
          gState.transform.x += dx;
          gState.transform.y += dy;
          gState.dragStart = { x: e.clientX, y: e.clientY };
          scheduleDraw();
          return;
        }
        if (canvas.offsetParent === null) return;
        const hit = hitTest(e.clientX, e.clientY);
        const nextHover = hit ? hit.id : null;
        if (nextHover !== gState.hoverNodeId) {
          gState.hoverNodeId = nextHover;
          canvas.style.cursor = hit ? "pointer" : "grab";
          scheduleDraw();
        }
        updateTooltip(hit, e.clientX, e.clientY);
      });
      window.addEventListener("mouseup", (e) => {
        if (!gState.dragging) return;
        gState.dragging = false;
        if (!gState.dragMoved && e.target === canvas) {
          const hit = hitTest(e.clientX, e.clientY);
          if (hit) {
            gState.selectedNodeId = hit.id;
            scheduleDraw();
            if (typeof config.onSelect === "function") config.onSelect(hit);
          } else if (gState.selectedNodeId) {
            gState.selectedNodeId = null;
            scheduleDraw();
            if (typeof config.onClearSelection === "function") config.onClearSelection();
          }
        }
      });
      canvas.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          applyZoomAtCenter(e.deltaY < 0 ? 1.12 : 0.89);
        },
        { passive: false }
      );

      $(config.zoomInId)?.addEventListener("click", () => applyZoomAtCenter(1.22));
      $(config.zoomOutId)?.addEventListener("click", () => applyZoomAtCenter(0.8));
      $(config.fitId)?.addEventListener("click", fitView);
      $(config.resetId)?.addEventListener("click", () => {
        gState.selectedNodeId = null;
        if (typeof config.onReset === "function") config.onReset();
        else fitView();
      });
      if (config.searchInputId) {
        $(config.searchInputId)?.addEventListener("input", (e) => {
          gState.searchTerm = e.target.value.trim();
          scheduleDraw();
        });
      }
      window.addEventListener("resize", () => {
        if (canvas.offsetParent !== null) {
          resizeCanvas();
          fitView();
        }
      });
    }

    return {
      setData(nodes, edges, statsText = null) {
        bindEvents();
        gState.nodes = nodes || [];
        gState.edges = edges || [];
        gState.metrics.nodeCount = gState.nodes.length;
        gState.metrics.edgeCount = gState.edges.length;
        const emptyEl = $(config.emptyId);
        if (emptyEl) emptyEl.classList.toggle("hidden", gState.nodes.length > 0);
        const statsEl = $(config.statsId);
        if (statsEl) {
          statsEl.textContent = statsText || `${gState.nodes.length} nodes · ${gState.edges.length} edges`;
        }
        resizeCanvas();
        computeLayout();
        fitView();
      },
      setLayout(layoutName) {
        gState.layout = layoutName;
        computeLayout();
        fitView();
      },
      fitView,
      resize() {
        resizeCanvas();
        fitView();
      },
      selectId(id) {
        gState.selectedNodeId = id || null;
        scheduleDraw();
      },
      setSearchTerm(term) {
        gState.searchTerm = (term || "").trim();
        scheduleDraw();
      },
      showBanner,
      scheduleDraw,
      clear() {
        gState.nodes = [];
        gState.edges = [];
        gState.selectedNodeId = null;
        gState.hoverNodeId = null;
        scheduleDraw();
      },
      getMetrics: () => ({ ...gState.metrics }),
    };
  }

  return {
    createModeToggle,
    createGraphController,
  };
})();
