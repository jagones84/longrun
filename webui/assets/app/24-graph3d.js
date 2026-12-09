/* 24-graph3d.js — the 3D codebase map: a canvas force-layout of the indexed
   codebase, with the wiki-graph interactions the operator asked for (click a node
   for its detail sidebar, group filter, search box, hover tooltip, zoom/pan,
   expand on demand).

   WHY NO 3D LIBRARY. The panel draws a few hundred nodes; a WebGL/three.js bundle
   is ~600 KB parsed on every load for a view that is mostly circles and lines. The
   layout is a small velocity-Verlet force sim and the projection is one rotation
   plus a perspective divide, both a few dozen lines — so the panel ships as ONE
   file with no dependency and no build step.

   EFFICIENCY CONTRACT (the reason this file is written the way it is):
     * the simulation RUNS ONLY WHILE IT IS MOVING — it stops itself once the
       kinetic energy stays under a threshold, so a settled graph costs 0 fps of
       CPU instead of a permanent requestAnimationFrame loop;
     * repulsion has a CUT-OFF radius, so the O(n^2) pass skips most pairs;
     * LOD: labels are drawn only above a zoom threshold, and only for nodes near
       the camera — the label pass is the expensive part of a 2D canvas;
     * the node set is CAPPED on load and grows only on demand (double-click a
       directory hub), so a 5,000-file index cannot freeze the tab.

   AUTH: this file is loaded BOTH by the SPA (index.html) and by the standalone
   deck (graph3d.html). It therefore imports NOTHING. When the SPA's `window.api`
   helper exists it is used (same auth path as every other panel); otherwise the
   fetch carries the same bearer token the deck's own Api class uses
   (localStorage "sf_token", or ?token= on first load).
*/
"use strict";

/* ------------------------------------------------------------------ config -- */

/** How many file nodes the FIRST build keeps. The rest wait for an expand. */
const G3D_INITIAL_CAP = 220;
/** How many extra file nodes one expand pulls in. */
const G3D_EXPAND_STEP = 140;
/** Above this on-screen scale a node's label is drawn (LOD). */
const G3D_LABEL_MIN_SCALE = 0.55;
/** A node is "picked" by a pointer within this many CSS pixels of its centre. */
const G3D_PICK_PX = 14;
/** Simulation stops when the mean speed stays under this for G3D_SETTLE_FRAMES. */
const G3D_SETTLE_EPS = 0.02;
const G3D_SETTLE_FRAMES = 24;
/** Hard ceiling on simulated ticks, so a pathological graph always ends. */
const G3D_MAX_TICKS = 900;

/* --------------------------------------------------------- the ONE adapter -- */

/* THE ADAPTER. Everything the panel knows about the harness lives in these two
   functions. When the recon job (J157) lands the real graph endpoint, change
   `G3D_ENDPOINT` — that is the whole edit. Nothing else in this file names a URL.

   Current target: `GET /api/codebase/files?session=<sid>`
     -> {workspace, files: [{path, lang, chunks}]}
   The panel derives the graph from that flat list (see `graph3dBuildGraph`):
   workspace -> directory hubs -> files. When the recon exposes real edges
   (imports / calls), only `graph3dLoadGraph` and `graph3dBuildGraph` change. */
const G3D_ENDPOINT = "/api/codebase/files";

/** The session the codebase index is scoped to (the SPA's own query shape). */
function graph3dSessionQS(session) {
  const sid = session || new URLSearchParams(location.search).get("session") || "";
  return sid ? "?session=" + encodeURIComponent(sid) : "";
}

/** The bearer token, from the SAME source every other surface uses. */
function graph3dToken() {
  try {
    const qs = new URLSearchParams(location.search);
    const t = localStorage.getItem("sf_token") || qs.get("token") || "";
    if (qs.get("token")) localStorage.setItem("sf_token", t);
    return t;
  } catch (e) { return ""; }
}

/**
 * graph3dLoadGraph — THE ADAPTER. Returns the raw indexed-file list.
 *
 * Reuses the SPA's `window.api` when present (identical auth and error shape to
 * every other panel); in the standalone deck it falls back to a plain fetch with
 * the bearer token. Both paths return the same object, so the caller never
 * branches on which surface it is running in.
 */
async function graph3dLoadGraph(opts) {
  const o = opts || {};
  const url = G3D_ENDPOINT + graph3dSessionQS(o.session);
  if (typeof window !== "undefined" && typeof window.api === "function") {
    return await window.api("GET", url);
  }
  const headers = {};
  const tok = graph3dToken();
  if (tok) headers.Authorization = "Bearer " + tok;
  const r = await fetch(url, { headers: headers });
  if (!r.ok) return { error: r.status + " " + r.statusText, files: [] };
  try { return await r.json(); } catch (e) { return { files: [] }; }
}

/* --------------------------------------------------------------- utilities -- */

const g3dEsc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
const g3dClamp = (v, a, b) => (v < a ? a : (v > b ? b : v));

/** The group a path belongs to: its first directory segment, else its language. */
function g3dGroupOf(file) {
  const p = String((file && file.path) || "");
  const i = p.indexOf("/");
  if (i > 0) return p.slice(0, i);
  return String((file && file.lang) || "root") || "root";
}

/** A stable colour per group, from a fixed hue wheel (no random per reload). */
function g3dColor(group, groups) {
  const i = Math.max(0, groups.indexOf(group));
  const hue = (i * 47) % 360;
  return "hsl(" + hue + " 68% 58%)";
}

/* ------------------------------------------------------------ graph build -- */

/**
 * graph3dBuildGraph — flat indexed files -> a drawable graph.
 *
 * Shape: workspace -> directory hub -> file. That is a real tree derived from the
 * data (no invented edges), it is O(n) to build, and the force layout turns it
 * into the constellation the operator asked for. `cap` bounds the file nodes; the
 * remainder is kept aside so `expand` can pull it in on demand.
 */
function graph3dBuildGraph(payload, cap) {
  const files = ((payload || {}).files || []).filter(f => f && f.path);
  const limit = Math.max(1, cap || G3D_INITIAL_CAP);
  // Heaviest first: the files with the most chunks are the ones worth seeing.
  const sorted = files.slice().sort((a, b) => (b.chunks || 0) - (a.chunks || 0));
  const shown = sorted.slice(0, limit);
  const rest = sorted.slice(limit);

  const groups = [];
  const nodes = [];
  const links = [];
  const byId = {};
  const add = (n) => { nodes.push(n); byId[n.id] = n; return n; };

  const ws = String((payload || {}).workspace || "workspace");
  const root = add({ id: "ws", kind: "root", label: ws.split("/").pop() || "workspace",
                     group: "workspace", chunks: 0, deg: 0, x: 0, y: 0, z: 0,
                     vx: 0, vy: 0, vz: 0 });
  const hubs = {};
  for (const f of shown) {
    const g = g3dGroupOf(f);
    if (groups.indexOf(g) < 0) groups.push(g);
    if (!hubs[g]) {
      hubs[g] = add({ id: "dir:" + g, kind: "dir", label: g, group: g, chunks: 0,
                      deg: 0, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0 });
      links.push({ s: root.id, t: hubs[g].id, w: 1 });
    }
    const id = "f:" + f.path;
    const n = add({ id: id, kind: "file", label: f.path, group: g,
                    lang: String(f.lang || ""), chunks: Number(f.chunks || 0),
                    deg: 0, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0 });
    links.push({ s: hubs[g].id, t: n.id, w: 1 });
    hubs[g].chunks += n.chunks;
  }
  for (const l of links) {
    if (byId[l.s]) byId[l.s].deg++;
    if (byId[l.t]) byId[l.t].deg++;
  }
  // Seed positions on a sphere per group, so the first frames already read as
  // clusters instead of a random cloud the sim must untangle.
  const gi = {};
  groups.forEach((g, i) => { gi[g] = i; });
  const ng = Math.max(1, groups.length);
  for (const n of nodes) {
    if (n.kind === "root") continue;
    const a = (gi[n.group] || 0) / ng * Math.PI * 2;
    const r = n.kind === "dir" ? 90 : 190;
    const j = (Math.random() - 0.5) * 40;
    n.x = Math.cos(a) * r + j;
    n.y = (Math.random() - 0.5) * 120 + j;
    n.z = Math.sin(a) * r + j;
  }
  return { nodes: nodes, links: links, groups: groups, rest: rest,
           workspace: ws, total: files.length };
}

/* ------------------------------------------------------------- simulation -- */

const G3D_REPULSE = 2600;
const G3D_REPULSE_CUT2 = 260 * 260;
const G3D_SPRING = 0.035;
const G3D_SPRING_LEN = 46;
const G3D_GRAVITY = 0.0016;
const G3D_DAMPING = 0.86;

/** One velocity-Verlet step. Mutates the nodes' velocity and position. */
function graph3dStep(g) {
  const nodes = g.nodes, n = nodes.length;
  for (let i = 0; i < n; i++) {
    const a = nodes[i];
    for (let j = i + 1; j < n; j++) {
      const b = nodes[j];
      let dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
      let d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > G3D_REPULSE_CUT2) continue;      // cut-off: the cheap half
      if (d2 < 1e-4) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; dz = Math.random() - 0.5; d2 = 1e-3; }
      const inv = 1 / Math.sqrt(d2);
      const f = G3D_REPULSE / d2;
      const fx = dx * inv * f, fy = dy * inv * f, fz = dz * inv * f;
      a.vx += fx; a.vy += fy; a.vz += fz;
      b.vx -= fx; b.vy -= fy; b.vz -= fz;
    }
  }
  const byId = {};
  for (const nd of nodes) byId[nd.id] = nd;
  for (const l of g.links) {
    const a = byId[l.s], b = byId[l.t];
    if (!a || !b) continue;
    const dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z;
    const d = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-3;
    const f = (d - G3D_SPRING_LEN) * G3D_SPRING;
    const fx = dx / d * f, fy = dy / d * f, fz = dz / d * f;
    a.vx += fx; a.vy += fy; a.vz += fz;
    b.vx -= fx; b.vy -= fy; b.vz -= fz;
  }
  let energy = 0;
  for (const nd of nodes) {
    nd.vx -= nd.x * G3D_GRAVITY;
    nd.vy -= nd.y * G3D_GRAVITY;
    nd.vz -= nd.z * G3D_GRAVITY;
    nd.vx *= G3D_DAMPING; nd.vy *= G3D_DAMPING; nd.vz *= G3D_DAMPING;
    nd.x += nd.vx; nd.y += nd.vy; nd.z += nd.vz;
    energy += Math.abs(nd.vx) + Math.abs(nd.vy) + Math.abs(nd.vz);
  }
  return energy / Math.max(1, n);
}

/* ------------------------------------------------------------------ panel -- */

/** The live view. ONE instance per mounted host. */
function graph3dCreate(host, opts) {
  const o = opts || {};
  const state = {
    graph: null, error: "", loading: true, session: o.session || "",
    yaw: 0.6, pitch: -0.35, dist: 620, panX: 0, panY: 0,
    selected: null, hover: null, query: "", hidden: {},
    ticks: 0, settled: false, fps: 0, expanded: 0,
  };

  host.innerHTML =
    '<div class="g3d">' +
      '<div class="g3d-bar">' +
        '<input class="inp g3d-q" type="search" placeholder="find a file…" aria-label="search the map">' +
        '<span class="g3d-groups" role="group" aria-label="filter by group"></span>' +
        '<span class="g3d-spacer"></span>' +
        '<span class="g3d-stat" role="status" aria-live="polite"></span>' +
        '<button class="ghost g3d-fit" type="button" title="frame the whole graph">fit</button>' +
        '<button class="ghost g3d-x" type="button" title="close the map" aria-label="close">✕</button>' +
      '</div>' +
      '<div class="g3d-body">' +
        '<canvas class="g3d-cv" tabindex="0" aria-label="3D codebase map"></canvas>' +
        '<aside class="g3d-side" hidden></aside>' +
      '</div>' +
      '<div class="g3d-hint">drag = rotate · shift+drag = pan · wheel = zoom · click = details · double-click a hub = expand</div>' +
    '</div>';

  const cv = host.querySelector(".g3d-cv");
  const side = host.querySelector(".g3d-side");
  const stat = host.querySelector(".g3d-stat");
  const qbox = host.querySelector(".g3d-q");
  const gbox = host.querySelector(".g3d-groups");
  const ctx = cv.getContext("2d");
  let W = 0, H = 0, dpr = 1;
  let raf = 0, lastTs = 0, fpsAcc = 0, fpsN = 0;

  function resize() {
    const r = cv.getBoundingClientRect();
    dpr = Math.min(2, window.devicePixelRatio || 1);
    W = Math.max(1, Math.round(r.width));
    H = Math.max(1, Math.round(r.height));
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }

  /** Rotate + perspective-project every node. Cheap (n <= ~600) and reused by
      both the draw pass and pointer picking, so they can never disagree. */
  function project() {
    const g = state.graph;
    if (!g) return [];
    const cy = Math.cos(state.yaw), sy = Math.sin(state.yaw);
    const cp = Math.cos(state.pitch), sp = Math.sin(state.pitch);
    const focal = Math.min(W, H) * 1.25;
    const out = [];
    for (const n of g.nodes) {
      let x = n.x * cy - n.z * sy;
      let z = n.x * sy + n.z * cy;
      let y = n.y * cp - z * sp;
      z = n.y * sp + z * cp;
      const zz = z + state.dist;
      if (zz < 40) { out.push({ n: n, behind: true }); continue; }
      const k = focal / zz;
      const base = n.kind === "root" ? 13 : (n.kind === "dir" ? 9 : 5);
      out.push({ n: n, sx: W / 2 + x * k + state.panX, sy: H / 2 + y * k + state.panY,
                 r: Math.max(1.4, base * k * 0.55), z: zz, k: k, behind: false });
    }
    return out;
  }

  function visible(n) { return !state.hidden[n.group]; }

  function draw() {
    ctx.clearRect(0, 0, W, H);
    const g = state.graph;
    if (!g) return;
    const pts = project();
    const byId = {};
    for (const p of pts) byId[p.n.id] = p;
    const q = state.query.trim().toLowerCase();
    // Links first (they are the background), dimmer when far.
    ctx.lineWidth = 1;
    for (const l of g.links) {
      const a = byId[l.s], b = byId[l.t];
      if (!a || !b || a.behind || b.behind) continue;
      if (!visible(a.n) || !visible(b.n)) continue;
      const far = Math.max(a.z, b.z);
      ctx.strokeStyle = "rgba(130,150,180," + g3dClamp(0.42 - far / 2600, 0.05, 0.42) + ")";
      ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke();
    }
    // Nodes back-to-front, so nearer ones overlap correctly.
    const order = pts.filter(p => !p.behind && visible(p.n)).sort((p, r) => r.z - p.z);
    const scale = state.dist > 0 ? 620 / state.dist : 1;
    for (const p of order) {
      const n = p.n;
      const hit = q && n.label.toLowerCase().indexOf(q) >= 0;
      const dim = q && !hit;
      ctx.globalAlpha = dim ? 0.25 : 1;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, p.r, 0, Math.PI * 2);
      ctx.fillStyle = n.kind === "root" ? "#e8eef7" : g3dColor(n.group, g.groups);
      ctx.fill();
      if (state.selected === n.id || state.hover === n.id || hit) {
        ctx.strokeStyle = hit ? "#ffd166" : "#ffffff";
        ctx.lineWidth = hit ? 2.4 : 1.6;
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }
    // LOD: labels only above the zoom threshold, and only for the nearest slice.
    if (scale >= G3D_LABEL_MIN_SCALE) {
      ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.textBaseline = "middle";
      let drawn = 0;
      for (const p of order) {
        if (drawn >= 90) break;                 // hard cap: the label pass is the cost
        const n = p.n;
        if (n.kind === "file" && p.r < 2.6 && state.selected !== n.id) continue;
        if (q && n.label.toLowerCase().indexOf(q) < 0) continue;
        const short = n.kind === "file" ? n.label.split("/").pop() : n.label;
        ctx.fillStyle = "rgba(226,233,244,0.86)";
        ctx.fillText(short.length > 34 ? short.slice(0, 33) + "…" : short, p.sx + p.r + 4, p.sy);
        drawn++;
      }
    }
  }

  function tick(ts) {
    raf = 0;
    const g = state.graph;
    if (!g) return;
    const dt = lastTs ? Math.min(50, ts - lastTs) : 16;
    lastTs = ts;
    fpsAcc += dt; fpsN++;
    if (fpsAcc >= 500) { state.fps = Math.round(1000 / (fpsAcc / fpsN)); fpsAcc = 0; fpsN = 0; paintStat(); }
    if (!state.settled && state.ticks < G3D_MAX_TICKS) {
      const e = graph3dStep(g);
      state.ticks++;
      if (e < G3D_SETTLE_EPS) {
        state.calm = (state.calm || 0) + 1;
        if (state.calm >= G3D_SETTLE_FRAMES) state.settled = true;
      } else state.calm = 0;
    }
    draw();
    // The loop STOPS itself: a settled graph costs no frames until an interaction
    // wakes it (`wake`). This is the whole efficiency contract in one line.
    if (!state.settled || state.hover || state.dragging) raf = requestAnimationFrame(tick);
  }

  function wake(reset) {
    if (reset) { state.settled = false; state.ticks = 0; state.calm = 0; }
    lastTs = 0;
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function paintStat() {
    const g = state.graph;
    if (!g) { stat.textContent = state.loading ? "loading…" : (state.error || "no index"); return; }
    stat.textContent = g.nodes.length + " nodes · " + g.links.length + " links" +
      (g.total > g.nodes.length - g.groups.length - 1
        ? " · " + (g.total - (g.nodes.length - g.groups.length - 1)) + " more" : "") +
      (state.fps ? " · " + state.fps + " fps" : "") + (state.settled ? " · settled" : "");
  }

  function paintGroups() {
    const g = state.graph;
    if (!g) { gbox.innerHTML = ""; return; }
    gbox.innerHTML = g.groups.map(name =>
      '<button type="button" class="g3d-chip' + (state.hidden[name] ? " off" : "") +
      '" data-g="' + g3dEsc(name) + '" title="show/hide this group">' +
      '<i style="background:' + g3dColor(name, g.groups) + '"></i>' + g3dEsc(name) + "</button>").join("");
    gbox.querySelectorAll(".g3d-chip").forEach(b => {
      b.onclick = () => {
        const k = b.getAttribute("data-g");
        state.hidden[k] = !state.hidden[k];
        paintGroups(); wake(false);
      };
    });
  }

  function paintSide() {
    const g = state.graph;
    const n = g && state.selected ? g.nodes.filter(x => x.id === state.selected)[0] : null;
    if (!n) { side.hidden = true; side.innerHTML = ""; return; }
    const nb = [];
    for (const l of g.links) {
      const other = l.s === n.id ? l.t : (l.t === n.id ? l.s : null);
      if (!other) continue;
      const on = g.nodes.filter(x => x.id === other)[0];
      if (on) nb.push(on);
    }
    side.hidden = false;
    side.innerHTML =
      '<div class="g3d-side-h">' + g3dEsc(n.kind) + "</div>" +
      '<div class="g3d-side-t" title="' + g3dEsc(n.label) + '">' + g3dEsc(n.label) + "</div>" +
      '<dl class="g3d-kv">' +
        (n.lang ? "<dt>language</dt><dd>" + g3dEsc(n.lang) + "</dd>" : "") +
        (n.kind === "file" ? "<dt>chunks</dt><dd>" + n.chunks + "</dd>" : "") +
        "<dt>links</dt><dd>" + n.deg + "</dd>" +
      "</dl>" +
      (nb.length ? '<div class="g3d-side-h">connected</div><div class="g3d-nb">' +
        nb.slice(0, 40).map(x => '<button type="button" class="g3d-nb-i" data-id="' +
          g3dEsc(x.id) + '">' + g3dEsc(x.label.split("/").pop()) + "</button>").join("") +
        "</div>" : "");
    side.querySelectorAll(".g3d-nb-i").forEach(b => {
      b.onclick = () => { state.selected = b.getAttribute("data-id"); paintSide(); wake(false); };
    });
  }

  /** Pick the nearest node to a pointer, in screen space (uses the SAME
      projection the draw pass used, so what you click is what you saw). */
  function pick(cx, cy) {
    const pts = project();
    let best = null, bestD = G3D_PICK_PX;
    for (const p of pts) {
      if (p.behind || !visible(p.n)) continue;
      const d = Math.hypot(p.sx - cx, p.sy - cy) - p.r;
      if (d < bestD) { bestD = d; best = p.n; }
    }
    return best;
  }

  /* ---- pointer ---- */
  let drag = null;
  cv.addEventListener("pointerdown", e => {
    cv.setPointerCapture(e.pointerId);
    drag = { x: e.clientX, y: e.clientY, pan: e.shiftKey, moved: 0 };
    state.dragging = true;
  });
  cv.addEventListener("pointermove", e => {
    const r = cv.getBoundingClientRect();
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      drag.x = e.clientX; drag.y = e.clientY;
      drag.moved += Math.abs(dx) + Math.abs(dy);
      if (drag.pan) { state.panX += dx; state.panY += dy; }
      else { state.yaw += dx * 0.006; state.pitch = g3dClamp(state.pitch + dy * 0.006, -1.45, 1.45); }
      wake(false);
      return;
    }
    const hit = pick(e.clientX - r.left, e.clientY - r.top);
    const id = hit ? hit.id : null;
    if (id !== state.hover) {
      state.hover = id;
      cv.title = hit ? (hit.label + (hit.chunks ? "  ·  " + hit.chunks + " chunks" : "")) : "";
      wake(false);
    }
  });
  function endDrag(e) {
    if (!drag) return;
    const wasClick = drag.moved < 5;
    const pan = drag.pan;
    drag = null; state.dragging = false;
    if (wasClick && !pan) {
      const r = cv.getBoundingClientRect();
      const hit = pick(e.clientX - r.left, e.clientY - r.top);
      state.selected = hit ? hit.id : null;
      paintSide();
    }
    wake(false);
  }
  cv.addEventListener("pointerup", endDrag);
  cv.addEventListener("pointercancel", endDrag);
  cv.addEventListener("dblclick", e => {
    const r = cv.getBoundingClientRect();
    const hit = pick(e.clientX - r.left, e.clientY - r.top);
    if (hit && (hit.kind === "dir" || hit.kind === "root")) expand(hit.group);
  });
  cv.addEventListener("wheel", e => {
    e.preventDefault();
    state.dist = g3dClamp(state.dist * (e.deltaY > 0 ? 1.12 : 0.89), 120, 2600);
    wake(false);
  }, { passive: false });

  qbox.addEventListener("input", () => { state.query = qbox.value || ""; wake(false); });
  qbox.addEventListener("keydown", e => {
    if (e.key !== "Enter") return;
    const q = state.query.trim().toLowerCase();
    if (!q || !state.graph) return;
    const hit = state.graph.nodes.filter(n => n.label.toLowerCase().indexOf(q) >= 0)[0];
    if (hit) { state.selected = hit.id; paintSide(); }
  });
  host.querySelector(".g3d-fit").onclick = () => {
    state.yaw = 0.6; state.pitch = -0.35; state.dist = 620; state.panX = 0; state.panY = 0;
    wake(false);
  };
  host.querySelector(".g3d-x").onclick = () => { if (o.onClose) o.onClose(); };

  /** Expand: pull G3D_EXPAND_STEP more files in, preferring the given group. */
  function expand(group) {
    const g = state.graph;
    if (!g || !g.rest.length) return;
    const pick1 = group ? g.rest.filter(f => g3dGroupOf(f) === group) : [];
    const take = (pick1.length ? pick1 : g.rest).slice(0, G3D_EXPAND_STEP);
    const taken = new Set(take.map(f => "f:" + f.path));
    g.rest = g.rest.filter(f => !taken.has("f:" + f.path));
    const byId = {};
    for (const n of g.nodes) byId[n.id] = n;
    for (const f of take) {
      const grp = g3dGroupOf(f);
      if (g.groups.indexOf(grp) < 0) g.groups.push(grp);
      if (!byId["dir:" + grp]) {
        const hub = { id: "dir:" + grp, kind: "dir", label: grp, group: grp, chunks: 0,
                      deg: 0, x: 0, y: 0, z: 0, vx: 0, vy: 0, vz: 0 };
        g.nodes.push(hub); byId[hub.id] = hub;
        g.links.push({ s: "ws", t: hub.id, w: 1 });
        byId["ws"].deg++; hub.deg++;
      }
      const n = { id: "f:" + f.path, kind: "file", label: f.path, group: grp,
                  lang: String(f.lang || ""), chunks: Number(f.chunks || 0),
                  deg: 0, x: (Math.random() - 0.5) * 60, y: (Math.random() - 0.5) * 60,
                  z: (Math.random() - 0.5) * 60, vx: 0, vy: 0, vz: 0 };
      g.nodes.push(n); byId[n.id] = n;
      g.links.push({ s: "dir:" + grp, t: n.id, w: 1 });
      byId["dir:" + grp].deg++; n.deg++;
    }
    state.expanded += take.length;
    paintGroups(); paintStat(); wake(true);
  }

  async function load() {
    state.loading = true; paintStat();
    let payload;
    try { payload = await graph3dLoadGraph({ session: state.session }); }
    catch (e) { payload = { error: String(e && e.message ? e.message : e) }; }
    state.loading = false;
    if (payload && payload.error) { state.error = String(payload.error); paintStat(); return; }
    state.graph = graph3dBuildGraph(payload, G3D_INITIAL_CAP);
    state.error = state.graph.nodes.length <= 1 ? "no indexed files for this workspace" : "";
    paintGroups(); paintStat(); wake(true);
  }

  const onResize = () => resize();
  window.addEventListener("resize", onResize);
  resize();
  load();

  return {
    load: load,
    expand: expand,
    destroy: () => { window.removeEventListener("resize", onResize); if (raf) cancelAnimationFrame(raf); },
    state: state,
  };
}

/* --------------------------------------------------------------- mounting -- */

let _g3dOverlay = null;

/** Open the map as a full-viewport overlay inside the SPA. */
function graph3dOpen(opts) {
  if (_g3dOverlay) { _g3dOverlay.host.hidden = false; return _g3dOverlay; }
  const host = document.createElement("div");
  host.className = "g3d-overlay";
  host.setAttribute("role", "dialog");
  host.setAttribute("aria-label", "3D codebase map");
  document.body.appendChild(host);
  const close = () => { host.hidden = true; };
  const view = graph3dCreate(host, Object.assign({ onClose: close }, opts || {}));
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  _g3dOverlay = { host: host, view: view, destroy: () => { document.removeEventListener("keydown", onKey); view.destroy(); host.remove(); _g3dOverlay = null; } };
  return _g3dOverlay;
}

/** Mount the map into a host element (the standalone deck page). */
function graph3dMount(host, opts) {
  return graph3dCreate(host, opts || {});
}

/**
 * The codebase section's context menu gains a "3D map" entry.
 *
 * The menu builder (`_openCtx`) lives in the SPA's knowledge module, which the
 * standalone deck does not load — so it is imported LAZILY, and a deck (where the
 * section does not exist) simply never binds. No static import keeps this file
 * loadable on its own.
 */
async function graph3dBindCodebaseMenu() {
  const sec = document.querySelector('section[data-insp="codebase"]');
  if (!sec || sec.dataset.g3dCtx === "1") return;
  sec.dataset.g3dCtx = "1";
  let openCtx = null;
  try { openCtx = (await import("./19-knowledge-docs.js"))._openCtx; } catch (e) { openCtx = null; }
  sec.addEventListener("contextmenu", e => {
    e.preventDefault();
    const items = [
      { ic: "◈", label: "3D map", act: () => graph3dOpen() },
      { ic: "⧉", label: "Open the map in a new tab",
        act: () => window.open("/graph3d", "_blank", "noopener") },
    ];
    if (openCtx) openCtx(e.clientX, e.clientY, "codebase", items);
    else graph3dOpen();
  });
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { graph3dBindCodebaseMenu(); });
  } else {
    graph3dBindCodebaseMenu();
  }
}

// M3: module exports + globals for inline handlers
if (typeof window !== "undefined") {
  window.graph3dOpen = graph3dOpen;
  window.graph3dMount = graph3dMount;
  window.graph3dLoadGraph = graph3dLoadGraph;
}
export { graph3dOpen, graph3dMount, graph3dLoadGraph, graph3dBuildGraph,
         graph3dStep, graph3dSessionQS, G3D_ENDPOINT };
