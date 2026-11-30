"use strict";

window.ArchitectureExplorer = (() => {
  const COMMUNITY_PALETTE = [
    "#3b82f6", // blue
    "#22c55e", // green
    "#a855f7", // violet
    "#f97316", // orange
    "#ef4444", // red
    "#ec4899", // pink
    "#38bdf8", // light blue
  ];

  const DETAILED_KIND_COLORS = {
    module: "#818CF8",
    file: "#38BDF8",
    class: "#00D5F2",
    method: "#A855F7",
    function: "#22C55E",
    component: "#22C55E",
    interface: "#EAB308",
    type: "#EAB308",
    html_document: "#F97316",
    html_element: "#FB923C",
    css_selector: "#EC4899",
    css_rule: "#F472B6",
    js_function: "#22C55E",
    js_class: "#00D5F2",
    js_method: "#A855F7",
    js_variable: "#14B8A6",
    unresolved: "rgba(210, 153, 34, 0.78)",
  };

  const archState = {
    projectId: null,
    graphMode: "overview", // "overview" | "detailed"
    symbolKind: "",
    collapsedIds: new Set(),
    rawDetailedData: null,
    nodes: [],
    edges: [],
    positions: new Map(),
    communities: new Map(),
    adjOut: new Map(),
    adjIn: new Map(),
    selectedNodeId: null,
    hoveredNodeId: null,
    focusNodeId: null,
    searchTerm: "",
    scale: 1,
    offsetX: 0,
    offsetY: 0,
    dragging: false,
    dragStartX: 0,
    dragStartY: 0,
    dragMoved: false,
    rafPending: false,
    initialized: false,
    metrics: {
      initMs: 0,
      layoutMs: 0,
      stabilizeIters: 0,
      labelMs: 0,
      fitMs: 0,
      renderMs: 0,
      nodeCount: 0,
      edgeCount: 0,
      occupancyX: 0,
      occupancyY: 0,
    },
  };

  const $ = (id) => document.getElementById(id);

  function safeNum(val) {
    if (val === null || val === undefined || val === "") return null;
    const n = Number(val);
    return Number.isFinite(n) ? n : null;
  }

  function getUsableViewport(width, height) {
    const padX = Math.max(20, Math.round(width * 0.025));
    const topBar = 58;
    const padBottom = Math.max(20, Math.round(height * 0.03));
    return {
      left: padX,
      top: topBar,
      right: Math.max(padX + 120, width - padX),
      bottom: Math.max(topBar + 120, height - padBottom),
      width: Math.max(120, width - padX * 2),
      height: Math.max(120, height - topBar - padBottom),
    };
  }

  function buildAdjacency(nodes, edges) {
    const out = new Map();
    const inc = new Map();
    for (const n of nodes) {
      out.set(n.id, new Set());
      inc.set(n.id, new Set());
    }
    for (const e of edges) {
      if (out.has(e.source)) out.get(e.source).add(e.target);
      if (inc.has(e.target)) inc.get(e.target).add(e.source);
    }
    archState.adjOut = out;
    archState.adjIn = inc;
  }

  // Deterministic greedy modularity community detection on local modules
  function assignCommunities(nodes, edges) {
    const comm = new Map();
    if (nodes.length === 0) {
      archState.communities = comm;
      return comm;
    }

    const localNodes = nodes
      .filter((n) => !n.is_unresolved)
      .sort((a, b) => a.file_path.localeCompare(b.file_path));

    const adj = new Map(localNodes.map((n) => [n.id, new Map()]));
    let totalWeight = 0;

    for (const e of edges) {
      if (!e.is_resolved || e.source === e.target) continue;
      if (!adj.has(e.source) || !adj.has(e.target)) continue;
      const w = 1.0;
      adj.get(e.source).set(e.target, (adj.get(e.source).get(e.target) || 0) + w);
      adj.get(e.target).set(e.source, (adj.get(e.target).get(e.source) || 0) + w);
      totalWeight += w;
    }

    const nodeComm = new Map();
    const commWeightSum = new Map();
    const nodeDeg = new Map();

    localNodes.forEach((n, idx) => {
      nodeComm.set(n.id, idx);
      let deg = 0;
      for (const w of adj.get(n.id).values()) deg += w;
      nodeDeg.set(n.id, deg);
      commWeightSum.set(idx, deg);
    });

    const m2 = Math.max(1, 2 * totalWeight);

    for (let pass = 0; pass < 6; pass++) {
      let moved = false;
      for (const n of localNodes) {
        const curC = nodeComm.get(n.id);
        const k_i = nodeDeg.get(n.id) || 0;
        if (k_i === 0) continue;

        commWeightSum.set(curC, (commWeightSum.get(curC) || 0) - k_i);

        const nbrCommWeights = new Map();
        for (const [nb, w] of adj.get(n.id).entries()) {
          const nc = nodeComm.get(nb);
          nbrCommWeights.set(nc, (nbrCommWeights.get(nc) || 0) + w);
        }

        let bestC = curC;
        let bestGain = 0;
        const sortedNbrComms = [...nbrCommWeights.keys()].sort((a, b) => a - b);
        for (const candC of sortedNbrComms) {
          const k_i_in = nbrCommWeights.get(candC) || 0;
          const sumTot = commWeightSum.get(candC) || 0;
          const gain = k_i_in - (sumTot * k_i) / m2;
          if (gain > bestGain + 1e-9) {
            bestGain = gain;
            bestC = candC;
          }
        }

        nodeComm.set(n.id, bestC);
        commWeightSum.set(bestC, (commWeightSum.get(bestC) || 0) + k_i);
        if (bestC !== curC) moved = true;
      }
      if (!moved) break;
    }

    const membersByComm = new Map();
    for (const n of localNodes) {
      const c = nodeComm.get(n.id);
      if (!membersByComm.has(c)) membersByComm.set(c, []);
      membersByComm.get(c).push(n.id);
    }
    const ranked = [...membersByComm.entries()].sort((a, b) => b[1].length - a[1].length || a[0] - b[0]);
    const paletteMap = new Map();
    ranked.forEach(([cid], idx) => {
      paletteMap.set(cid, idx % COMMUNITY_PALETTE.length);
    });

    for (const n of localNodes) {
      comm.set(n.id, paletteMap.get(nodeComm.get(n.id)) ?? 0);
    }

    for (const n of nodes) {
      if (!comm.has(n.id)) {
        const importers = archState.adjIn.get(n.id);
        let assigned = 0;
        if (importers && importers.size > 0) {
          const firstImp = [...importers].sort()[0];
          assigned = comm.get(firstImp) ?? 0;
        }
        comm.set(n.id, assigned);
      }
    }

    archState.communities = comm;
    return comm;
  }

  function nodeColor(node) {
    if (archState.graphMode === "detailed" && node.node_kind) {
      return DETAILED_KIND_COLORS[node.node_kind] || "#94A3B8";
    }
    if (node.is_unresolved) return "rgba(210, 153, 34, 0.78)";
    const cid = archState.communities.get(node.id) ?? 0;
    return COMMUNITY_PALETTE[cid % COMMUNITY_PALETTE.length];
  }

  function nodeRadius(node, isSelected) {
    if (archState.graphMode === "detailed" && node.node_kind) {
      const k = node.node_kind;
      const base = k === "module" ? 10.5 : k === "file" ? 8.0 : k === "class" ? 6.8 : 4.8;
      return isSelected ? base + 2.5 : base;
    }
    const inDeg = archState.adjIn.get(node.id)?.size ?? 0;
    const outDeg = archState.adjOut.get(node.id)?.size ?? 0;
    if (node.is_unresolved) {
      const extR = Math.min(5.2, 3.5 + Math.sqrt(inDeg) * 0.35);
      return isSelected ? extR + 2 : extR;
    }
    const weighted = inDeg * 1.4 + outDeg * 0.9;
    const base = Math.min(13.5, Math.max(5.0, 4.8 + Math.sqrt(weighted) * 1.1));
    return isSelected ? base + 2.5 : base;
  }

  function formatTooltip(node) {
    if (archState.graphMode === "detailed" && node.node_kind) {
      const loc = node.line_start ? `${node.file_path}:${node.line_start}` : node.file_path;
      const parent = node.parent_symbol ? ` • in ${node.parent_symbol}` : "";
      return `${node.signature || node.label}\n${node.node_kind}${parent} • ${loc} • ${node.degree || 0} link(s)`;
    }
    const inCount = archState.adjIn.get(node.id)?.size ?? 0;
    const outCount = archState.adjOut.get(node.id)?.size ?? 0;
    const syms = safeNum(node.symbol_count);
    const symPart = syms !== null ? ` • ${syms} symbols` : "";
    const status = node.is_unresolved ? "external / unresolved" : node.language;
    return `${node.file_path}\n${status} • ${inCount} in • ${outCount} out${symPart}`;
  }

  function layoutNodes(nodes, edges, width, height) {
    const t0 = performance.now();
    const pos = new Map();
    const n = nodes.length;
    if (n === 0) {
      archState.metrics.layoutMs = 0;
      archState.metrics.stabilizeIters = 0;
      return pos;
    }

    const box = getUsableViewport(width, height);
    const cx = box.left + box.width / 2;
    const cy = box.top + box.height / 2;

    const connectedIds = new Set();
    for (const e of edges) {
      if (e.source !== e.target) {
        connectedIds.add(e.source);
        connectedIds.add(e.target);
      }
    }

    const connectedLocal = nodes
      .filter((nd) => connectedIds.has(nd.id) && !nd.is_unresolved)
      .sort((a, b) => a.file_path.localeCompare(b.file_path));
    const connectedExt = nodes
      .filter((nd) => connectedIds.has(nd.id) && nd.is_unresolved)
      .sort((a, b) => a.file_path.localeCompare(b.file_path));
    const connected = [...connectedLocal, ...connectedExt];
    const isolated = nodes
      .filter((nd) => !connectedIds.has(nd.id))
      .sort((a, b) => a.language.localeCompare(b.language) || a.file_path.localeCompare(b.file_path));

    // Identify high-degree hubs for extra hub-to-hub separation
    const hubIds = new Set();
    for (const nd of connectedLocal) {
      const deg = (archState.adjIn.get(nd.id)?.size ?? 0) + (archState.adjOut.get(nd.id)?.size ?? 0);
      if (deg >= 8) hubIds.add(nd.id);
    }

    // Macro community-anchor layout scaled to usable viewport aspect ratio
    const commIds = [...new Set(connectedLocal.map((nd) => archState.communities.get(nd.id) ?? 0))].sort((a, b) => a - b);
    const commSizes = new Map();
    for (const nd of connectedLocal) {
      const c = archState.communities.get(nd.id) ?? 0;
      commSizes.set(c, (commSizes.get(c) || 0) + 1);
    }

    const commAnchors = new Map();
    const rx = box.width * 0.30;
    const ry = box.height * 0.28;
    commIds.forEach((cid, idx) => {
      const ang = idx * 2.3999632;
      const frac = idx === 0 ? 0.12 : Math.sqrt(idx / Math.max(1, commIds.length));
      commAnchors.set(cid, {
        x: cx + rx * frac * Math.cos(ang),
        y: cy + ry * frac * Math.sin(ang),
        size: commSizes.get(cid) || 1,
      });
    });

    // Relax community anchors to separate major communities proportionally
    if (commIds.length > 1) {
      for (let it = 0; it < 20; it++) {
        for (let i = 0; i < commIds.length; i++) {
          const a = commAnchors.get(commIds[i]);
          for (let j = i + 1; j < commIds.length; j++) {
            const b = commAnchors.get(commIds[j]);
            const dx = a.x - b.x;
            const dy = a.y - b.y;
            const d = Math.max(20, Math.hypot(dx, dy));
            const minSpan = 90 + Math.sqrt(a.size + b.size) * 28;
            if (d < minSpan) {
              const push = (minSpan - d) * 0.28;
              a.x += (dx / d) * push;
              a.y += (dy / d) * push;
              b.x -= (dx / d) * push;
              b.y -= (dy / d) * push;
            }
          }
          a.x += (cx - a.x) * 0.05;
          a.y += (cy - a.y) * 0.05;
        }
      }
    }

    connectedLocal.forEach((nd, idx) => {
      const cid = archState.communities.get(nd.id) ?? 0;
      const anchor = commAnchors.get(cid) || { x: cx, y: cy };
      const ang = idx * 2.3999632;
      const r = hubIds.has(nd.id) ? 18 : 34 + (idx % 9) * 11;
      pos.set(nd.id, {
        x: anchor.x + r * Math.cos(ang),
        y: anchor.y + r * Math.sin(ang),
        vx: 0,
        vy: 0,
        r: nodeRadius(nd, false),
        isExt: false,
        isHub: hubIds.has(nd.id),
      });
    });

    connectedExt.forEach((nd, idx) => {
      const cid = archState.communities.get(nd.id) ?? 0;
      const anchor = commAnchors.get(cid) || { x: cx, y: cy };
      const ang = idx * 2.3999632;
      const haloR = Math.min(box.width, box.height) * 0.34 + (idx % 5) * 14;
      pos.set(nd.id, {
        x: anchor.x + haloR * Math.cos(ang),
        y: anchor.y + haloR * Math.sin(ang),
        vx: 0,
        vy: 0,
        r: nodeRadius(nd, false),
        isExt: true,
        isHub: false,
      });
    });

    const m = connected.length;
    let itersRun = 0;
    if (m > 1) {
      const maxIters = m <= 140 ? 115 : m <= 500 ? 75 : 48;
      const k = Math.sqrt((box.width * box.height) / Math.max(1, m)) * 0.48;
      const cellSize = Math.max(64, k * 2.0);
      const useSpatialGrid = m > 120;

      const applyPairRepulsion = (u, v) => {
        const dx = u.x - v.x;
        const dy = u.y - v.y;
        const distSq = Math.max(25, dx * dx + dy * dy);
        const dist = Math.sqrt(distSq);
        const bothHubs = u.isHub && v.isHub;
        const minSep = u.r + v.r + (bothHubs ? 46 : 16);
        let rep = (k * k) / dist;
        if (dist < minSep) rep *= bothHubs ? 3.2 : 2.4;
        const fx = (dx / dist) * rep * 0.088;
        const fy = (dy / dist) * rep * 0.088;
        u.vx += fx;
        u.vy += fy;
        v.vx -= fx;
        v.vy -= fy;
      };

      for (let it = 0; it < maxIters; it++) {
        itersRun++;
        const temp = 1.0 - (it / maxIters) * 0.78;

        if (useSpatialGrid) {
          const grid = new Map();
          for (const nd of connected) {
            const p = pos.get(nd.id);
            const gx = Math.floor(p.x / cellSize);
            const gy = Math.floor(p.y / cellSize);
            const key = `${gx},${gy}`;
            if (!grid.has(key)) grid.set(key, []);
            grid.get(key).push(nd.id);
          }
          for (const nd of connected) {
            const u = pos.get(nd.id);
            const gx = Math.floor(u.x / cellSize);
            const gy = Math.floor(u.y / cellSize);
            for (let ox = -1; ox <= 1; ox++) {
              for (let oy = -1; oy <= 1; oy++) {
                const bucket = grid.get(`${gx + ox},${gy + oy}`);
                if (!bucket) continue;
                for (const otherId of bucket) {
                  if (otherId <= nd.id) continue;
                  applyPairRepulsion(u, pos.get(otherId));
                }
              }
            }
          }
        } else {
          for (let i = 0; i < m; i++) {
            const u = pos.get(connected[i].id);
            for (let j = i + 1; j < m; j++) {
              applyPairRepulsion(u, pos.get(connected[j].id));
            }
          }
        }

        for (const e of edges) {
          const u = pos.get(e.source);
          const v = pos.get(e.target);
          if (!u || !v) continue;
          const dx = v.x - u.x;
          const dy = v.y - u.y;
          const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));
          const sameComm = archState.communities.get(e.source) === archState.communities.get(e.target);
          const weight = !e.is_resolved ? 0.45 : sameComm ? 1.35 : 0.65;
          const disp = (dist * dist) / Math.max(24, k);
          const fx = (dx / dist) * disp * 0.052 * weight;
          const fy = (dy / dist) * disp * 0.052 * weight;
          u.vx += fx;
          u.vy += fy;
          v.vx -= fx;
          v.vy -= fy;
        }

        const centroids = new Map();
        for (const nd of connectedLocal) {
          const c = archState.communities.get(nd.id) ?? 0;
          const p = pos.get(nd.id);
          const cur = centroids.get(c) || { x: 0, y: 0, cnt: 0 };
          cur.x += p.x;
          cur.y += p.y;
          cur.cnt += 1;
          centroids.set(c, cur);
        }

        let maxMove = 0;
        for (const nd of connected) {
          const p = pos.get(nd.id);
          if (!p.isExt) {
            const c = archState.communities.get(nd.id) ?? 0;
            const cent = centroids.get(c);
            if (cent && cent.cnt > 1) {
              p.vx += ((cent.x / cent.cnt) - p.x) * 0.048;
              p.vy += ((cent.y / cent.cnt) - p.y) * 0.048;
            }
            p.vx += (cx - p.x) * 0.014;
            p.vy += (cy - p.y) * 0.014;
          } else {
            const dxC = p.x - cx;
            const dyC = p.y - cy;
            const dC = Math.max(1, Math.sqrt(dxC * dxC + dyC * dyC));
            const targetHalo = Math.min(box.width, box.height) * 0.34;
            if (dC < targetHalo) {
              p.vx += (dxC / dC) * 2.1;
              p.vy += (dyC / dC) * 2.1;
            } else {
              p.vx += (cx - p.x) * 0.012;
              p.vy += (cy - p.y) * 0.012;
            }
          }

          const maxStep = 22 * temp;
          const stepX = Math.max(-maxStep, Math.min(maxStep, p.vx));
          const stepY = Math.max(-maxStep, Math.min(maxStep, p.vy));
          p.x += stepX;
          p.y += stepY;
          p.vx *= 0.42;
          p.vy *= 0.42;
          maxMove = Math.max(maxMove, Math.hypot(stepX, stepY));
        }

        if (it > 25 && maxMove < 0.25) break;
      }
    }

    // Balanced peripheral cluster for isolated modules (never far-off horizontal row)
    if (isolated.length > 0) {
      if (connected.length === 0) {
        // Zero-edge project: balanced viewport-filling cluster centered in usable box
        const rxIso = box.width * 0.28;
        const ryIso = box.height * 0.28;
        isolated.forEach((nd, idx) => {
          const ang = idx * 2.3999632;
          const frac = Math.sqrt((idx + 0.6) / Math.max(1, isolated.length));
          pos.set(nd.id, {
            x: cx + rxIso * frac * Math.cos(ang),
            y: cy + ryIso * frac * Math.sin(ang),
            vx: 0,
            vy: 0,
            r: nodeRadius(nd, false),
            isExt: Boolean(nd.is_unresolved),
            isHub: false,
          });
        });
      } else {
        // Place isolated modules in a compact peripheral arc just outside connected core
        let maxR = 120;
        for (const nd of connected) {
          const p = pos.get(nd.id);
          maxR = Math.max(maxR, Math.hypot(p.x - cx, p.y - cy));
        }
        const isoRadius = maxR + 52;
        const arcSpan = Math.min(Math.PI * 0.72, isolated.length * 0.14);
        const startAng = -arcSpan / 2;
        isolated.forEach((nd, idx) => {
          const frac = isolated.length === 1 ? 0.5 : idx / (isolated.length - 1);
          const ang = startAng + frac * arcSpan;
          const ringOffset = (idx % 2) * 34;
          const rad = isoRadius + ringOffset;
          pos.set(nd.id, {
            x: cx + rad * Math.cos(ang) * 1.15,
            y: cy + rad * Math.sin(ang) * 0.9,
            vx: 0,
            vy: 0,
            r: nodeRadius(nd, false),
            isExt: Boolean(nd.is_unresolved),
            isHub: false,
          });
        });
      }
    }

    archState.metrics.layoutMs = Math.round((performance.now() - t0) * 10) / 10;
    archState.metrics.stabilizeIters = itersRun;
    return pos;
  }

  function resizeCanvas() {
    const canvas = $("arch-canvas");
    if (!canvas || !canvas.parentElement) return;
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(300, Math.floor(rect.width * dpr));
    canvas.height = Math.max(300, Math.floor(rect.height * dpr));
  }

  function scheduleDraw() {
    if (archState.rafPending) return;
    archState.rafPending = true;
    requestAnimationFrame(() => {
      archState.rafPending = false;
      draw();
    });
  }

  function fitView() {
    const t0 = performance.now();
    const canvas = $("arch-canvas");
    if (!canvas || archState.nodes.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    const box = getUsableViewport(rect.width || 1100, rect.height || 700);

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const p of archState.positions.values()) {
      const r = p.r || 6;
      minX = Math.min(minX, p.x - r);
      minY = Math.min(minY, p.y - r);
      maxX = Math.max(maxX, p.x + r);
      maxY = Math.max(maxY, p.y + r);
    }

    // Reserve gentle margin for peripheral adjacent labels
    const labelMarginX = 58;
    const labelMarginY = 20;
    const graphW = Math.max(120, maxX - minX + labelMarginX * 2);
    const graphH = Math.max(120, maxY - minY + labelMarginY * 2);

    archState.scale = Math.min(2.2, Math.max(0.28, Math.min(box.width / graphW, box.height / graphH)));
    const midX = (minX + maxX) / 2;
    const midY = (minY + maxY) / 2;
    const targetCx = box.left + box.width / 2;
    const targetCy = box.top + box.height / 2;

    archState.offsetX = targetCx - midX * archState.scale;
    archState.offsetY = targetCy - midY * archState.scale;

    archState.metrics.occupancyX = Math.round(((maxX - minX) * archState.scale / box.width) * 100);
    archState.metrics.occupancyY = Math.round(((maxY - minY) * archState.scale / box.height) * 100);
    archState.metrics.fitMs = Math.round((performance.now() - t0) * 10) / 10;
    draw();
  }

  function centerOnNodes(targetNodes) {
    const canvas = $("arch-canvas");
    if (!canvas || targetNodes.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    let sx = 0, sy = 0, cnt = 0;
    for (const nd of targetNodes) {
      const p = archState.positions.get(nd.id);
      if (p) {
        sx += p.x;
        sy += p.y;
        cnt++;
      }
    }
    if (cnt === 0) return;
    archState.scale = Math.max(archState.scale, 1.0);
    archState.offsetX = rect.width / 2 - (sx / cnt) * archState.scale;
    archState.offsetY = rect.height / 2 - (sy / cnt) * archState.scale;
    scheduleDraw();
  }

  // Spatial-indexed label collision avoidance with continuous zoom adaptation
  function placeLabels(labelCandidates, nodes, positions, scale, measureFn) {
    const t0 = performance.now();
    const placed = [];
    if (labelCandidates.length === 0) {
      archState.metrics.labelMs = 0;
      return placed;
    }

    const sorted = [...labelCandidates].sort((a, b) => b.prio - a.prio);
    const zoomFactor = Math.max(0.25, Math.min(2.2, scale));
    const maxLabels = Math.round(14 + Math.pow(zoomFactor, 1.35) * 42);
    const fontSize = Math.max(8.5, Math.min(11, 10 / Math.sqrt(Math.max(0.55, scale))));

    const nodeCell = 48;
    const nodeGrid = new Map();
    for (const nd of nodes) {
      const p = positions.get(nd.id);
      if (!p) continue;
      const gx = Math.floor(p.x / nodeCell);
      const gy = Math.floor(p.y / nodeCell);
      const k = `${gx},${gy}`;
      if (!nodeGrid.has(k)) nodeGrid.set(k, []);
      nodeGrid.get(k).push({ id: nd.id, x: p.x, y: p.y, r: p.r || 6 });
    }

    const boxCell = 80;
    const boxGrid = new Map();

    const hitsNodeCircle = (box, ownId) => {
      const gx1 = Math.floor((box.x1 - 16) / nodeCell);
      const gx2 = Math.floor((box.x2 + 16) / nodeCell);
      const gy1 = Math.floor((box.y1 - 16) / nodeCell);
      const gy2 = Math.floor((box.y2 + 16) / nodeCell);
      for (let gx = gx1; gx <= gx2; gx++) {
        for (let gy = gy1; gy <= gy2; gy++) {
          const list = nodeGrid.get(`${gx},${gy}`);
          if (!list) continue;
          for (const nc of list) {
            if (nc.id === ownId) continue;
            const cx = Math.max(box.x1, Math.min(nc.x, box.x2));
            const cy = Math.max(box.y1, Math.min(nc.y, box.y2));
            const dx = nc.x - cx;
            const dy = nc.y - cy;
            if (dx * dx + dy * dy < (nc.r + 3.5) * (nc.r + 3.5)) return true;
          }
        }
      }
      return false;
    };

    const hitsLabelBox = (box) => {
      const gx1 = Math.floor(box.x1 / boxCell);
      const gx2 = Math.floor(box.x2 / boxCell);
      const gy1 = Math.floor(box.y1 / boxCell);
      const gy2 = Math.floor(box.y2 / boxCell);
      for (let gx = gx1; gx <= gx2; gx++) {
        for (let gy = gy1; gy <= gy2; gy++) {
          const list = boxGrid.get(`${gx},${gy}`);
          if (!list) continue;
          for (const b of list) {
            if (box.x1 < b.x2 && box.x2 > b.x1 && box.y1 < b.y2 && box.y2 > b.y1) return true;
          }
        }
      }
      return false;
    };

    const registerBox = (box) => {
      const gx1 = Math.floor(box.x1 / boxCell);
      const gx2 = Math.floor(box.x2 / boxCell);
      const gy1 = Math.floor(box.y1 / boxCell);
      const gy2 = Math.floor(box.y2 / boxCell);
      for (let gx = gx1; gx <= gx2; gx++) {
        for (let gy = gy1; gy <= gy2; gy++) {
          const k = `${gx},${gy}`;
          if (!boxGrid.has(k)) boxGrid.set(k, []);
          boxGrid.get(k).push(box);
        }
      }
    };

    for (const item of sorted) {
      if (placed.length >= maxLabels && !item.isSelected && !item.isHovered && !item.isSearchHit) break;
      const text = item.node.label;
      const tw = measureFn(text, fontSize);
      const th = fontSize + 4;
      const r = item.r;

      const candidates = [
        { lx: item.p.x + r + 6, ly: item.p.y, align: "left" },
        { lx: item.p.x, ly: item.p.y - r - 8, align: "center" },
        { lx: item.p.x - r - 6, ly: item.p.y, align: "right" },
        { lx: item.p.x, ly: item.p.y + r + 9, align: "center" },
      ];

      let chosen = null;
      for (const c of candidates) {
        const x1 = c.align === "left" ? c.lx - 2 : c.align === "right" ? c.lx - tw - 2 : c.lx - tw / 2 - 2;
        const x2 = x1 + tw + 4;
        const box = { x1, y1: c.ly - th / 2, x2, y2: c.ly + th / 2 };
        if (item.isSelected || item.isHovered || (!hitsLabelBox(box) && !hitsNodeCircle(box, item.node.id))) {
          chosen = { ...item, ...c, box, fontSize };
          break;
        }
      }

      if (chosen) {
        registerBox(chosen.box);
        placed.push(chosen);
      }
    }

    archState.metrics.labelMs = Math.round((performance.now() - t0) * 10) / 10;
    return placed;
  }

  function draw() {
    const t0 = performance.now();
    const canvas = $("arch-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr;
    const h = canvas.height / dpr;

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    ctx.translate(archState.offsetX, archState.offsetY);
    ctx.scale(archState.scale, archState.scale);

    const sel = archState.selectedNodeId;
    const selOut = sel ? archState.adjOut.get(sel) || new Set() : null;
    const selIn = sel ? archState.adjIn.get(sel) || new Set() : null;
    const searchLower = archState.searchTerm.toLowerCase();
    const nodeMap = new Map(archState.nodes.map((nd) => [nd.id, nd]));

    for (const edge of archState.edges) {
      const a = archState.positions.get(edge.source);
      const b = archState.positions.get(edge.target);
      if (!a || !b) continue;

      const isOut = sel && edge.source === sel;
      const isIn = sel && edge.target === sel;
      const isRelated = !sel || isOut || isIn;

      ctx.save();
      ctx.globalAlpha = isRelated ? 1.0 : 0.05;
      ctx.beginPath();
      if (archState.graphMode === "detailed") {
        const rtype = edge.relation_type || "";
        if (rtype === "calls" || rtype === "invokes_handler") {
          ctx.setLineDash([]);
          ctx.strokeStyle = isOut || isIn ? "#22C55E" : "rgba(34, 197, 94, 0.55)";
          ctx.lineWidth = isOut || isIn ? 1.9 : 1.1;
        } else if (rtype === "matches_element" || rtype === "has_inline_style") {
          ctx.setLineDash([2, 2]);
          ctx.strokeStyle = isOut || isIn ? "#EC4899" : "rgba(236, 72, 153, 0.42)";
          ctx.lineWidth = isOut || isIn ? 1.7 : 0.95;
        } else if (rtype === "references_dom") {
          ctx.setLineDash([4, 2]);
          ctx.strokeStyle = isOut || isIn ? "#F97316" : "rgba(249, 115, 22, 0.45)";
          ctx.lineWidth = isOut || isIn ? 1.7 : 0.95;
        } else if (rtype === "imports" || rtype === "imports_symbol" || rtype === "references_stylesheet" || rtype === "references_script") {
          ctx.setLineDash([4, 3]);
          ctx.strokeStyle = isOut || isIn ? "#00D5F2" : "rgba(0, 213, 242, 0.35)";
          ctx.lineWidth = isOut || isIn ? 1.7 : 0.95;
        } else {
          ctx.setLineDash([]);
          ctx.strokeStyle = isOut ? "#22d3ee" : isIn ? "#3fb950" : "rgba(148, 163, 184, 0.2)";
          ctx.lineWidth = isOut || isIn ? 1.6 : 0.8;
        }
      } else if (!edge.is_resolved) {
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = isOut || isIn ? "#f59e0b" : "rgba(210, 153, 34, 0.25)";
        ctx.lineWidth = isOut || isIn ? 1.5 : 0.7;
      } else {
        ctx.setLineDash([]);
        if (isOut) {
          ctx.strokeStyle = "#22d3ee";
          ctx.lineWidth = 1.8;
        } else if (isIn) {
          ctx.strokeStyle = "#3fb950";
          ctx.lineWidth = 1.8;
        } else {
          ctx.strokeStyle = "rgba(148, 163, 184, 0.18)";
          ctx.lineWidth = 0.85;
        }
      }

      const targetNode = nodeMap.get(edge.target);
      const rTarget = (targetNode ? nodeRadius(targetNode, edge.target === sel) : 5) + 1.5;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));
      const endX = b.x - (dx / dist) * rTarget;
      const endY = b.y - (dy / dist) * rTarget;

      ctx.moveTo(a.x, a.y);
      ctx.lineTo(endX, endY);
      ctx.stroke();

      if (isOut || isIn) {
        const angle = Math.atan2(dy, dx);
        const arrowLen = 6;
        ctx.beginPath();
        ctx.setLineDash([]);
        ctx.moveTo(endX, endY);
        ctx.lineTo(endX - arrowLen * Math.cos(angle - 0.36), endY - arrowLen * Math.sin(angle - 0.36));
        ctx.lineTo(endX - arrowLen * Math.cos(angle + 0.36), endY - arrowLen * Math.sin(angle + 0.36));
        ctx.closePath();
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fill();
      }
      ctx.restore();
    }

    ctx.setLineDash([]);
    const labelCandidates = [];
    for (const node of archState.nodes) {
      const p = archState.positions.get(node.id);
      if (!p) continue;
      const isSelected = node.id === sel;
      const isHovered = node.id === archState.hoveredNodeId;
      const isNeighbor = sel && ((selOut && selOut.has(node.id)) || (selIn && selIn.has(node.id)));
      const isSearchHit = Boolean(searchLower && node.file_path.toLowerCase().includes(searchLower));
      const dimmed = sel && !isSelected && !isNeighbor && !isSearchHit;
      const r = nodeRadius(node, isSelected);

      ctx.save();
      ctx.globalAlpha = dimmed ? 0.18 : 1.0;

      if (isSelected) {
        ctx.shadowBlur = 12;
        ctx.shadowColor = "rgba(34, 211, 238, 0.6)";
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = isSelected ? "#22d3ee" : nodeColor(node);
      ctx.fill();
      ctx.shadowBlur = 0;

      if (isSelected || isHovered || isSearchHit || node.is_unresolved) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, r + (isSearchHit ? 2.5 : 1.2), 0, Math.PI * 2);
        ctx.lineWidth = isSelected ? 2 : isSearchHit ? 1.8 : 1.0;
        ctx.strokeStyle = isSelected
          ? "#e6edf3"
          : isSearchHit
            ? "#f59e0b"
            : isHovered
              ? "#e6edf3"
              : "rgba(210, 153, 34, 0.75)";
        ctx.stroke();
      }
      ctx.restore();

      if (!dimmed) {
        const deg = (archState.adjIn.get(node.id)?.size ?? 0) + (archState.adjOut.get(node.id)?.size ?? 0);
        const prio = isSelected
          ? 100000
          : isHovered
            ? 50000
            : isSearchHit
              ? 8000 + deg
              : node.is_unresolved
                ? 10 + deg
                : (isNeighbor ? 1500 : 100) + deg * 15;
        labelCandidates.push({ node, p, r, prio, isSelected, isHovered, isNeighbor, isSearchHit });
      }
    }

    const placedLabels = placeLabels(
      labelCandidates,
      archState.nodes,
      archState.positions,
      archState.scale,
      (text, fSize) => {
        ctx.font = `${fSize}px ui-sans-serif, system-ui, -apple-system, sans-serif`;
        return ctx.measureText(text).width;
      }
    );

    if (placedLabels.length > 0) {
      ctx.textBaseline = "middle";
      for (const item of placedLabels) {
        ctx.font = `${item.isSelected ? "600 " : ""}${item.fontSize}px ui-sans-serif, system-ui, -apple-system, sans-serif`;
        ctx.textAlign = item.align;
        ctx.fillStyle = item.isSelected
          ? "#22d3ee"
          : item.isSearchHit
            ? "#f59e0b"
            : item.isNeighbor
              ? "#e6edf3"
              : item.node.is_unresolved
                ? "#9ca3af"
                : "#94a3b8";
        ctx.fillText(item.node.label, item.lx, item.ly);
      }
    }

    ctx.restore();
    archState.metrics.renderMs = Math.round((performance.now() - t0) * 10) / 10;
  }

  function hitTest(clientX, clientY) {
    const canvas = $("arch-canvas");
    const rect = canvas.getBoundingClientRect();
    const wx = (clientX - rect.left - archState.offsetX) / archState.scale;
    const wy = (clientY - rect.top - archState.offsetY) / archState.scale;
    for (let i = archState.nodes.length - 1; i >= 0; i--) {
      const n = archState.nodes[i];
      const p = archState.positions.get(n.id);
      if (!p) continue;
      const r = nodeRadius(n, n.id === archState.selectedNodeId) + 4;
      const dx = wx - p.x;
      const dy = wy - p.y;
      if (dx * dx + dy * dy <= r * r) return n;
    }
    return null;
  }

  async function selectDetailedNode(node) {
    if (!node) return;
    archState.selectedNodeId = node.id;
    scheduleDraw();

    const panel = $("arch-detail-panel");
    panel.classList.remove("hidden");
    $("arch-detail-title").textContent = node.label || node.id;

    const meta = $("arch-detail-meta");
    while (meta.firstChild) meta.removeChild(meta.firstChild);
    const lines = [
      ["Type", node.node_kind || node.symbol_kind || "symbol"],
      ["File", node.file_path || "—"],
      ["Parent", node.parent_symbol || "—"],
      ["Location", node.line_start ? `L${node.line_start}${node.line_end ? `–L${node.line_end}` : ""}` : "—"],
      ["Signature", node.signature || node.label || "—"],
    ];
    for (const [k, v] of lines) {
      const row = document.createElement("div");
      row.className = "bar-meta";
      const kl = document.createElement("span");
      kl.className = "kv-label";
      kl.textContent = k;
      const vl = document.createElement("span");
      vl.className = "kv-val";
      vl.textContent = v;
      vl.title = v;
      row.append(kl, vl);
      meta.appendChild(row);
    }

    const focusBtn = $("arch-btn-focus");
    if (focusBtn) {
      if (node.node_kind === "module" || node.node_kind === "file" || node.node_kind === "class") {
        const isCollapsed = archState.collapsedIds.has(node.id);
        focusBtn.textContent = isCollapsed ? "Expand Children" : "Collapse Children";
        focusBtn.onclick = () => {
          if (archState.collapsedIds.has(node.id)) archState.collapsedIds.delete(node.id);
          else archState.collapsedIds.add(node.id);
          applyDetailedFilterAndLayout();
        };
      } else {
        focusBtn.textContent = "Focus File";
        focusBtn.onclick = () => {
          if (node.file_id) {
            archState.focusNodeId = node.file_id;
            loadGraph(archState.projectId);
          }
        };
      }
    }

    const summaryEl = $("arch-detail-summary");
    summaryEl.textContent = "Loading source context...";
    if (node.file_id) {
      try {
        const ctxParams = new URLSearchParams({ file_id: node.file_id });
        if (node.line_start) ctxParams.set("line_start", String(node.line_start));
        if (node.line_end) ctxParams.set("line_end", String(node.line_end));
        const src = await window.DashboardApi.apiJson(
          `/api/dashboard/projects/${archState.projectId}/architecture/symbol-context?${ctxParams.toString()}`
        );
        summaryEl.textContent = src.snippet || "No source lines available.";
      } catch {
        summaryEl.textContent = "Source context unavailable.";
      }
    } else {
      summaryEl.textContent = `Package / directory: ${node.file_path}`;
    }

    const syms = $("arch-detail-symbols");
    while (syms.firstChild) syms.removeChild(syms.firstChild);
    const childEdges = archState.edges.filter((e) => e.source === node.id && String(e.relation_type || "").startsWith("contains_"));
    const nodeById = new Map(archState.nodes.map((n) => [n.id, n]));
    if (!childEdges.length) {
      const none = document.createElement("span");
      none.className = "meta-text";
      none.textContent = "No child symbols";
      syms.appendChild(none);
    } else {
      for (const ce of childEdges.slice(0, 24)) {
        const cn = nodeById.get(ce.target);
        if (!cn) continue;
        const tag = document.createElement("button");
        tag.type = "button";
        tag.className = "lang-tag";
        tag.textContent = `${cn.label} (${cn.node_kind})`;
        tag.addEventListener("click", () => selectDetailedNode(cn));
        syms.appendChild(tag);
      }
    }

    const outEdges = archState.edges.filter((e) => e.source === node.id);
    const inEdges = archState.edges.filter((e) => e.target === node.id);
    const renderRelButtons = (containerId, edgeList, isOutgoing) => {
      const root = $(containerId);
      while (root.firstChild) root.removeChild(root.firstChild);
      if (!edgeList.length) {
        const none = document.createElement("div");
        none.className = "meta-text";
        none.textContent = "None";
        root.appendChild(none);
        return;
      }
      for (const e of edgeList.slice(0, 25)) {
        const otherId = isOutgoing ? e.target : e.source;
        const other = nodeById.get(otherId);
        if (!other) continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "dep-item";
        const pSpan = document.createElement("span");
        pSpan.className = "dep-path";
        pSpan.textContent = other.label;
        const tSpan = document.createElement("span");
        tSpan.textContent = e.relation_type || "related";
        btn.append(pSpan, tSpan);
        btn.addEventListener("click", () => selectDetailedNode(other));
        root.appendChild(btn);
      }
    };
    renderRelButtons("arch-detail-outgoing", outEdges, true);
    renderRelButtons("arch-detail-incoming", inEdges, false);
  }

  async function selectNode(fileId) {
    if (archState.graphMode === "detailed") {
      const node = archState.nodes.find((n) => n.id === fileId);
      if (node) return selectDetailedNode(node);
      return;
    }
    if (!fileId || String(fileId).startsWith("unresolved:")) return;
    archState.selectedNodeId = fileId;
    scheduleDraw();

    const panel = $("arch-detail-panel");
    panel.classList.remove("hidden");
    const detail = await window.DashboardApi.apiJson(
      `/api/dashboard/projects/${archState.projectId}/architecture/nodes/${fileId}`
    );

    $("arch-detail-title").textContent = detail.label;
    const meta = $("arch-detail-meta");
    while (meta.firstChild) meta.removeChild(meta.firstChild);
    const lines = [
      ["Path", detail.relative_path],
      ["Language", `${detail.language} (${detail.file_type})`],
      ["Symbols / In / Out", `${detail.symbols.length} / ${detail.incoming.length} / ${detail.outgoing.length}`],
      ["Size", `${detail.file_size} bytes`],
    ];
    for (const [k, v] of lines) {
      const row = document.createElement("div");
      row.className = "bar-meta";
      const kl = document.createElement("span");
      kl.className = "kv-label";
      kl.textContent = k;
      const vl = document.createElement("span");
      vl.className = "kv-val";
      vl.textContent = v;
      vl.title = v;
      row.append(kl, vl);
      meta.appendChild(row);
    }

    $("arch-detail-summary").textContent = detail.summary || "No summary available.";

    const syms = $("arch-detail-symbols");
    while (syms.firstChild) syms.removeChild(syms.firstChild);
    if (!detail.symbols.length) {
      const none = document.createElement("span");
      none.className = "meta-text";
      none.textContent = "None";
      syms.appendChild(none);
    } else {
      for (const s of detail.symbols.slice(0, 20)) {
        const tag = document.createElement("span");
        tag.className = "lang-tag";
        tag.textContent = `${s.symbol_name} (${s.symbol_kind})`;
        syms.appendChild(tag);
      }
    }

    renderDepList("arch-detail-outgoing", detail.outgoing);
    renderDepList("arch-detail-incoming", detail.incoming);
  }

  function clearSelection() {
    archState.selectedNodeId = null;
    $("arch-detail-panel").classList.add("hidden");
    scheduleDraw();
  }

  function navigateToNode(fileId) {
    if (!fileId) return;
    if (archState.positions.has(fileId)) {
      selectNode(fileId);
    } else {
      archState.focusNodeId = fileId;
      loadGraph(archState.projectId).then(() => selectNode(fileId));
    }
  }

  function renderDepList(containerId, items) {
    const root = $(containerId);
    while (root.firstChild) root.removeChild(root.firstChild);
    if (!items.length) {
      const none = document.createElement("div");
      none.className = "meta-text";
      none.textContent = "None";
      root.appendChild(none);
      return;
    }
    for (const item of items) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "dep-link";
      const pathSpan = document.createElement("span");
      pathSpan.textContent = item.path;
      const typeSpan = document.createElement("span");
      typeSpan.textContent = item.is_resolved ? item.dependency_type : "unresolved";
      btn.append(pathSpan, typeSpan);
      if (!item.is_resolved || !item.file_id) {
        btn.disabled = true;
      } else {
        btn.addEventListener("click", () => navigateToNode(item.file_id));
      }
      root.appendChild(btn);
    }
  }

  function updateStateBanners(data, lang, search) {
    const emptyEl = $("arch-empty");
    const bannerEl = $("arch-banner");
    const s = data.statistics || {};

    bannerEl.classList.add("hidden");
    bannerEl.classList.remove("is-warn", "is-err");

    const eligible = safeNum(s.eligible_modules) ?? 0;
    const analyzed = safeNum(s.analyzed_modules) ?? 0;
    const totalEdges = safeNum(s.total_edges) ?? 0;
    const unsupported = safeNum(s.unsupported_files) ?? 0;

    if (data.nodes.length === 0) {
      if (eligible === 0) {
        emptyEl.textContent = `No supported source modules (Python, TypeScript, JavaScript) found. ${unsupported} non-code file(s) excluded.`;
      } else if (lang || search) {
        emptyEl.textContent = "No dependency nodes match the current filter or search.";
      } else {
        emptyEl.textContent = "No dependency nodes available for this project.";
      }
      emptyEl.classList.remove("hidden");
      return;
    }

    emptyEl.classList.add("hidden");
    const notices = [];
    if (data.is_partial) {
      const realCount = data.nodes.filter((nd) => !nd.is_unresolved).length;
      const totalMatch = safeNum(data.total_matching_nodes) ?? realCount;
      notices.push(`Partial graph: showing ${realCount} of ${totalMatch} matching modules.`);
    }
    if (eligible > 0 && analyzed === 0) {
      notices.push(`Analysis pending: ${eligible} eligible source modules found, 0 analyzed yet. No dependency relationships have been extracted.`);
      bannerEl.classList.add("is-warn");
    } else if (analyzed > 0 && totalEdges === 0 && !archState.focusNodeId) {
      notices.push("No dependency relationships have been extracted for this project.");
    }

    if (notices.length > 0) {
      bannerEl.textContent = notices.join(" ");
      bannerEl.classList.remove("hidden");
    }
  }

  function applyDetailedFilterAndLayout() {
    const raw = archState.rawDetailedData;
    if (!raw) return;
    const allNodes = raw.nodes || [];
    const allEdges = raw.edges || [];

    // Hide descendants of collapsed nodes
    const hiddenIds = new Set();
    const childrenOf = new Map();
    for (const e of allEdges) {
      if (String(e.relation_type || "").startsWith("contains_")) {
        if (!childrenOf.has(e.source)) childrenOf.set(e.source, []);
        childrenOf.get(e.source).push(e.target);
      }
    }
    const stack = [...archState.collapsedIds];
    while (stack.length) {
      const cur = stack.pop();
      for (const ch of childrenOf.get(cur) || []) {
        if (!hiddenIds.has(ch)) {
          hiddenIds.add(ch);
          stack.push(ch);
        }
      }
    }

    archState.nodes = allNodes.filter((n) => !hiddenIds.has(n.id));
    const visIds = new Set(archState.nodes.map((n) => n.id));
    archState.edges = allEdges.filter((e) => visIds.has(e.source) && visIds.has(e.target));

    buildAdjacency(archState.nodes, archState.edges);
    assignCommunities(archState.nodes, archState.edges);

    const statsEl = $("arch-detailed-stats");
    if (statsEl) {
      statsEl.textContent = `${archState.nodes.length} nodes · ${archState.edges.length} edges (${raw.symbol_count || 0} symbols)`;
    }

    const emptyEl = $("arch-empty");
    const bannerEl = $("arch-banner");
    if (archState.nodes.length === 0) {
      emptyEl.textContent = "No symbols or files match the current Detailed filter.";
      emptyEl.classList.remove("hidden");
      bannerEl.classList.add("hidden");
    } else {
      emptyEl.classList.add("hidden");
      if (raw.is_partial) {
        bannerEl.textContent = `Detailed view bounded: showing ${raw.files_included} of ${raw.total_files_matched} matching files (${raw.symbol_count} symbols). Use Search or Symbol filter to narrow.`;
        bannerEl.classList.remove("hidden", "is-err");
        bannerEl.classList.add("is-warn");
      } else {
        bannerEl.classList.add("hidden");
      }
    }

    resizeCanvas();
    const rect = $("arch-canvas").getBoundingClientRect();
    archState.positions = layoutNodes(archState.nodes, archState.edges, rect.width || 1100, rect.height || 700);
    archState.metrics.nodeCount = archState.nodes.length;
    archState.metrics.edgeCount = archState.edges.length;
    fitView();
  }

  async function loadGraph(projectId) {
    const tInit = performance.now();
    archState.projectId = projectId;
    if (!projectId) return;

    const lang = $("arch-lang-filter").value;
    const search = $("arch-search-input").value.trim();
    archState.searchTerm = search;

    if (archState.graphMode === "detailed") {
      const symKind = $("arch-symbol-filter")?.value || "";
      const fw = $("arch-framework-filter")?.value || "";
      archState.symbolKind = symKind;
      const dParams = new URLSearchParams({ limit: "45" });
      if (lang) dParams.set("language", lang);
      if (fw) dParams.set("framework", fw);
      if (search) dParams.set("search", search);
      if (symKind) dParams.set("symbol_kind", symKind);
      if (archState.focusNodeId) dParams.set("focus_file_id", archState.focusNodeId);
      try {
        archState.rawDetailedData = await window.DashboardApi.apiJson(
          `/api/dashboard/projects/${projectId}/architecture/detailed?${dParams.toString()}`
        );
        populateDynamicDetailedFilters(archState.rawDetailedData);
        applyDetailedFilterAndLayout();
        archState.metrics.initMs = Math.round((performance.now() - tInit) * 10) / 10;
      } catch (err) {
        const bannerEl = $("arch-banner");
        bannerEl.textContent = `Failed to load detailed architecture graph: ${err.message}`;
        bannerEl.classList.remove("hidden", "is-warn");
        bannerEl.classList.add("is-err");
      }
      return;
    }

    const params = new URLSearchParams({
      limit: "120",
      include_unresolved: "true",
    });
    if (lang) params.set("language", lang);
    if (search) params.set("search", search);
    if (archState.focusNodeId) params.set("focus_file_id", archState.focusNodeId);

    let data;
    try {
      data = await window.DashboardApi.apiJson(
        `/api/dashboard/projects/${projectId}/architecture?${params.toString()}`
      );
    } catch (err) {
      const bannerEl = $("arch-banner");
      bannerEl.textContent = `Failed to load architecture graph: ${err.message}`;
      bannerEl.classList.remove("hidden", "is-warn");
      bannerEl.classList.add("is-err");
      return;
    }

    archState.nodes = data.nodes || [];
    archState.edges = data.edges || [];
    buildAdjacency(archState.nodes, archState.edges);
    assignCommunities(archState.nodes, archState.edges);
    updateStateBanners(data, lang, search);

    resizeCanvas();
    const rect = $("arch-canvas").getBoundingClientRect();
    archState.positions = layoutNodes(archState.nodes, archState.edges, rect.width || 1100, rect.height || 700);
    archState.metrics.nodeCount = archState.nodes.length;
    archState.metrics.edgeCount = archState.edges.length;
    fitView();
    archState.metrics.initMs = Math.round((performance.now() - tInit) * 10) / 10;

    if (search) {
      const hits = archState.nodes.filter((n) => n.file_path.toLowerCase().includes(search.toLowerCase()));
      if (hits.length > 0) centerOnNodes(hits);
    }
  }

  function applyZoomAtCenter(factor) {
    const canvas = $("arch-canvas");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    const nextScale = Math.min(3.5, Math.max(0.2, archState.scale * factor));
    const ratio = nextScale / archState.scale;
    archState.offsetX = cx - (cx - archState.offsetX) * ratio;
    archState.offsetY = cy - (cy - archState.offsetY) * ratio;
    archState.scale = nextScale;
    scheduleDraw();
  }

  function populateDynamicDetailedFilters(data) {
    if (!data) return;
    const syncSelect = (selId, items, defaultLabel) => {
      const sel = $(selId);
      if (!sel || !Array.isArray(items)) return;
      const cur = sel.value;
      while (sel.firstChild) sel.removeChild(sel.firstChild);
      const def = document.createElement("option");
      def.value = "";
      def.textContent = defaultLabel;
      sel.appendChild(def);
      for (const it of items) {
        if (!it) continue;
        const opt = document.createElement("option");
        opt.value = it;
        opt.textContent = it;
        sel.appendChild(opt);
      }
      if (items.includes(cur)) sel.value = cur;
    };
    if (data.available_languages && data.available_languages.length) {
      syncSelect("arch-lang-filter", data.available_languages, "All Languages");
    }
    syncSelect("arch-framework-filter", data.available_frameworks || [], "All Frameworks");
    const fwSel = $("arch-framework-filter");
    if (fwSel) fwSel.classList.toggle("hidden", !(data.available_frameworks && data.available_frameworks.length));
    syncSelect("arch-symbol-filter", data.available_symbol_types || [], "All Symbols");
  }

  function setGraphMode(mode) {
    const next = mode === "detailed" ? "detailed" : "overview";
    if (archState.graphMode === next) return;
    archState.graphMode = next;
    archState.selectedNodeId = null;
    archState.collapsedIds.clear();
    $("arch-detail-panel")?.classList.add("hidden");
    $("arch-mode-overview")?.classList.toggle("active", next === "overview");
    $("arch-mode-detailed")?.classList.toggle("active", next === "detailed");
    $("arch-symbol-filter")?.classList.toggle("hidden", next !== "detailed");
    if (next !== "detailed") $("arch-framework-filter")?.classList.add("hidden");
    $("arch-detailed-legend")?.classList.toggle("hidden", next !== "detailed");
    if (archState.projectId) {
      loadGraph(archState.projectId);
    }
  }

  function bindEvents() {
    if (archState.initialized) return;
    archState.initialized = true;

    const canvas = $("arch-canvas");
    canvas.addEventListener("mousedown", (e) => {
      archState.dragging = true;
      archState.dragMoved = false;
      archState.dragStartX = e.clientX;
      archState.dragStartY = e.clientY;
    });
    window.addEventListener("mousemove", (e) => {
      if (archState.dragging) {
        const dx = e.clientX - archState.dragStartX;
        const dy = e.clientY - archState.dragStartY;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) archState.dragMoved = true;
        archState.offsetX += dx;
        archState.offsetY += dy;
        archState.dragStartX = e.clientX;
        archState.dragStartY = e.clientY;
        scheduleDraw();
        return;
      }
      if (e.target !== canvas) return;
      const hit = hitTest(e.clientX, e.clientY);
      const tip = $("arch-tooltip");
      const prevHover = archState.hoveredNodeId;
      if (hit) {
        archState.hoveredNodeId = hit.id;
        tip.textContent = formatTooltip(hit);
        const rect = canvas.getBoundingClientRect();
        tip.style.left = `${e.clientX - rect.left + 12}px`;
        tip.style.top = `${e.clientY - rect.top + 12}px`;
        tip.classList.remove("hidden");
      } else {
        archState.hoveredNodeId = null;
        tip.classList.add("hidden");
      }
      if (prevHover !== archState.hoveredNodeId) scheduleDraw();
    });
    window.addEventListener("mouseup", (e) => {
      if (!archState.dragging) return;
      archState.dragging = false;
      if (!archState.dragMoved && e.target === canvas) {
        const hit = hitTest(e.clientX, e.clientY);
        if (hit) {
          selectNode(hit.id);
        } else if (archState.selectedNodeId) {
          clearSelection();
        }
      }
    });
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.12 : 0.89;
        applyZoomAtCenter(factor);
      },
      { passive: false }
    );

    $("arch-mode-overview")?.addEventListener("click", () => setGraphMode("overview"));
    $("arch-mode-detailed")?.addEventListener("click", () => setGraphMode("detailed"));
    $("arch-symbol-filter")?.addEventListener("change", () => {
      if (archState.graphMode === "detailed") loadGraph(archState.projectId);
    });
    $("arch-framework-filter")?.addEventListener("change", () => {
      if (archState.graphMode === "detailed") loadGraph(archState.projectId);
    });
    $("arch-zoom-in").addEventListener("click", () => applyZoomAtCenter(1.22));
    $("arch-zoom-out").addEventListener("click", () => applyZoomAtCenter(0.8));
    $("arch-btn-fit").addEventListener("click", fitView);
    $("arch-btn-reset").addEventListener("click", () => {
      clearSelection();
      archState.focusNodeId = null;
      archState.collapsedIds.clear();
      $("arch-search-input").value = "";
      $("arch-lang-filter").value = "";
      if ($("arch-symbol-filter")) $("arch-symbol-filter").value = "";
      loadGraph(archState.projectId);
    });
    $("arch-lang-filter").addEventListener("change", () => loadGraph(archState.projectId));
    $("arch-search-input").addEventListener("input", (e) => {
      archState.searchTerm = e.target.value.trim();
      scheduleDraw();
    });
    $("arch-search-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        archState.focusNodeId = null;
        loadGraph(archState.projectId);
      }
    });
    $("arch-detail-close").addEventListener("click", clearSelection);
    $("arch-btn-focus").addEventListener("click", () => {
      if (archState.graphMode === "detailed") return;
      if (archState.selectedNodeId) {
        archState.focusNodeId = archState.selectedNodeId;
        loadGraph(archState.projectId);
      }
    });
    window.addEventListener("resize", () => {
      if (!$("architecture-view").classList.contains("hidden")) {
        resizeCanvas();
        fitView();
      }
    });
  }

  return {
    async open(projectId) {
      bindEvents();
      archState.selectedNodeId = null;
      archState.focusNodeId = null;
      $("arch-detail-panel").classList.add("hidden");

      const qs = new URLSearchParams(window.location.search);
      const qLang = qs.get("lang");
      if (qLang !== null) $("arch-lang-filter").value = qLang;
      const qSearch = qs.get("search");
      if (qSearch !== null && $("arch-search-input")) {
        $("arch-search-input").value = qSearch;
      }

      await loadGraph(projectId);
      const qSel = qs.get("select");
      if (qSel && archState.nodes.length > 0) {
        const match = archState.nodes.find((n) => n.id === qSel || n.label === qSel || n.file_path.endsWith(qSel));
        if (match) await selectNode(match.id);
      }
    },
    selectNode(fileId) {
      return selectNode(fileId);
    },
    getMetrics() {
      return { ...archState.metrics };
    },
    clear() {
      archState.selectedNodeId = null;
      archState.focusNodeId = null;
      archState.nodes = [];
      archState.edges = [];
      $("arch-detail-panel").classList.add("hidden");
    },
    _internals: {
      getUsableViewport,
      buildAdjacency,
      assignCommunities,
      layoutNodes,
      placeLabels,
      nodeRadius,
      fitView,
      archState,
    },
  };
})();
