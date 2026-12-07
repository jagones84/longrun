/* ------------------------------------------------------ Org chart -------- */

// M4: cross-module imports
import { $, esc } from './01-api.js';
import { closePopover, uiConfirm } from './02-popovers.js';
import { gatherMenu } from './05-constellation.js';

class OrgChartView {
  constructor(onPick, onGoTo, onPrompt, onSelect, onAgents, onOpen){ this.onPick = onPick; this.onGoTo = onGoTo;
    this.onPrompt = onPrompt; this.onSelect = onSelect; this.onAgents = onAgents;
    // 2026-11-29: single-click OPEN in the hosted ORG float panel (keeps the panel up).
    this.onOpen = onOpen; this.one = false;
    this.bySid = {};
    this.box = $("orgtree"); this.canvas = null; this.k = 1; this.tx = 0; this.ty = 0;
    this.teams = [];   // 64dc10710223: the live team list (each team carries its colour)
    this.selSid = null;   // JAG-2.9: the selected node SURVIVES the 5s re-render
    this.auto = true;   // true while in "fit" mode; a manual zoom/pan turns it off
    this._sig = null; this.drag = null; this._bindControls(); }
  /* JAG-2.9: select one node by session id and remember it, so a poll re-render
     repaints the same node as .sel instead of silently dropping the highlight.
     5bbfde468f54: NEVER scroll by default (a click in the AGENTS table must not move
     the organigram camera, and vice versa) — scroll=true is ONLY for explicit
     navigation (the Sessions rail "focus agent" menu). */
  selectNode(sid, scroll){
    this.selSid = sid || null;
    if (!this.box) return;
    let hit = null;
    this.box.querySelectorAll(".node").forEach(x => {
      const on = !!sid && x.dataset.sid === sid;
      x.classList.toggle("sel", on);
      if (on) hit = x;
    });
    // JAG-2.9: bring the node into view ONLY when the selection arrives as an
    // explicit "take me there" (scroll=true) — an off-screen highlight from a
    // mere cross-panel selection must not yank the camera.
    if (scroll === true && hit) { try { hit.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" }); }
               catch (_) { try { hit.scrollIntoView(); } catch (_) {} } }
    this._paintChain();
  }
  /* 2026-12-04 (operator: *"don't understand the hierarchy from graphics … who is the
     boss of marketing team?"*): the selected agent's REPORTING CHAIN lights up — its box
     and every manager above it — so "who is my boss" is readable without following thin
     connectors. It stops at the first manager the chart does not hold (a team scope cut)
     and is repainted after every 5s rebuild, like `.sel`. */
  _paintChain(){
    if (!this.box) return;
    const nodes = Array.prototype.slice.call(this.box.querySelectorAll(".node"));
    nodes.forEach(n => n.classList.remove("chain"));
    const sel = this.selSid ? this.bySid[this.selSid] : null;
    if (!sel) return;
    const seen = {};
    let a = sel;
    while (a && !seen[a.id]) {
      seen[a.id] = 1;
      const n = a.session && nodes.find(x => x.dataset.sid === a.session);
      if (n) n.classList.add("chain");
      a = (a.reports_to && this.byId && this.byId[a.reports_to]) || null;
    }
  }
  /* JAG-342-zoom: fit / zoom / pan on a transform-scaled inner canvas. */
  _bindControls(){
    const box = this.box;
    const zoomCenter = (f) => { const r = box.getBoundingClientRect(); this.zoomAt(r.width / 2, r.height / 2, f); };
    if ($("orgOut")) $("orgOut").onclick = () => zoomCenter(0.8);
    if ($("orgIn")) $("orgIn").onclick = () => zoomCenter(1.25);
    if ($("orgFit")) $("orgFit").onclick = () => this.fit();
    box.addEventListener("wheel", (ev) => { ev.preventDefault();
      const r = box.getBoundingClientRect();
      this.zoomAt(ev.clientX - r.left, ev.clientY - r.top, ev.deltaY < 0 ? 1.12 : 0.9); }, {passive: false});
    // JAG-431i: pan with the mouse OR a finger, and PINCH to zoom on touch.
    // Mouse = mousedown/move/up. Touch = touch events, because `ev.touches` is the
    // browser's AUTHORITATIVE live list — a hand-rolled pointer map can go stale (a
    // missed pointerup leaves a phantom second pointer, so a one-finger drag is
    // mis-read as a pinch and ZOOMS instead of panning). A press that starts on a
    // node still hits the node (tap = preview): both paths bail out on `.node`.
    let mDrag = null;
    box.addEventListener("mousedown", (ev) => { if (ev.button !== 0) return;
      if (ev.target.closest && ev.target.closest(".node")) return;
      mDrag = {x: ev.clientX, y: ev.clientY, tx: this.tx, ty: this.ty};
      box.style.cursor = "grabbing"; ev.preventDefault(); });
    window.addEventListener("mousemove", (ev) => { if (!mDrag) return;
      this.tx = mDrag.tx + (ev.clientX - mDrag.x); this.ty = mDrag.ty + (ev.clientY - mDrag.y);
      this.auto = false; this.apply(); });
    window.addEventListener("mouseup", () => { if (mDrag){ mDrag = null; box.style.cursor = "default"; } });
    let tG = null;   // touch gesture: {mode:"pan"|"pinch", …}
    const _td = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
    const _tm = (t) => { const r = box.getBoundingClientRect();
      return {x: (t[0].clientX + t[1].clientX) / 2 - r.left, y: (t[0].clientY + t[1].clientY) / 2 - r.top}; };
    box.addEventListener("touchstart", (ev) => {
      if (ev.target.closest && ev.target.closest(".node")) { tG = null; return; }
      const t = ev.touches;
      if (t.length >= 2) tG = {mode: "pinch", d: _td(t) || 1, k: this.k, m: _tm(t)};
      else tG = {mode: "pan", x: t[0].clientX, y: t[0].clientY, tx: this.tx, ty: this.ty};
      ev.preventDefault();
    }, {passive: false});
    box.addEventListener("touchmove", (ev) => {
      if (!tG) return;
      const t = ev.touches;
      if (tG.mode === "pinch" && t.length >= 2){
        const nk = Math.max(0.1, Math.min(3, tG.k * (_td(t) / tG.d)));
        const px = (tG.m.x - this.tx) / this.k, py = (tG.m.y - this.ty) / this.k;
        this.tx = tG.m.x - px * nk; this.ty = tG.m.y - py * nk; this.k = nk;
        this.auto = false; this.apply();
      } else if (tG.mode === "pan" && t.length === 1){
        this.tx = tG.tx + (t[0].clientX - tG.x); this.ty = tG.ty + (t[0].clientY - tG.y);
        this.auto = false; this.apply();
      }
      ev.preventDefault();
    }, {passive: false});
    const _tEnd = (ev) => { const t = ev.touches;
      if (!t.length) tG = null;
      else if (t.length === 1) tG = {mode: "pan", x: t[0].clientX, y: t[0].clientY, tx: this.tx, ty: this.ty}; };
    box.addEventListener("touchend", _tEnd);
    box.addEventListener("touchcancel", () => { tG = null; });
    window.addEventListener("resize", () => { if (this.auto) this.fit(); });
  }
  fit(){
    const box = this.box, cv = this.canvas;
    if (!box || !cv) return;
    const vw = box.clientWidth, vh = box.clientHeight;
    const cw = cv.scrollWidth, ch = cv.scrollHeight;
    if (!vw || !vh || !cw || !ch) return;
    // fit width AND height; allow UP-scaling so a small tree fills the panel.
    this.k = Math.max(0.1, Math.min(4, Math.min(vw / cw, vh / ch)));
    this.tx = (vw - cw * this.k) / 2;
    this.ty = (vh - ch * this.k) / 2;
    this.auto = true;
    this.apply();
  }
  zoomAt(mx, my, f){
    this.auto = false;
    const nk = Math.max(0.1, Math.min(3, this.k * f));
    if (Math.abs(nk - this.k) < 1e-4) return;
    const px = (mx - this.tx) / this.k, py = (my - this.ty) / this.k;
    this.tx = mx - px * nk; this.ty = my - py * nk; this.k = nk;
    this.apply();
  }
  apply(){ if (this.canvas) this.canvas.style.transform =
    "translate(" + this.tx + "px," + this.ty + "px) scale(" + this.k + ")"; }
  render(tree){
    const agents = (tree && tree.agents) || [];
    // 64dc10710223: the box tint is the agent's TEAM colour — the team's own property.
    const teamCol = {};
    (this.teams || []).forEach(t => { if (t && t.id && t.color) teamCol[t.id] = String(t.color); });
    const colorOf = a => { const ids = a.teams || [];
      for (let i = 0; i < ids.length; i++) if (teamCol[ids[i]]) return teamCol[ids[i]];
      return ""; };
    const box = this.box;
    this.bySid = {};
    this.byId = {};
    agents.forEach(a => { this.byId[a.id] = a; });   // a node's MANAGER, for the chain
    if (!agents.length){ this.canvas = null; box.innerHTML = '<div class="empty">no agents yet.</div>'; return; }
    const by = {};
    agents.forEach(a => { const p = a.reports_to || ""; (by[p] = by[p] || []).push(a); });
    // JAG-424d: JS layout — sibling rows WRAP at MAXROW, so a wide fan-out grows DOWN
    // instead of stretching the tree to thousands of px. Fixed node box (132×62).
    const NW = 132, NH = 62, GX = 16, GY = 30, PAD = 16;
    const GUT = 18, V2 = 16;   // trunk gutter (wrapped rows only) + parent→bus gap
    // The wrap width follows the panel: a wide deck keeps the tree FLAT (few rows),
    // a narrow one wraps sooner. A tree that fits one row is never touched.
    const boxW = (box && box.clientWidth) || 1200;
    const MAXROW = Math.round(Math.max(1000, Math.min(2100, boxW * 1.5)));
    const measure = (a, seen) => {
      if (seen[a.id]) return {w: NW, h: NH};
      seen[a.id] = 1;
      const kids = (by[a.id] || []).filter(k => !seen[k.id]).map(k => ({a: k, m: measure(k, seen)}));
      if (!kids.length) return {w: NW, h: NH};
      const rows = []; let cur = [], cw = 0;
      kids.forEach(k => { const add = (cur.length ? GX : 0) + k.m.w;
        if (cur.length && cw + add > MAXROW){ rows.push(cur); cur = []; cw = 0; }
        cur.push(k); cw += (cur.length > 1 ? GX : 0) + k.m.w; });
      if (cur.length) rows.push(cur);
      const rowsW = rows.map(r => r.reduce((s, k, i) => s + k.m.w + (i ? GX : 0), 0));
      const rowsH = rows.map(r => Math.max.apply(null, r.map(k => k.m.h)));
      // ONLY a wrapped (>1 row) subtree keeps the trunk gutter. A single row uses a
      // clean CENTRED elbow (stem → bus → drops), which is far less noisy.
      const wide = rows.length > 1;
      const w = Math.max(NW, Math.max.apply(null, rowsW)) + (wide ? GUT : 0);
      const h = NH + V2 + rowsH.reduce((s, x) => s + x, 0) + (rows.length - 1) * GY;
      return {w: w, h: h, rows: rows, rowsW: rowsW, rowsH: rowsH, wide: wide};
    };
    const pos = {}, edges = [];
    const place = (a, m, x, y) => {
      const top = y;
      this.bySid[a.session] = a;
      if (!m.rows){ pos[a.id] = {cx: x + NW / 2, top: top}; return; }   // leaf
      const areaX = x + (m.wide ? GUT : 0), areaW = m.w - (m.wide ? GUT : 0);
      const gap = Math.round(V2 / 2), childTop = top + NH + V2, busY = childTop - gap;
      // Lay the rows out first, then CENTRE THE PARENT over the midpoint of its
      // children's centres (not over the block width): with uneven subtrees the two
      // differ, and a stem that misses the bus centre is what made the chart look wrong.
      let ry = childTop;
      const rows = m.rows.map((row, ri) => {
        let rx = m.wide ? areaX : areaX + (areaW - m.rowsW[ri]) / 2;
        const cs = row.map(k => { const c = {k: k, x: rx, cx: rx + k.m.w / 2}; rx += k.m.w + GX; return c; });
        const info = {top: ry, busY: ry - gap, cs: cs};
        ry += m.rowsH[ri] + GY;
        return info;
      });
      rows.forEach(info => info.cs.forEach(c => place(c.k.a, c.k.m, c.x, info.top)));
      // Read back each child's TRUE centre (its own children may have pulled it off the
      // block centre); the bus, the drops and the parent must agree with that value.
      rows.forEach(info => info.cs.forEach(c => { c.cx = pos[c.k.a.id].cx; }));
      let left = Infinity, right = -Infinity;
      rows.forEach(info => info.cs.forEach(c => { if (c.cx < left) left = c.cx; if (c.cx > right) right = c.cx; }));
      const cx = (left + right) / 2;
      pos[a.id] = {cx: cx, top: top};
      if (!m.wide){                                  // one row → classic centred elbow
        if (right - left > 1){
          edges.push("M" + cx.toFixed(1) + " " + (top + NH) + " V" + busY.toFixed(1));
          edges.push("M" + left.toFixed(1) + " " + busY.toFixed(1) + " H" + right.toFixed(1));
          // 1ab4eabcda21 (operator: "there are org links not made"): the drop was SKIPPED for the
          // child sitting directly under its parent (same centre), so an odd fan-out drew
          // one node with no connector. Every child gets its drop now; where it overlaps
          // the parent's own stem the two segments simply coincide.
          rows[0].cs.forEach(c => {
            edges.push("M" + c.cx.toFixed(1) + " " + busY.toFixed(1) + " V" + childTop.toFixed(1)); });
        } else {
          edges.push("M" + cx.toFixed(1) + " " + (top + NH) + " V" + childTop.toFixed(1));
        }
        return;
      }
      // wrapped: rows are LEFT-aligned and hang off ONE short trunk in the gutter, so
      // a lone child is never centred under the parent (that reads as a fake chain)
      // and no connector ever crosses — or passes through — a node.
      const trunkX = x + GUT / 2;
      rows.forEach(info => {
        const r = Math.max.apply(null, info.cs.map(c => c.cx));
        edges.push("M" + trunkX.toFixed(1) + " " + info.busY.toFixed(1) + " H" + r.toFixed(1));
        info.cs.forEach(c => edges.push("M" + c.cx.toFixed(1) + " " + info.busY.toFixed(1) + " V" + info.top.toFixed(1)));
      });
      edges.push("M" + cx.toFixed(1) + " " + (top + NH) + " V" + busY.toFixed(1));
      edges.push("M" + trunkX.toFixed(1) + " " + busY.toFixed(1) + " V" + rows[rows.length - 1].busY.toFixed(1));
    };
    // a36188345680 (operator: "blocchi disconnessi in org chart"): with a TEAM scope every
    // agent whose manager sits in ANOTHER team had no manager left in the chart, so
    // it silently became a root — a block floating on its own. The cut is REAL, so
    // it is stated: the node keeps a dashed stub upward and names the manager it
    // reports to, instead of pretending the chain starts there.
    const cutOf = {};
    agents.forEach(a => { if (a.reports_to && !agents.some(x => x.id === a.reports_to)) cutOf[a.id] = a.reports_to; });
    const RTOP = Object.keys(cutOf).length ? PAD + 22 : PAD;
    const roots = (by[""] || []).slice();
    agents.forEach(a => { if (cutOf[a.id]) roots.push(a); });
    let bx = 0, byy = 0, rowH = 0, maxW = 0;
    roots.map(r => ({a: r, m: measure(r, {})})).forEach(r => {
      if (bx && bx + r.m.w > MAXROW){ byy += rowH + GY; bx = 0; rowH = 0; }
      place(r.a, r.m, PAD + bx, RTOP + byy);
      bx += r.m.w + GX; rowH = Math.max(rowH, r.m.h); maxW = Math.max(maxW, bx);
    });
    const cw = Math.max(1, maxW + PAD), ch = Math.max(1, byy + rowH + PAD);
    let nodes = "", links = "";
    agents.forEach(a => { const p = pos[a.id]; if (!p) return;
      const cut = cutOf[a.id];
      // 2026-11-28 (operator): a single click only SELECTS — it never opens a panel.
      // Opening is an explicit action: double-click the agent's sheet, or right-click
      // for the actions menu (sheet / AGENTS row / constellation / prompt / reset).
      // 2026-11-29 (operator): EXCEPT in the hosted ORG float panel, where a single click
      // OPENS the agent's session in the main LH rail/chat and KEEPS that panel on screen.
      const _one = document.documentElement.classList.contains("embed-panel");
      this.one = _one;
      // 2026-12-04: every box NAMES its manager (or says it has none) — the question
      // "who is the boss of this team?" is answered on hover without a second panel.
      const mgr = (a.reports_to && !cut) ? (this.byId[a.reports_to] || null) : null;
      const tip = (_one
          ? "click = open this agent's session in the LH rail (panel stays) \u00b7 right-click = actions"
          : "click = select this agent \u00b7 double-click = open its sheet in the Sessions tab \u00b7 right-click = more actions") +
        (cut ? "\nreports to " + cut + " — outside this scope, so the chain is cut here"
             : (a.reports_to
                 ? "\nreports to " + a.reports_to + (mgr && mgr.name ? " " + mgr.name : "")
                 : "\nno manager — top of its reporting tree"));
      const tc = colorOf(a);
      nodes += '<div class="node' + (cut ? " cut" : "") + '" data-sid="' + esc(a.session) + '"' +
        (tc ? ' data-team="1"' : '') +
        ' style="left:' + p.cx.toFixed(1) + 'px;top:' + p.top.toFixed(1) + 'px' +
        (tc ? ';--tc:' + esc(tc) : '') + '" title="' + esc(tip) + '"><span class="nid">' + esc(a.id) + '</span>' +
        '<span class="nnm">' + esc(a.name||"") + '</span>' + (a.role ? '<span class="nrl">' + esc(a.role) + '</span>' : '') +
        (cut ? '<span class="ncut">\u21e1' + esc(cut) + '</span>' : '') + '</div>'; });
    edges.forEach(d => { links += '<path class="oedge" d="' + d + '"/>'; });
    box.innerHTML = '<div class="orgcanvas" style="width:' + cw + 'px;height:' + ch + 'px">' +
      '<svg class="orgsvg" width="' + cw + '" height="' + ch + '">' + links + '</svg>' + nodes + '</div>';
    this.canvas = box.firstElementChild;
    // JAG-2.9: repaint the remembered selection after every rebuild (5s poll).
    if (this.selSid) box.querySelectorAll(".node").forEach(x =>
      x.classList.toggle("sel", x.dataset.sid === this.selSid));
    this._paintChain();   // 2026-12-04: the manager chain survives the rebuild too
    box.querySelectorAll(".node").forEach(n => { n.onclick = () => {
      this.selectNode(n.dataset.sid);
      // 2026-11-28 (operator): a single click SELECTS only — it no longer opens or
      // re-focuses the constellation view. Opening a surface is explicit (double-click
      // or the right-click menu), so a select can never yank the operator elsewhere.
      if (this.onSelect) this.onSelect(this.bySid[n.dataset.sid]);
      // 2026-11-29 (operator): in the hosted ORG float panel the single click ALSO opens
      // the agent's session in the main LH rail/chat, and the panel is KEPT on screen —
      // the SAME open procedure as "View agent sheet" (onGoTo), with keepPanel=true.
      if (this.one && this.onOpen) this.onOpen(this.bySid[n.dataset.sid]);
    };
    // Elsewhere (Control tab / standalone) double-click keeps opening the sheet; in the
    // float panel the single click already did it, so a double-click adds nothing.
    n.ondblclick = () => { if (!this.one && this.onGoTo) this.onGoTo(this.bySid[n.dataset.sid]); };
    // JAG-403f: right-click = quick actions. All of them reuse EXISTING stores
    // and endpoints (no third synced data entry is created).
    n.oncontextmenu = (ev) => { ev.preventDefault();
      this.selectNode(n.dataset.sid);
      this.menu(ev, this.bySid[n.dataset.sid]); };
    });
    // JAG-342-zoom: re-fit only when the tree shape (or its wrap width) changed; a 5s
    // poll re-render must NOT reset an in-progress zoom/pan (the canvas element is
    // recreated, so the stored transform is re-applied instead).
    const sig = agents.map(a => a.id + ":" + (a.reports_to || "")).join("|") + "@" + MAXROW;
    if (sig !== this._sig){ this._sig = sig; this.fit(); }
    else this.apply();
  }
  menu(ev, a){ if (!a) return;
    // 2026-12-02: the ONE gather vocabulary on the org node too (Open in Sessions /
    // Show in … / Select & centre / Copy id); the org's own actions ride after a
    // separator. This replaces the bespoke menu so every object reads the same.
    gatherMenu(ev, window.__orbitApp, { agent: a, id: a.id, extra: [
      ["\u270E Edit prompt (ROLE.md)", () => { if (this.onPrompt) this.onPrompt(a); }],
      ["\u21BA Reset session\u2026", async () => {
        if (await uiConfirm("Reset " + a.id + " " + (a.name || "") + "?",
          "Wipe its chat and task list (the agent stays).", {okLabel: "reset"}))
          clearOrbitSession(a.session); }]
    ]});
  }
  /* The menu itself is the deck's shared .ctxmenu popover (see openPopover). */
  closeMenu(){ closePopover(); }
}

// M4: module exports
export { OrgChartView };
