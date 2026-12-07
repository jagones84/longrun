/* ----------------------------------------------- Constellation (JAG-296) --- */

// M4: cross-module imports
import { $, esc, short } from './01-api.js';
import { closePopover, openPopover, toast } from './02-popovers.js';

/* ONE floating, NON-modal window. AGENT mode: the focused agent's task
   constellation. ALL mode: one cluster PER AGENT (each agent shown once) with the
   JOB pills above linked by blocked_by. A task: click = SELECT the agent (silently —
   it syncs the Agents row, the org node and this cluster), double-click = open that
   exact task in the Sessions view, right-click = the ONE gather menu. */
const STC = {done:"#3ff0a6", doing:"#4fd6ff", blocked:"#ff5d6c", todo:"#7f9ac0",
             cancelled:"#46597a", superseded:"#46597a"};
class Constellation {
  constructor(api){ this.api = api; this.data = null; this.mode = "agent"; this.focus = null;
    this.hist = {}; this._t = null; }
  static plain(v){ if (v === null || v === undefined) return "";
    if (typeof v === "string") return v;
    if (Array.isArray(v)) return v.map(x => (x && typeof x === "object" && "text" in x) ? x.text
      : (typeof x === "string" ? x : Constellation.plain(x))).join(" · ");
    if (typeof v === "object" && "text" in v) return String(v.text);
    try { return JSON.stringify(v); } catch (e) { return String(v); } }
  mount(){
    // 2026-11-09: ONE scope menu (was the AGENT/ALL button pair) — the select owns
    // the mode, setMode keeps the select in sync when code switches it.
    $("constMode").onchange = (e) => this.setMode(e.target.value);
    $("constBody").addEventListener("click", () => this._pop());
  }
  async load(force, team){ if (team !== undefined) this._team = team;
    if (this.data && !force) { if (this._pinnedSid) await this._pinGraph(this._pinnedSid);
      return this.data; }
    const q = (this._team && this._team !== "ALL") ? ("?team=" + encodeURIComponent(this._team)) : "";
    try { this.data = await this.api.get("/api/orbit/constellation" + q); }
    catch (e) { this.data = this.data || {agents:[], jobs:[], graphs:{}}; }
    // 9022704efa18: the RH panel asked for a CHAT session's constellation; the registry is
    // the only source of agents/graphs, so keep that session pinned across the 5 s
    // refresh instead of letting the panel fall back to agents[0].
    if (this._pinnedSid) await this._pinGraph(this._pinnedSid);
    return this.data; }
  /* 9022704efa18: a plain chat session is not a designated org agent, so it has no entry in
     the registry payload. Fetch ITS graph (same store, existing route) and add a
     synthetic agent row so AGENT mode can focus it. */
  async _pinGraph(sid){
    sid = String(sid || ""); if (!sid) return null;
    if (!this.data) this.data = {agents:[], jobs:[], graphs:{}};
    if (!this.data.graphs) this.data.graphs = {};
    if (!this.data.agents) this.data.agents = [];
    if (!this.data.graphs[sid]) {
      try {
        const g = await this.api.get("/api/sessions/" + encodeURIComponent(sid) + "/graph");
        this.data.graphs[sid] = {nodes: (g && g.nodes) || [], title: (g && g.goal) || ""};
      } catch (e) { this.data.graphs[sid] = {nodes: []}; }
    }
    let a = this.agentBySid(sid);
    if (!a) {
      a = {id: "S." + sid.slice(0, 6), session: sid, adhoc: true,
           name: this.data.graphs[sid].title || "active session"};
      this.data.agents = [a].concat(this.data.agents);
    }
    return a;
  }
  async ensureSession(sid){
    this._pinnedSid = String(sid || "");
    if (!this._pinnedSid) return null;
    await this.load(true);
    return this.agentBySid(this._pinnedSid);
  }
  async open(agent, mode){
    // JAG-513: picking a DIFFERENT agent must only SELECT it — the camera (the
    // zoom/pan viewBox) must not jump to a new fit. A mode switch (agent ⇄ all) is
    // different content, so that one re-fits as before.
    const sameMode = (mode === undefined) || (mode === this.mode);
    if (agent && (!this.focus || this.focus.session !== agent.session) && sameMode) {
      this._keepCam = true;
    }
    if (agent) this.focus = agent; if (mode) this.mode = mode;
    await this.load(); this.setMode(this.mode); }
  /* 2026-11-01: the selection shared by Agents / Org / this diagram. A designated
     agent is already in the registry payload; a plain chat session is pinned through
     the same path the Sessions panel uses (9022704efa18), so a row that is not an org agent
     still focuses instead of silently keeping the previous one. */
  selectSession(sid){
    sid = String(sid || ""); if (!sid) return;
    const a = this.agentBySid(sid);
    if (a) { this.open(a, "agent"); return; }
    this.ensureSession(sid).then(() => {
      const b = this.agentBySid(sid);
      if (b) this.open(b, "agent");
    }).catch(() => {});
  }
  setMode(m){ this.mode = m; const s = $("constMode"); if (s && s.value !== m) s.value = m;
    this.draw(); }
  agentBySid(sid){ return ((this.data && this.data.agents) || []).find(a => a.session === sid) || null; }
  nodesOf(sid){ return (((this.data || {}).graphs || {})[sid] || {}).nodes || []; }
  byAgent(){ const out = {};
    ((this.data && this.data.agents) || []).filter(a => a.session).forEach(a => { out[a.session] = this.nodesOf(a.session); });
    return out; }
  nodeOf(sid, nid){ return this.nodesOf(sid).find(n => n.id === nid) || {id: nid}; }
  jobOf(jid){ return (((this.data || {}).jobs) || []).find(j => j.id === jid) || {id: jid}; }
  subOf(sid){ return (((this.data || {}).subjobs) || []).find(s => s.id === sid) || {id: sid}; }
  agentById(id){ return (((this.data || {}).agents) || []).find(a => a.id === id) || null; }
  label(agent, node){ return (agent ? agent.id : "A?") + ".n" + String(node.id).replace(/\D+/g, ""); }
  /* depth columns + the longest column: drives a cluster box that FITS its nodes. */
  _shape(nodes){
    const byId = {}; nodes.forEach(n => byId[n.id] = n); const depth = {};
    const d = (id, seen) => { if (depth[id] != null) return depth[id]; seen = seen || {};
      if (seen[id]) return 0; seen[id] = 1; const n = byId[id]; if (!n) return 0; let b = 0;
      (n.deps || []).forEach(p => { if (byId[p]) b = Math.max(b, d(p, seen) + 1); }); depth[id] = b; return b; };
    nodes.forEach(n => d(n.id));
    const cols = {}; nodes.forEach(n => { const c = depth[n.id] || 0; (cols[c] = cols[c] || []).push(n); });
    const keys = Object.keys(cols).map(Number).sort((a, b) => a - b);
    let maxRows = 1; keys.forEach(k => { maxRows = Math.max(maxRows, cols[k].length); });
    return {keys: keys, cols: cols, maxRows: maxRows};
  }
  /* shorten a segment so the arrowhead lands on the node edge, not its centre. */
  _seg(p, q, rp, rq){ const dx = q.x - p.x, dy = q.y - p.y, L = Math.hypot(dx, dy) || 1;
    const ux = dx / L, uy = dy / L;
    return {x1: p.x + ux * (rp || 0), y1: p.y + uy * (rp || 0),
            x2: q.x - ux * (rq || 0), y2: q.y - uy * (rq || 0)}; }
  /* JAG-424d: a gentle arc between two anchor boxes — used for the long cross-board
     edges so they curve around the clusters instead of slicing through them. */
  _curve(p, q, rp, rq){ const g = this._seg(p, q, rp, rq);
    const dx = g.x2 - g.x1, dy = g.y2 - g.y1, L = Math.hypot(dx, dy) || 1;
    const nx = -dy / L, ny = dx / L, k = Math.min(54, L * 0.16);
    const cx = (g.x1 + g.x2) / 2 + nx * k, cy = (g.y1 + g.y2) / 2 + ny * k;
    return "M" + g.x1.toFixed(1) + " " + g.y1.toFixed(1) +
      " Q" + cx.toFixed(1) + " " + cy.toFixed(1) + " " + g.x2.toFixed(1) + " " + g.y2.toFixed(1); }
  _defs(){ return '<defs>' +
    '<marker id="mDep" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="rgba(150,180,235,.85)"/></marker>' +
    '<marker id="mJob" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="var(--acc)"/></marker>' +
    '<marker id="mAsg" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="rgba(108,140,255,.8)"/></marker>' +
    '</defs>'; }
  _nodesSvg(a, nodes, pos, small, cold){
    const r0 = small ? 7 : 9;
    return nodes.map(n => { const p = pos[n.id]; if (!p) return "";
      const c = STC[n.status] || "#7f9ac0"; const y = String(n.id).replace(/\D+/g, "");
      const r = n.status === "doing" ? r0 + 2 : r0;
      const stroke = n.status === "doing" ? ' stroke="#bfe3ff" stroke-width="1.6"' : "";
      // 2026-11-08: a step of an OLDER plan kept only because the current plan depends on it
      const dim = (cold && cold.has(n.id)) ? " cold" : "";
      return '<g class="cnode' + dim + '" data-sid="' + esc(a.session) + '" data-id="' + esc(n.id) + '">' +
        '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + r + '" fill="' + c + '" fill-opacity=".92"' + stroke + '/>' +
        '<text x="' + p.x + '" y="' + (p.y + r + 11) + '" text-anchor="middle">' + esc(a.id) + '.n' + esc(y) + '</text></g>';
    }).join("");
  }
  _edges(nodes, pos){ let s = "";
    nodes.forEach(n => (n.deps || []).forEach(p => { if (pos[p] && pos[n.id]) { const g = this._seg(pos[p], pos[n.id], 12, 13);
      s += '<circle class="cdot" cx="' + g.x1.toFixed(1) + '" cy="' + g.y1.toFixed(1) + '" r="2.1"/>' +
        '<line class="clink dep" marker-end="url(#mDep)" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>'; } }));
    nodes.forEach(n => { if (n.parent && pos[n.parent]) { const g = this._seg(pos[n.parent], pos[n.id], 12, 12);
      s += '<line class="clink" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>'; } });
    return s; }
  draw(){
    const svg = $("constSvg"); if (!svg) return;
    this._pop();
    if (!this.data){ svg.innerHTML = ""; $("constDetail").textContent = "no data yet"; return; }
    const vb = (this.mode === "all") ? this._drawAll() : this._drawAgent();
    if (!vb){ svg.innerHTML = ""; return; }
    // 2026-11-09: a tall board fitted HEIGHT-first became a microscopic strip (95 agents
    // -> a 1040x~8000 viewBox in a wide panel renders ~100px wide). When the board is
    // far taller than wide (1.6x), fit the WIDTH instead: the visible window is the top
    // slice at full scale and wheel/drag (JAG-424f) reveals the rest. A compact graph —
    // e.g. one agent's tasks under its pills — fits WHOLE: the clamp only ever shrinks
    // the window of an extreme board, never hides a small one's content.
    let visH = vb.h;
    const bodyEl = $("constBody");
    if (vb.h > vb.w * 1.6 && bodyEl){ const r = bodyEl.getBoundingClientRect();
      if (r.width > 4 && r.height > 4) visH = Math.min(visH, vb.w * r.height / r.width); }
    const base = "0 0 " + vb.w + " " + visH;
    // JAG-424f: keep the user's zoom/pan across a plain redraw (the 5s poll) — re-fit ONLY
    // when the CONTENT box really changed (mode switch, or a different graph size).
    const prevBase = svg.__baseVB;
    const prevVB = svg.getAttribute("viewBox");
    const keep = (prevBase === base) ? prevVB : null;
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.innerHTML = vb.body;
    if (keep) {
      svg.setAttribute("viewBox", keep);
    } else if (this._keepCam && prevBase && prevVB) {
      // JAG-513: a different agent's graph has its own size, but selecting it must
      // not move the camera. Carry the SAME relative viewport over: scale the old
      // viewBox by the ratio between the two content boxes.
      const ob = prevBase.split(/\s+/).map(Number), ov = prevVB.split(/\s+/).map(Number);
      if (ob[2] > 0 && ob[3] > 0 && ov[2] > 0 && ov[3] > 0) {
        const sx = vb.w / ob[2], sy = vb.h / ob[3];
        svg.setAttribute("viewBox", (ov[0] * sx) + " " + (ov[1] * sy) + " " +
          (ov[2] * sx) + " " + (ov[3] * sy));
      } else {
        svg.setAttribute("viewBox", base);
      }
    } else {
      svg.setAttribute("viewBox", base);
    }
    this._keepCam = false;
    svg.__baseVB = base;
    this._wire(svg);
    this._zoomPan(svg);
  }
  _zoomPan(svg){
    // wheel = zoom around the cursor, drag = pan. Base viewBox is the fitted one.
    if (!svg.__baseVB) svg.__baseVB = svg.getAttribute("viewBox");
    if (svg.__zp) return;
    svg.__zp = true;
    const apply = (vb) => svg.setAttribute("viewBox", vb.x + " " + vb.y + " " + vb.w + " " + vb.h);
    const parse = () => { const v = (svg.getAttribute("viewBox") || svg.__baseVB || "0 0 1000 600").split(/\s+/).map(Number); return {x: v[0], y: v[1], w: v[2], h: v[3]}; };
    svg.addEventListener("wheel", ev => { ev.preventDefault(); const c = parse();
      const r = svg.getBoundingClientRect(); const mx = (ev.clientX - r.left) / r.width, my = (ev.clientY - r.top) / r.height;
      const f = ev.deltaY < 0 ? 0.88 : 1.14; const nw = c.w * f, nh = c.h * f;
      apply({x: c.x + (c.w - nw) * mx, y: c.y + (c.h - nh) * my, w: nw, h: nh}); }, {passive: false});
    // JAG-431i: pan/zoom by mouse OR finger. Wheel zooms (desktop); two fingers pinch.
    // Touch uses touch events (`ev.touches` is the authoritative live list — a stale
    // pointer map mis-reads a one-finger drag as a pinch). A tap that starts on a
    // clickable group (node/job/subjob) is left alone so its click still fires.
    let drag = null;
    svg.addEventListener("mousedown", ev => { if (ev.button !== 0) return; drag = {x: ev.clientX, y: ev.clientY, vb: parse()}; svg.style.cursor = "grabbing"; });
    window.addEventListener("mousemove", ev => { if (!drag) return; const r = svg.getBoundingClientRect();
      const dx = (ev.clientX - drag.x) * drag.vb.w / r.width, dy = (ev.clientY - drag.y) * drag.vb.h / r.height;
      apply({x: drag.vb.x - dx, y: drag.vb.y - dy, w: drag.vb.w, h: drag.vb.h}); });
    window.addEventListener("mouseup", () => { if (drag){ drag = null; svg.style.cursor = "grab"; } });
    let tG = null;
    const _td = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY) || 1;
    const _tm = (t) => { const r = svg.getBoundingClientRect();
      return {x: (t[0].clientX + t[1].clientX) / 2 - r.left, y: (t[0].clientY + t[1].clientY) / 2 - r.top}; };
    svg.addEventListener("touchstart", ev => {
      if (ev.target.closest && ev.target.closest(".cnode,.cjobg,.csubg")) { tG = null; return; }
      const t = ev.touches;
      if (t.length >= 2) tG = {mode: "pinch", d: _td(t), vb: parse(), m: _tm(t)};
      else tG = {mode: "pan", x: t[0].clientX, y: t[0].clientY, vb: parse()};
      ev.preventDefault();
    }, {passive: false});
    svg.addEventListener("touchmove", ev => {
      if (!tG) return;
      const t = ev.touches, r = svg.getBoundingClientRect();
      if (tG.mode === "pinch" && t.length >= 2){
        const f = tG.d / _td(t);   // fingers apart -> zoom in
        const nw = tG.vb.w * f, nh = tG.vb.h * f;
        const mx = tG.m.x / r.width, my = tG.m.y / r.height;
        apply({x: tG.vb.x + (tG.vb.w - nw) * mx, y: tG.vb.y + (tG.vb.h - nh) * my, w: nw, h: nh});
      } else if (tG.mode === "pan" && t.length === 1){
        const dx = (t[0].clientX - tG.x) * tG.vb.w / r.width, dy = (t[0].clientY - tG.y) * tG.vb.h / r.height;
        apply({x: tG.vb.x - dx, y: tG.vb.y - dy, w: tG.vb.w, h: tG.vb.h});
      }
      ev.preventDefault();
    }, {passive: false});
    const _tEnd = ev => { const t = ev.touches;
      if (!t.length) tG = null;
      else if (t.length === 1) tG = {mode: "pan", x: t[0].clientX, y: t[0].clientY, vb: parse()}; };
    svg.addEventListener("touchend", _tEnd);
    svg.addEventListener("touchcancel", () => { tG = null; });
    svg.style.cursor = "grab";
  }
  /* 2026-11-08: a PLAN is the unit of work — a job opens a FRESH plan per agent
     (`_scope_graph`), so a session graph holds the CURRENT plan plus the older ones
     as history. Drawing them as one plan (A179's n1..n3 of a previous chat turn next
     to the job's n4..n8) read as work that never happened that way.

     But the older steps are not decoration: measured on A179, the job's n5/n6/n7
     DEPEND on n1/n2/n3 (the previous turn's steps). So the diagram draws the CURRENT
     plan PLUS the older steps it depends on, faded — the prerequisite chain is a real
     relation and dropping it would silently delete three arrows. Older steps that are
     NOT prerequisites are left out and counted in the footer. */
  _planOf(sid){
    const g = (((this.data || {}).graphs) || {})[sid] || {};
    const all = g.nodes || [];
    if (!all.length) return {nodes: [], cur: null, older: 0, prereq: 0, cold: new Set()};
    // The graph's `plan` can be AHEAD of its nodes (a fresh plan opened by a turn
    // that wrote no step yet — measured on A84: plan 4, newest steps in plan 3).
    // Showing nothing there would claim the agent has no work; the honest unit is
    // the newest plan that HAS steps.
    const plans = all.map(n => (n.plan == null ? 1 : n.plan));
    const newest = Math.max.apply(null, plans);
    const cur = (g.plan != null && plans.indexOf(g.plan) >= 0) ? g.plan : newest;
    const byId = new Map(all.map(n => [n.id, n]));
    const isCur = n => (n.plan == null ? 1 : n.plan) === cur;
    const keep = new Set(all.filter(isCur).map(n => n.id));
    const frontier = [...keep];
    while (frontier.length){
      const n = byId.get(frontier.pop()); if (!n) continue;
      (n.deps || []).forEach(d => {
        if (byId.has(d) && !keep.has(d)) { keep.add(d); frontier.push(d); }
      });
    }
    const nodes = all.filter(n => keep.has(n.id));
    const cold = new Set(nodes.filter(n => !isCur(n)).map(n => n.id));
    return {nodes: nodes, cur: cur, older: all.length - nodes.length,
            prereq: cold.size, cold: cold};
  }
  _drawAgent(){
    const a = this.focus || (this.data.agents || [])[0];
    if (!a){ $("constWho").textContent = "—"; $("constDetail").textContent = "no agents yet"; return null; }
    this.focus = a;
    const plan = this._planOf(a.session); const nodes = plan.nodes.slice(0, 60);
    // 6a27e04fbc69 (operator: "non vedo in constellation i jobs, solo i tasks"): ONE agent
    // focused used to drop the whole JOB -> SUBJOB level, although the legend under
    // the diagram promised it. The payload always carried it — only ALL mode drew
    // it. The lanes below are the SAME object model as ALL mode: amber = job,
    // blue = subjob.
    const normJ = x => "J" + String(x || "").replace(/^J/i, "");
    const subs = (((this.data || {}).subjobs) || []).filter(s => s.agent === a.id);
    const jids = new Set(subs.map(s => s.parent)
      .concat(nodes.map(n => (n.jid ? normJ(n.jid) : ""))).filter(Boolean));
    const jobs = (((this.data || {}).jobs) || []).filter(j => jids.has(j.id));
    $("constWho").textContent = a.id + (a.name ? (" " + a.name) : "") + " · " + nodes.length + " task(s)"
      + (jobs.length ? (" · " + jobs.length + " job" + (jobs.length > 1 ? "s" : "")) : "")
      + (subs.length ? (" · " + subs.length + " subjob" + (subs.length > 1 ? "s" : "")) : "");
    if (!nodes.length && !subs.length){
      $("constDetail").textContent = "no task list yet for " + a.id; return null; }
    const sh = this._shape(nodes), PAD = 46, CW = 100, RH = 56;
    // 2026-11-09 (operator: "ndovevi farlo per una sola scheda — deve essere una regola
    // generale"): this view computed its OWN pill positions (evenly spread jobs,
    // subjobs ±86px) — the SAME overlap the ALL board had. The lanes are ONE shared
    // layout now (_pillLanes); the canvas widens to fit four job slots so a multi-job
    // agent's pills wrap into rows instead of piling up.
    const w = Math.max(PAD * 2 + Math.max(1, sh.keys.length) * CW, 480);
    const lanes = this._pillLanes(jobs, subs, {w: w, owner: a.id, counts: true});
    const h = lanes.top + sh.maxRows * RH + 16;
    const pos = {}; sh.keys.forEach((k, i) => { sh.cols[k].forEach((n, j) => {
      pos[n.id] = {x: PAD + (i + 0.5) * CW, y: lanes.top + (j + 0.5) * RH}; }); });
    const jpos = lanes.jpos, spos = lanes.spos;
    let body = this._defs();
    // JOB contains its SUBJOBS (one solid edge each) — the job->coordinator link and
    // the subjob->agent link are carried by the labels (`·coord`, `J30.1→A179`),
    // because in this view the agent IS the frame: a third arrow would say nothing.
    subs.forEach(s => { const p = spos[s.id], q = jpos[s.parent]; if (!p || !q) return;
      body += '<line class="clink job" x1="' + q.x + '" y1="' + (q.y + 15) + '" x2="' + p.x + '" y2="' + (p.y - 12) + '"/>'; });
    // SUBJOB deps / nesting, when this agent holds more than one.
    subs.forEach(s => (s.deps || []).forEach(d => { if (!spos[d] || !spos[s.id]) return;
      const g = this._seg(spos[d], spos[s.id], 52, 52);
      body += '<line class="clink dep" marker-end="url(#mDep)" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>'; }));
    // SUBJOB -> its tasks is a CONTAINMENT (N tasks), carried ONCE by the count in the
    // pill; N crossing arrows said the same thing and buried the dependency chain.
    body += this._edges(nodes, pos) + this._nodesSvg(a, nodes, pos, false, plan.cold);
    body += this._pills(jobs, subs, jpos, spos, {owner: a.id, counts: true});
    $("constDetail").textContent = nodes.length + " step(s)"
      + (plan.cur == null ? "" : " of plan " + plan.cur)
      + (plan.prereq ? " (+" + plan.prereq + " faded prerequisite(s) from an older plan)" : "")
      + " · ids are " + a.id + ".nY"
      + (jobs.length ? " · amber = JOB (·coord = this agent owns it) · blue = SUBJOB, ·N = the tasks it holds" : "")
      + " · dashed = dependency"
      + (plan.older ? " · " + plan.older + " older step(s) not drawn" : "");
    return {w: w, h: Math.max(h, lanes.top + 40), body: body};
  }
  /* 2026-11-09 (operator: "ndovevi farlo per una sola scheda costellation — doveva
     essere una regola generale"): ONE pill-lane layout for BOTH modes — the band rule
     lives HERE, not in a view. Pills are MEASURED, never overlapped: each job owns a
     ZONE as wide as its widest pill (the job label or any of its subjob labels — a
     fixed 104px slot collided with the real 144px pills measured on the live board).
     Zones wrap into rows; the job sits on top of its zone; its subjobs stack UNDER
     that zone row (shallowest first, a nested one at least one lane below its parent's
     depth — 1ff7d486083f), and the NEXT zone row starts below the tallest stack — rows can
     never run into each other. Subjobs whose parent job is out of scope get wrapped
     rows of their own below. Returns {jpos, spos, top}: `top` is the first y BELOW
     the whole band, so any caller places its content there. opts.w = the wrap width;
     opts.owner/opts.counts = the SAME label options _pills draws with, so the
     measurement matches what is rendered. */
  _pillLanes(jobs, subs, opts){
    opts = opts || {};
    const W = opts.w || 1000, PAD = 20, GAP = 10, LANE = 30;
    const jobW = j => Math.max(96, this._jobLbl(j, opts).length * 7 + 18);
    const subW = s => Math.max(80, this._subLbl(s, opts).length * 6.6 + 16);
    const jpos = {}, spos = {};
    const inJobs = new Set(jobs.map(j => j.id));
    const orphans = subs.filter(s => !inJobs.has(String(s.parent)));
    const zones = jobs.map(j => { const list = subs.filter(s => String(s.parent) === j.id);
      let zw = jobW(j); list.forEach(s => { zw = Math.max(zw, subW(s)); });
      return { j: j, subs: list, w: zw + GAP }; });
    // pass 1 — wrap the zones into rows
    const rows = []; let cur = null;
    zones.forEach(z => {
      if (!cur || cur.x + z.w > W - PAD){ cur = { x: PAD, zones: [] }; rows.push(cur); }
      z.x = cur.x; cur.x += z.w; cur.zones.push(z);
    });
    // pass 2 — place; a zone row is as tall as its tallest subjob stack
    let bandBottom = 0;
    rows.forEach((rw, k) => {
      const jobY = (k === 0) ? 30 : bandBottom + 33;
      let maxRows = 0;
      rw.zones.forEach(z => {
        const cx = z.x + z.w / 2;
        jpos[z.j.id] = {x: cx, y: jobY};
        let r = 0;
        z.subs.slice().sort((a, b) => (Number(a.depth) || 0) - (Number(b.depth) || 0)).forEach(s => {
          const dep = Math.max(0, Number(s.depth) || 0);
          const rr = Math.max(r, dep);
          spos[s.id] = {x: cx, y: jobY + 42 + rr * LANE};
          r = rr + 1;
        });
        maxRows = Math.max(maxRows, r);
      });
      bandBottom = Math.max(jobY + 15, maxRows ? (jobY + 42 + (maxRows - 1) * LANE + 12) : 0);
    });
    // subjobs whose parent job is out of scope: wrapped rows of their own below
    if (orphans.length){
      const oTop = bandBottom + 24; let ox = PAD, orow = 0;
      orphans.forEach(s => { const ow = subW(s) + GAP;
        if (ox + ow > W - PAD && ox > PAD){ ox = PAD; orow++; }
        spos[s.id] = {x: ox + ow / 2 - GAP / 2, y: oTop + orow * LANE + 12};
        ox += ow; });
      bandBottom = oTop + orow * LANE + 24;
    }
    const top = (jobs.length || subs.length) ? (bandBottom + 24) : 20;
    return {jpos: jpos, spos: spos, top: top};
  }
  /* the pill LABEL builders — ONE truth for the text and for the width the lanes
     measure against (2026-11-09). */
  _jobLbl(j, opts){ opts = opts || {};
    return j.id + (opts.owner && j.coordinator === opts.owner ? " \u00b7coord" : ""); }
  _subLbl(s, opts){ opts = opts || {}; const n = (s.todos || []).length;
    return s.id + "\u2192" + s.agent + (opts.counts && n ? " \u00b7" + n : ""); }
  /* 6a27e04fbc69: the PILLS of the job/subjob level — ONE drawing for both modes (an amber
     job, a blue subjob). Positions are the SHARED `_pillLanes` layout (2026-11-09);
     only the edges stay per-mode. `opts.owner` marks the job this agent coordinates;
     `opts.counts` prints how many tasks a subjob holds (the AGENT view's replacement
     for one arrow per task). */
  _pills(jobs, subs, jpos, spos, opts){
    opts = opts || {};
    let s = "";
    (jobs || []).forEach(j => { const p = jpos[j.id]; if (!p) return;
      const lbl = this._jobLbl(j, opts);
      const w = Math.max(96, lbl.length * 7 + 18);
      s += '<g class="cjobg" data-job="' + esc(j.id) + '"><rect class="cjob" x="' + (p.x - w / 2) + '" y="' + (p.y - 15) + '" width="' + w + '" height="30" rx="15"/>' +
        '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle" font-size="11" font-family="ui-monospace,monospace" fill="#ffe6b0">' + esc(lbl) + '</text></g>'; });
    (subs || []).forEach(q => { const p = spos[q.id]; if (!p) return;
      const lbl = this._subLbl(q, opts);
      const w = Math.max(80, lbl.length * 6.6 + 16);
      s += '<g class="csubg" data-sub="' + esc(q.id) + '"><rect class="csub" x="' + (p.x - w / 2) + '" y="' + (p.y - 12) + '" width="' + w + '" height="24" rx="12"/>' +
        '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle" font-size="10" font-family="ui-monospace,monospace" fill="#bfe9ff">' + esc(lbl) + '</text></g>'; });
    return s;
  }
  _drawAll(){
    const agents = (this.data.agents || []).filter(a => a.session);
    const jobs = this.data.jobs || [];
    const subs = this.data.subjobs || [];   // JAG-324: job -> subjob -> agent/todos
    const grouped = this.byAgent();
    const PAD = 20, GAPX = 18, GAPY = 18, TARGETW = 1000, CW = 94, RH = 52;
    // 2026-11-09 (operator: the ALL board was "un orrore" — and then "doveva essere
    // una regola GENERALE, non per una scheda"): the pill band is ONE shared layout
    // (_pillLanes) used by BOTH modes — slots wrap, subjobs stack under their job,
    // clusters start below the band, nothing overlaps. An agent with no tasks is a
    // compact 44px chip, not a full box.
    const lanes = this._pillLanes(jobs, subs, {w: TARGETW});
    const jpos = lanes.jpos, spos = lanes.spos, TOP = lanes.top;
    const box = {}; let x = PAD, y = TOP, rowH = 0, older = 0, prereq = 0;
    agents.forEach(a => {
      // 2026-11-08: each cluster shows that agent's CURRENT plan plus the older steps it
      // depends on (faded); the footer counts what is left out.
      const plan = this._planOf(a.session); older += plan.older; prereq += plan.prereq;
      const keep = new Set(plan.nodes.map(n => n.id));
      const nodes = (grouped[a.session] || []).filter(n => keep.has(n.id)).slice(0, 40);
      const sh = this._shape(nodes);
      const w = Math.max(176, 40 + Math.max(1, sh.keys.length) * CW);
      // 2026-11-09: a task-less agent is a compact chip — a full box wasted ~100px per
      // empty agent and the board grew rows of hollow frames.
      const h = nodes.length ? (34 + sh.maxRows * RH + 16) : 44;
      if (x + w > PAD + TARGETW && x > PAD){ x = PAD; y += rowH + GAPY; rowH = 0; }
      box[a.session] = {x: x, y: y, w: w, h: h, nodes: nodes, sh: sh, cold: plan.cold};
      x += w + GAPX; rowH = Math.max(rowH, h);
    });
    const contentW = PAD + TARGETW + PAD, contentH = Math.max(y + rowH + PAD, TOP + 120);
    let body = this._defs();
    // a36188345680: which jobs already carry a relation — the member-edge fallback below
    // is drawn ONLY for a job that has none, so no edge is ever duplicated.
    const linked = new Set();
    jobs.forEach(j => (j.blocked_by || []).forEach(b => { if (!jpos[b] || !jpos[j.id]) return;
      const p = jpos[b], q = jpos[j.id], g = this._seg(p, q, 50, 50);
      linked.add(j.id);
      body += '<line class="clink job" marker-end="url(#mJob)" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>';
      // the label floats ABOVE the pills: on the centre line the pills covered its ends
      body += '<text x="' + ((p.x + q.x) / 2) + '" y="' + (Math.min(p.y, q.y) - 22) + '" text-anchor="middle" font-size="10" font-family="ui-monospace,monospace" fill="#9fb0e8">' + esc(b) + '\u2192' + esc(j.id) + '</text>';
    }));
    // JAG-324: subjob edges — subjob->subjob deps, job->subjob (parent), subjob->agent.
    subs.forEach(s => (s.deps || []).forEach(d => { if (!spos[d] || !spos[s.id]) return;
      const g = this._seg(spos[d], spos[s.id], 38, 38);
      body += '<line class="clink dep" marker-end="url(#mDep)" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>';
    }));
    subs.forEach(s => { if (!spos[s.id]) return;
      // 1ff7d486083f: a nested subjob hangs off its PARENT SUBJOB (J8.1.1 under J8.1);
      // only a top-level subjob hangs off the job itself.
      const from = (s.parent_sub && spos[s.parent_sub]) ? spos[s.parent_sub]
                                                        : (jpos[s.parent] || null);
      if (!from) return;
      linked.add(s.parent);
      const g = this._seg(from, spos[s.id], 48, 30);
      body += '<line class="clink job" x1="' + g.x1 + '" y1="' + g.y1 + '" x2="' + g.x2 + '" y2="' + g.y2 + '"/>';
    });
    subs.forEach(s => { const a = agents.find(z => z.id === s.agent); if (!a || !box[a.session] || !spos[s.id]) return;
      const b = box[a.session], d = this._curve(spos[s.id], {x: b.x + b.w / 2, y: b.y}, 30, 0);
      body += '<path class="clink assign" marker-end="url(#mAsg)" d="' + d + '"/>';
    });
    // JAG-328: a job is assigned to its COORDINATOR (the master that owns it), NOT to
    // every member — a member's piece of work is a SUBJOB (JN.j -> AX, drawn above).
    // Drawing a job->member edge produced a FALSE arrow (e.g. J7 -> A9) that
    // duplicated the subjob edge. A fan-out job (no coordinator) reaches its agents
    // only through their subjobs.
    jobs.forEach(j => { const aid = j.coordinator; if (!aid) return;
      const a = agents.find(z => z.id === aid); if (!a || !box[a.session]) return;
      const b = box[a.session], d = this._curve(jpos[j.id], {x: b.x + b.w / 2, y: b.y}, 48, 0);
      linked.add(j.id);
      body += '<path class="clink assign" marker-end="url(#mAsg)" d="' + d + '"/>';
    });
    // a36188345680 (operator: "uncorrelated JOBS in constellations with no arrow"): a job is
    // related to the board through its SUBJOBS (JN.j -> AX) or its coordinator. When
    // neither is visible in the current scope — not decomposed yet, or the subjobs
    // belong to agents outside it — the pill floated with no arrow at all. Draw the
    // SAME relation the subjob lane would show: one dashed ASSIGN edge per in-scope
    // member. No duplication: this runs ONLY for a job that already has no edge.
    jobs.forEach(j => { if (linked.has(j.id)) return;
      const mem = (j.agents || []).filter(id => agents.some(a => a.id === id));
      mem.forEach(id => { const a = agents.find(z => z.id === id); if (!a || !box[a.session]) return;
        const b = box[a.session], d = this._curve(jpos[j.id], {x: b.x + b.w / 2, y: b.y}, 48, 0);
        body += '<path class="clink assign" marker-end="url(#mAsg)" d="' + d + '"/>'; });
    });
    agents.forEach(a => { const b = box[a.session];
      body += '<rect class="cagent" x="' + b.x + '" y="' + b.y + '" width="' + b.w + '" height="' + b.h + '" rx="10"/>';
      const nodes = b.nodes;
      const jids = [...new Set(nodes.map(n => n.jid).filter(Boolean))];
      const jtag = jids.length ? ' \u00b7 ' + esc(jids.join(",")) : "";
      body += '<text x="' + (b.x + 10) + '" y="' + (b.y + 18) + '" font-size="11" font-family="ui-monospace,monospace" fill="#9fe6ff">' + esc(a.id) + ' ' + esc(a.name || "") + jtag + '</text>';
      if (!nodes.length){ body += '<text x="' + (b.x + 10) + '" y="' + (b.y + 36) + '" font-size="10" fill="#8291ad">no tasks</text>'; return; }
      const sh = b.sh, innerX = b.x + 14, innerY = b.y + 32;
      const cw = (b.w - 28) / Math.max(1, sh.keys.length), ch = (b.h - 48) / sh.maxRows;
      const pos = {}; sh.keys.forEach((k, i) => { sh.cols[k].forEach((n, j) => {
        pos[n.id] = {x: innerX + (i + 0.5) * cw, y: innerY + (j + 0.5) * ch}; }); });
      body += this._edges(nodes, pos) + this._nodesSvg(a, nodes, pos, true, b.cold);
    });
    // JAG-324: job + subjob pills on their lanes — ONE drawing shared with AGENT mode
    // (6a27e04fbc69 `_pills`), so the two views can never drift apart.
    body += this._pills(jobs, subs, jpos, spos);
    $("constWho").textContent = agents.length + " agents \u00b7 " + jobs.length + " jobs \u00b7 " + subs.length + " subjobs";
    $("constDetail").textContent = "one cluster per AGENT \u00b7 amber = JOB \u00b7 blue = SUBJOB JN.j \u2192 agent (dashed = deps/assigns)"
      + (prereq ? " \u00b7 " + prereq + " faded step(s) are prerequisites from an older plan" : "")
      + (older ? " \u00b7 " + older + " older step(s) not drawn" : "");
    return {w: contentW, h: contentH, body: body};
  }
  _wire(svg){
    svg.querySelectorAll(".cnode").forEach(gEl => {
      const sid = gEl.dataset.sid, nid = gEl.dataset.id;
      const agent = this.agentBySid(sid), node = this.nodeOf(sid, nid);
      gEl.addEventListener("mouseenter", () => { $("constDetail").textContent =
        this.label(agent, node) + " · " + (node.label || "") + " (" + node.status + ")"; });
      // 2026-12-02: LEFT click = select the agent, SILENTLY (the operator's "click one
      // and select the other"): it rings the Agents row, the org node and this cluster
      // with no view switch and no camera move. The detail card moved into the menu.
      gEl.addEventListener("click", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        if (this.onFocus) this.onFocus(agent); });
      gEl.addEventListener("dblclick", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        this.gotoTask(agent, node); });
      // ONE gather menu on every object; a task's own "Details" rides in it.
      gEl.addEventListener("contextmenu", ev => {
        ev.preventDefault(); ev.stopPropagation();
        if (this._t) clearTimeout(this._t);
        const b = gEl.getBoundingClientRect(), bb = $("constBody").getBoundingClientRect();
        gatherMenu(ev, window.__orbitApp, { agent: agent, id: node && node.id,
          onDetails: () => this.extract(agent, node, b.left - bb.left + 14, b.top - bb.top + 14) });
      });
    });
    // JAG-424d: job + subjob pills are now clickable too (same pattern as a task):
    // click = metadata popover, double-click = open the related session.
    svg.querySelectorAll(".cjobg").forEach(gEl => {
      const j = this.jobOf(gEl.dataset.job);
      gEl.addEventListener("mouseenter", () => { $("constDetail").textContent =
        j.id + " \u00b7 " + (j.status || "\u2014") + " \u00b7 " + short(j.aim || j.goal || "", 90); });
      // LEFT click = select the job's coordinator, silently; details ride in the menu.
      gEl.addEventListener("click", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        if (this.onFocus) this.onFocus(this.agentById(j.coordinator)); });
      gEl.addEventListener("dblclick", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        this.gotoAgent(this.agentById(j.coordinator)); });
      gEl.addEventListener("contextmenu", ev => {
        ev.preventDefault(); ev.stopPropagation();
        if (this._t) clearTimeout(this._t);
        const b = gEl.getBoundingClientRect(), bb = $("constBody").getBoundingClientRect();
        gatherMenu(ev, window.__orbitApp, { agent: this.agentById(j.coordinator), id: j.id,
          onDetails: () => this.extractJob(j, b.left - bb.left + 14, b.top - bb.top + 14) });
      });
    });
    svg.querySelectorAll(".csubg").forEach(gEl => {
      const s = this.subOf(gEl.dataset.sub);
      gEl.addEventListener("mouseenter", () => { $("constDetail").textContent =
        s.id + " \u2192 " + (s.agent || "?") + " \u00b7 " + (s.status || "\u2014") + " \u00b7 " + short(s.assignment || "", 80); });
      gEl.addEventListener("click", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        if (this.onFocus) this.onFocus(this.agentById(s.agent)); });
      gEl.addEventListener("dblclick", ev => { ev.stopPropagation(); if (this._t) clearTimeout(this._t);
        this.gotoAgent(this.agentById(s.agent)); });
      gEl.addEventListener("contextmenu", ev => {
        ev.preventDefault(); ev.stopPropagation();
        if (this._t) clearTimeout(this._t);
        const b = gEl.getBoundingClientRect(), bb = $("constBody").getBoundingClientRect();
        gatherMenu(ev, window.__orbitApp, { agent: this.agentById(s.agent), id: s.id,
          onDetails: () => this.extractSub(s, b.left - bb.left + 14, b.top - bb.top + 14) });
      });
    });
  }
  _pop(){ const p = document.querySelector("#constBody .cpop"); if (p) p.remove(); }
  async extract(agent, node, sx, sy){
    this._pop(); if (!agent) return;
    // JAG-431r4: the chat-extract history was cached forever (this.hist never
    // invalidated), so re-opening the same node showed stale lines after the agent
    // had worked further on the task. Drop the cached copy on every open.
    delete this.hist[agent.session];
    const p = document.createElement("div"); p.className = "cpop";
    p.innerHTML = "<b>" + esc(this.label(agent, node)) + "</b> · " + esc(node.status || "") +
      "<br>" + esc(node.label || "(no label)") +
      "<br><span class='muted'>agent</span> " + esc(agent.id) + " " + esc(agent.name || "") +
      (node.evidence ? "<div class='m'>evidence: " + esc(Constellation.plain(node.evidence)) + "</div>" : "") +
      (node.reason ? "<div class='m'>reason: " + esc(Constellation.plain(node.reason)) + "</div>" : "") +
      "<div class='m' id='cpopm'>loading chat…</div>" +
      "<span class='go' id='cpopgo'>open in Sessions \u2197 (double-click)</span>";
    const body = $("constBody"); p.style.left = Math.max(4, Math.min(sx, body.clientWidth - 300)) + "px";
    p.style.top = Math.max(4, Math.min(sy, body.clientHeight - 120)) + "px";
    body.appendChild(p);
    p.onclick = ev => ev.stopPropagation();
    p.querySelector("#cpopgo").onclick = () => this.gotoTask(agent, node);
    let h = this.hist[agent.session];
    if (h === undefined){ try { h = await this.api.get("/api/history?session=" + encodeURIComponent(agent.session)); }
      catch (e) { h = null; } this.hist[agent.session] = h; }
    const msgs = (((h || {}).messages) || []).filter(m => m.node === node.id).slice(-6);
    const box = p.querySelector("#cpopm");
    if (box) box.textContent = msgs.length
      ? msgs.map(m => (m.role === "user" ? "you: " : "ag: ") + short(m.content || "", 150)).join("\n")
      : "no chat lines stored for this task yet";
  }
  _place(p, sx, sy){ const body = $("constBody");
    p.style.left = Math.max(4, Math.min(sx, body.clientWidth - 300)) + "px";
    p.style.top = Math.max(4, Math.min(sy, body.clientHeight - 120)) + "px";
    body.appendChild(p); p.onclick = ev => ev.stopPropagation(); }
  extractJob(j, sx, sy){
    this._pop(); if (!j || j.id == null) return;
    const subs = (((this.data || {}).subjobs) || []).filter(s => s.parent === j.id);
    const p = document.createElement("div"); p.className = "cpop";
    p.innerHTML = "<b>" + esc(j.id) + "</b> \u00b7 " + esc(j.status || "\u2014") +
      "<br>" + esc(short(j.aim || j.goal || "(no aim)", 220)) +
      "<div class='m'><span class='muted'>coordinator</span> " + esc(j.coordinator || "\u2014") +
      "<br><span class='muted'>team</span> " + esc((j.agents || []).join(", ") || "\u2014") +
      ((j.blocked_by && j.blocked_by.length) ? "<br><span class='muted'>blocked by</span> " + esc(j.blocked_by.join(", ")) : "") +
      "<br><span class='muted'>subjobs</span> " + (subs.length ? esc(subs.map(s => s.id + " \u2192 " + (s.agent || "?")).join(", ")) : "(none yet)") +
      "</div>" +
      (j.coordinator ? "<span class='go'>open coordinator in Sessions \u2197 (double-click)</span>" : "");
    this._place(p, sx, sy);
  }
  extractSub(s, sx, sy){
    this._pop(); if (!s || s.id == null) return;
    const p = document.createElement("div"); p.className = "cpop";
    p.innerHTML = "<b>" + esc(s.id) + "</b> \u2192 " + esc(s.agent || "?") + " \u00b7 " + esc(s.status || "\u2014") +
      "<br>" + esc(short(s.assignment || "(no assignment)", 220)) +
      "<div class='m'><span class='muted'>job</span> " + esc(s.parent || "\u2014") +
      ((s.deps && s.deps.length) ? "<br><span class='muted'>depends on</span> " + esc(s.deps.join(", ")) : "") +
      ((s.todos && s.todos.length) ? "<br><span class='muted'>todos</span> " + esc(s.todos.join(", ")) : "") +
      "</div>" +
      (s.agent ? "<span class='go'>open agent in Sessions \u2197 (double-click)</span>" : "");
    this._place(p, sx, sy);
  }
  /* JAG-431r10: navigate the MAIN app to a session/task. When the deck runs EMBEDDED
     (Control tab iframe) we must ask the PARENT to navigate — a location change here
     would load the main app INSIDE the deck frame. Detached (/orbit) navigates itself. */
  _deckGo(session, node, keepPanel){
    if (!session) return;
    if (window.self !== window.top){
      try { window.parent.postMessage({ type: "longrun-open-task", session: session,
        node: node == null ? null : String(node), keepPanel: !!keepPanel }, "*"); return; } catch (e) {}
    }
    let url = "/?token=" + encodeURIComponent(this.api.token) +
      "&session=" + encodeURIComponent(session);
    if (node != null) url += "&node=" + encodeURIComponent(node);
    location.href = url;
  }
  gotoTask(agent, node){ if (!agent) return; this._deckGo(agent.session, node && node.id); }
  /* 2026-11-29 (operator): a single click on an ORG box opens the same session as
     "View agent sheet" but with keepPanel=true, so the hosted float panel stays up. */
  gotoAgent(agent, keepPanel){ if (!agent) return; this._deckGo(agent.session, null, keepPanel); }
}

/* 2026-12-02 (operator: "how to click on one and select automatically the other" +
   "one vocabulary, same order" + "not necessarily spawning a new tab … the other
   shall self-sync but not appear in front"): ONE gather menu — the SAME verbs in the
   SAME order on EVERY object (agent · task · job · subjob). "Select & centre" is
   SILENT (no view switch, no camera yank); the "Show in …" verbs are the explicit,
   reveal-in-place navigation the right-click is allowed to do. `extra` appends the
   element's own actions after a separator. */
function gatherMenu(ev, app, o){
  o = o || {};
  if (!app) return null;
  const agent = o.agent || null;
  const sid = agent && agent.session;
  const rows = [];
  if (sid) rows.push(["\u2197 Open in Sessions", () => app.tac.gotoAgent(agent)]);
  if (sid) rows.push(["\u25c6 Show in Agents", () => { app.applyView("agents"); app.agents.focusAgent(sid, true); }]);
  if (sid) rows.push(["\u25c6 Show in Org chart", () => { app.applyView("org"); app.org.selectNode(sid, true); }]);
  if (sid) rows.push(["\u25c6 Show in Constellation", () => { app.applyView("const"); app.tac.selectSession(sid); }]);
  if (sid) rows.push(["\u25c9 Select & centre", () => app.selectAgentSession(sid)]);
  if (o.onDetails) rows.push(["\u24d8 Details", o.onDetails]);
  if (o.id) rows.push(["\u29c9 Copy id", () => { try { navigator.clipboard.writeText(String(o.id)); toast("copied " + o.id); } catch (e) {} }]);
  const extra = o.extra || [];
  if (!rows.length && !extra.length) return null;
  const cells = rows.map((r, i) => '<div data-i="' + i + '">' + r[0] + '</div>').join("")
    + (extra.length ? '<div class="sep"></div>'
        + extra.map((r, i) => '<div data-x="' + i + '">' + r[0] + '</div>').join("") : "");
  const m = openPopover(ev, '<div style="display:flex;flex-direction:column;gap:2px;min-width:212px">' + cells + '</div>',
    {w: 228, h: 40 + (rows.length + extra.length) * 27});
  m.querySelectorAll("[data-i]").forEach(b => { b.onclick = () => { closePopover(); rows[Number(b.dataset.i)][1](); }; });
  m.querySelectorAll("[data-x]").forEach(b => { b.onclick = () => { closePopover(); extra[Number(b.dataset.x)][1](); }; });
  return m;
}

// M4: module exports
export { STC, Constellation, gatherMenu };
