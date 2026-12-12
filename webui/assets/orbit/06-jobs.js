/* ---------------------------------------------------------------- Jobs --- */

// M4: cross-module imports
import { $, esc, short } from './01-api.js';
import { toast, uiAsk, uiConfirm } from './02-popovers.js';
import { gatherMenu } from './05-constellation.js';

class JobsView {
  constructor(api, onChanged, onOpenAgent, onScopeChange){
    this.api = api; this.onChanged = onChanged;
    this.onOpenAgent = onOpenAgent; this.onScopeChange = onScopeChange;
    this.jobs = []; this.allJobs = []; this.open = null;
    // bdeb903f735c: the OPENED job's FULL detail (GET /api/jobs/<id>) — the LIST payload
    // does not carry `conflicts` (I-7) or `products` (IS-4), so they are read from
    // detail ONLY for the one row the operator expanded (no per-job graph reads on
    // the list path).
    this.openDetail = null;
    // 2026-11-16: the Sessions window opens this panel SCOPED to the active chat.
    // `all` is the Control parity mode; `session` filters the team jobs to the
    // session's agent and prepends the read-only in-session subagent ledger.
    this.scope = "all"; this.scopeSession = ""; this.scopeAgent = ""; this.sj = [];
    const sel = $("jobScope");
    if (sel) sel.onchange = () => {
      this.scope = sel.value === "session" ? "session" : "all";
      if (this.onScopeChange) this.onScopeChange(this.scope);
      else this.render(this.allJobs, this.sj);
    };
    // 2026-12-02 (operator: "no way to filter jobs in the pane"): a live text filter
    // over id / aim / agent / status — the pane can hold 50+ jobs, so the operator
    // needs to narrow it. Re-paints in place; the input itself is never rebuilt.
    const filt = $("jobFilter");
    if (filt) filt.oninput = () => this.render(this.allJobs, this.sj);
    // 452bdeda0f29 (IS-2): list ⇄ board. The board groups the SAME `this.jobs` rows into
    // one column per status — the operator's "no control at all" fix. The choice
    // persists per browser so a reload keeps the operator's view.
    this.mode = "list";
    try { if (localStorage.getItem("sf_jobs_view") === "board") this.mode = "board"; } catch (e) {}
    const vb = $("jobView");
    if (vb) vb.onclick = () => {
      this.mode = (this.mode === "board") ? "list" : "board";
      try { localStorage.setItem("sf_jobs_view", this.mode); } catch (e) {}
      this._paintView();
      this.render(this.allJobs, this.sj);
    };
    this._paintView();
  }
  _paintView(){
    const vb = $("jobView");
    if (!vb) return;
    const b = this.mode === "board";
    vb.dataset.view = this.mode;
    vb.textContent = b ? "\u25a4" : "\u25a6";
    vb.setAttribute("aria-pressed", b ? "true" : "false");
    vb.title = b ? "list view — one row per job" : "board view — columns by status";
  }
  /* 452bdeda0f29 (IS-2): the columns, in reading order of the work's life. Every status a
     job can hold has a home; an unknown status lands in a trailing column so a row
     is never silently dropped. */
  _boardCols(){ return ["created", "blocked", "queued", "running", "partial", "done", "error"]; }
  _boardHtml(){
    const cols = this._boardCols();
    const by = {};
    this.jobs.forEach(j => {
      const s = String((j && j.status) || "created");
      (by[cols.indexOf(s) >= 0 ? s : "other"] = by[cols.indexOf(s) >= 0 ? s : "other"] || []).push(j);
    });
    /* v1494b: a card carries the SAME open body as a list row (`_openBody`), so a
       card click expands in place — before, it set `open` and rendered nothing. */
    const _card = j => '<div class="job-item"><div class="job" data-id="' + esc(j.id) + '" data-kind="team">' +
      '<span class="jstack"><span class="st ' + esc(j.status) + '">' + esc(j.status) + '</span>' +
      '<span class="aid">' + esc(j.id) + '</span></span>' +
      this._tagHtml(j) + this._commentChip(j) +
      '<span class="muted job-goal" title="' + esc(j.aim || j.goal || "") + '">' + esc(j.aim || j.goal || "") + '</span>' +
      '<button class="btn ghost mini icon-action dots" data-jmore="' + esc(j.id) + '" data-canrun="' +
      ((j.status !== "running" && j.status !== "blocked") ? "1" : "0") + '"' +
      ' aria-haspopup="menu" aria-label="job actions for ' + esc(j.id) + '" title="job actions for ' + esc(j.id) + '">\u22ee</button>' +
      '</div>' + this._openBody(j) + '</div>';
    const keys = cols.concat(Object.keys(by).filter(k => k === "other"));
    return '<div class="jobboard">' + keys.map(k => {
      const rows = by[k] || [];
      return '<div class="jcol" data-col="' + esc(k) + '">' +
        '<div class="jcol-h"><span>' + esc(k) + '</span><span class="n">' + rows.length + '</span></div>' +
        '<div class="jcol-b">' + rows.map(_card).join("") + '</div></div>';
    }).join("") + '</div>';
  }
  setSession(sid, agentId){
    const changed = this.scopeSession !== (sid || "");
    this.scopeSession = sid || "";
    this.scopeAgent = agentId || "";
    // A NEW session starts scoped; a 5s poll of the same session must keep the
    // operator's "all jobs" choice. No session = the Control deck's parity mode.
    if (!this.scopeSession) this.scope = "all";
    else if (changed) this.scope = "session";
    this._paintScope();
  }
  setScope(v){ this.scope = v === "all" ? "all" : "session"; this._paintScope(); }
  _paintScope(){
    const tools = $("jobScopeTools"), sel = $("jobScope");
    if (tools) tools.hidden = !this.scopeSession;
    if (sel) sel.value = this.scope;
  }
  _inScope(j){
    if (this.scope !== "session") return true;
    if (!this.scopeAgent) return false;
    return (j.agents || []).includes(this.scopeAgent) || j.coordinator === this.scopeAgent;
  }
  /* 2026-12-02: the live job filter — one place that reads the field and one that
     tests a row, so every render path agrees. Matches id, status, aim, coordinator
     and the crew, case-insensitively. */
  _filterText(){ const el = $("jobFilter"); return ((el && el.value) || "").trim().toLowerCase(); }
  _matchFilter(j){
    const q = this._filterText();
    if (!q) return true;
    return [j.id, j.status, j.aim || j.goal || "", j.coordinator || "",
            (j.agents || []).join(" "), (j.labels || []).join(" "),
            (j.priority ? "#" + j.priority : "")].join(" ").toLowerCase().indexOf(q) >= 0;
  }
  /* 55e40a9f2961 (IS-1): the issue's categorization, drawn on the row. A priority badge
     only when it is set (0 = none collapses, per the WebUI graphic rule), and the
     tags as small chips. Both are read-only here; `jobs set` / the ⋮ menu edit. */
  _tagHtml(j){
    const pri = (j.priority && j.priority > 0)
      ? '<span class="jpri p' + esc(String(j.priority)) + '" title="priority ' +
        esc(String(j.priority)) + ' (1 urgent … 4 low)" aria-label="priority ' +
        esc(String(j.priority)) + '">P' + esc(String(j.priority)) + '</span>' : "";
    const labs = (j.labels || []).map(l =>
      '<span class="jlab">' + esc(l) + '</span>').join("");
    return (pri || labs) ? '<span class="job-labels">' + pri + labs + '</span>' : "";
  }
  /* e5e95e78dede (IS-3): the comment count, drawn ONLY when the thread is non-empty (an
     empty slot collapses, per the WebUI graphic rule). The ⋮ menu adds a comment;
     the expanded row shows the thread. */
  _commentChip(j){
    const n = ((j && j.comments) || []).length;
    if (!n) return "";
    const lbl = n + " comment" + (n === 1 ? "" : "s");
    return '<span class="jcmt" title="' + lbl + '" aria-label="' + lbl + '">\uD83D\uDCAC' +
      esc(String(n)) + '</span>';
  }
  _stamp(ts){
    if (!ts) return "";
    try { return new Date(ts * 1000).toLocaleString(); } catch (e) { return ""; }
  }
  /* e5e95e78dede (IS-3): the READ-ONLY discussion thread, shown when the row is expanded.
     Adding is a modal (the ⋮ menu), never an inline field, so the panel's 5s poll
     re-render cannot wipe a half-typed comment. */
  _threadHtml(j){
    const cs = (j && j.comments) || [];
    const rows = cs.map(c => '<div class="cmt">' +
      '<span class="cmt-a" title="' + esc(c.author || "") + '">' + esc(c.author || "?") + '</span>' +
      '<span class="cmt-t">' + esc(c.text || "") + '</span>' +
      '<span class="cmt-w">' + esc(this._stamp(c.ts)) + '</span></div>').join("");
    return '<div class="cmtbox" data-cmt="' + esc(j.id) + '">' +
      (rows || '<div class="cmt-none">no comments yet</div>') + '</div>';
  }
  /* bdeb903f735c (IS-4): the opened job's WORK PRODUCT — the files its subjobs touched —
     plus the write CONFLICTS (I-7: one path two agents wrote, where one write may
     have lost work). Both live only on the job's DETAIL and are painted when the
     row is expanded. The conflict strip is collapsed when there are none; the work
     product box always renders and SPEAKS when empty ("nothing written yet"), so an
     expanded job never shows a blank gap the operator must interpret. */
  _detailHtml(d){
    if (!d) return "";
    const conf = (d.conflicts || []).map(c =>
      '<span class="rl bad" title="written by more than one agent of this job \u2014 one write may have overwritten the other">\u26a0 ' +
      esc(c.path) + ' (' + esc((c.agents || []).join(", ")) + ')</span>').join("");
    const prod = d.products || [];
    const prodRows = prod.map(r => '<div class="runrow wp" title="files this subjob\u2019s work touched">' +
      '<span class="st">' + esc(r.subjob) + ' \u2192 ' + esc(r.agent || "") + '</span>' +
      '<span class="wp-files">' + esc((r.files || []).join(", ")) + '</span></div>').join("");
    const prodHtml = '<div class="wpbox"><b class="wp-h">Work product</b>' +
      (prodRows || '<div class="wp-none">nothing written yet by this job\u2019s agents</div>') + '</div>';
    if (!conf && !prod.length) return '<div class="job-detail">' + prodHtml + '</div>';
    return '<div class="job-detail">' +
      (conf ? '<div class="job-meta">' + conf + '</div>' : "") + prodHtml + '</div>';
  }
  /* bdeb903f735c: fetch ONE job's full detail (GET /api/jobs/<id>) and re-render IF it is
     still the open row. The list payload is cheap (no graph reads); the detail —
     which resolves per-subjob paths from the task graphs — is read only on expand. */
  async _loadDetail(jid){
    let d = null;
    try { d = await this.api.get("/api/jobs/" + encodeURIComponent(jid)); }
    catch (e) { d = null; }
    if (this.open === jid && d && d.id === jid) {
      this.openDetail = d;
      this.render(this.allJobs, this.sj);
    }
  }
  /* v1494b: a job's SUBJOB rows (J8.1, J8.1.1 …), in HIERARCHICAL natural order
     (by numeric path, so a child follows its parent at ANY depth). ONE builder for
     the list row and the board card, so the two modes never drift. */
  _subRows(j){
    const subs = (j && j.subjobs) || {};
    const _path = s => String(s).split(".").slice(1).map(n => parseInt(n, 10) || 0);
    const _cmp = (a, b) => { const A = _path(a), B = _path(b);
      for (let i = 0; i < Math.max(A.length, B.length); i++) {
        const d = (A[i] || 0) - (B[i] || 0); if (d) return d; } return 0; };
    return Object.keys(subs).sort(_cmp).map(sid => {
      const s = subs[sid];
      const depth = Math.max(0, String(sid).split(".").length - 2);   // J8.1 -> 0, J8.1.2 -> 1
      const dur = (s.started && s.ended) ? (' \u00b7 ' + Math.round(s.ended - s.started) + 's') : '';
      return '<div class="runrow subjob" data-sub="' + esc(sid) + '" style="padding-left:' + (12 + depth * 16) + 'px">' +
        '<span class="st">' + esc(s.id) + ' \u2192 ' + esc(s.agent) + '</span>' +
        '<span>' + esc(s.status || "pending") + dur + '</span>' +
        '<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(short(s.result || s.error || s.assignment || "", 70)) + '</span>' +
        '<button class="btn mini ghost icon-action" data-go="' + esc(s.agent) + '" title="Open ' + esc(s.agent) + '\u2019s session" aria-label="Open ' + esc(s.agent) + '\u2019s session">\u2197</button></div>';
    }).join("");
  }
  /* v1494b: the body of an OPEN job row — the write conflicts + work product
     (`_detailHtml`, from the DETAIL the row fetched on expand), the discussion
     thread, and the subjob rows. ONE builder shared by the LIST row and the BOARD
     card, so clicking a card in EITHER mode shows the same expanded job (before,
     a board-card click set `open` but rendered nothing). */
  _openBody(j){
    if (this.open !== j.id) return "";
    const det = (this.openDetail && this.openDetail.id === j.id)
      ? this._detailHtml(this.openDetail) : "";
    return det + this._threadHtml(j) + this._subRows(j);
  }
  /* 2026-11-18 (A54, round 103): the first version of this header listed a HARDCODED
     three states ("running · blocked · pending"), so a session whose rows were
     7 `error` + 16 `done` printed "0 running / 23" above them — the same lie as the
     "0 running / 9" the operator reported. Every state PRESENT is now counted, from
     the rows themselves; `done` goes last because it is the resting state. */
  _countText(rows){
    const order = ["running", "blocked", "pending", "queued", "created", "partial", "error", "done"];
    const by = {};
    rows.forEach(j => { const s = (j && j.status) || "unknown"; by[s] = (by[s] || 0) + 1; });
    const states = Object.keys(by).sort((a, b) => {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      const ra = ia < 0 ? order.length : ia, rb = ib < 0 ? order.length : ib;
      return (ra - rb) || (a < b ? -1 : a > b ? 1 : 0);
    });
    return rows.length
      ? (states.map(s => by[s] + " " + s).join(" \u00b7 ") + " / " + rows.length) : "\u2014";
  }
  _sjHtml(){
    if (this.scope !== "session") return "";
    const jobs = (this.sj && this.sj.jobs) || [];
    /* 2026-11-20: SJ is the in-chat subagent ledger, NOT a team job. The header
       says so, carries its OWN count, and states that nothing here is
       dispatched (no run/delete door; the SJ life belongs to the agent). */
    const nSubs = jobs.reduce((n, j) => n + ((j.subjobs || []).length), 0);
    const head = '<div class="sj-sep"><b>In-chat subagents</b><span>' + (jobs.length
      ? (jobs.length + ' batch' + (jobs.length === 1 ? '' : 'es') + ' · ' +
         nSubs + ' in-chat subjob' + (nSubs === 1 ? '' : 's') + ' · ' +
         this._countText(jobs) + ' · not dispatched · read-only')
      : '0 · no in-chat subagent batch in this session') + '</span></div>';
    if (!jobs.length) return head;
    const rows = jobs.map(j => {
      const subs = j.subjobs || [];
      const key = "sj:" + String(j.id);
      const open = this.open === key;
      const subHtml = open ? subs.map(s => {
        const bits = [
          s.status ? ("status " + s.status) : "",
          (s.deps && s.deps.length) ? ("deps " + s.deps.join(", ")) : "",
          s.error ? ("error: " + s.error) : (s.result ? ("result: " + String(s.result).slice(0, 240)) : "")
        ].filter(Boolean).join(" · ");
        /* `data-sjsub`, never `data-sub`: that marker belongs to team subjobs
           and `focusJob()` rings `.runrow[data-sub=…]`. Two id spaces must not
           share one selector. */
        return '<div class="runrow" data-sjsub="' + esc(s.id) + '" style="padding-left:24px" title="' + esc(bits) + '">' +
          '<span class="st">' + esc(s.id) + (s.label ? (" " + esc(s.label)) : "") + '</span>' +
          '<span>' + esc(s.status || "pending") + '</span>' +
          '<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' +
          esc(short(bits, 120)) + '</span></div>';
      }).join("") : "";
      return '<div class="job-item sj-item"><div class="job" data-sj="' + esc(j.id) + '" data-kind="session">' +
        '<span class="jstack"><span class="st ' + esc(j.status || "") + '">' + esc(j.status || "—") + '</span>' +
        '<span class="aid">' + esc(j.id) + '</span></span>' +
        '<span class="muted job-goal" title="' + esc(j.aim || j.goal || "") + '">' + esc(j.aim || j.goal || "(no aim)") + '</span>' +
        '<span class="rl">' + subs.length + ' in-chat subjob' + (subs.length === 1 ? "" : "s") + '</span></div>' +
        subHtml + '</div>';
    }).join("");
    return head + rows;
  }
  _coord(jid){ const j = this.jobs.find(x => x.id === jid); return (j && j.coordinator) || ""; }
  /* 2026-11-16 (operator): ONE job menu — the row's ⋮ and a right-click open the same
     items, and "open coordinator" actually travels (the same onOpenAgent the row's
     double-click uses), so the menu never promises a panel it does not reach. */
  openJobMenu(ev, jid, canRun){
    const coord = this._coord(jid), app = window.__orbitApp;
    const ca = (this.agentOf && coord) ? this.agentOf(coord) : null;
    // 2026-12-02: the SAME gather vocabulary as every other object; the job's own
    // run/delete actions ride after the separator (`extra`).
    const extra = [];
    // e5e95e78dede (IS-3): add to the job's discussion thread. A MODAL prompt (never an
    // inline field inside #jobs, which the 5s poll re-renders); the thread itself
    // is read-only on the expanded row.
    extra.push(["\uD83D\uDCAC add comment", async () => {
      const text = await uiAsk({title: "Comment on " + jid,
        hint: "What should be recorded on this issue? (readable by the coordinator and in the thread)",
        value: "", okLabel: "comment"});
      if (text === null || !String(text).trim()) return;
      const r = await this.api.post("/api/jobs/" + encodeURIComponent(jid) + "/comment",
        {text: String(text)});
      if (!r || r.ok === false){ toast((r && r.error) || "comment failed", "err"); return; }
      if (this.onChanged) this.onChanged(); else this.render(this.allJobs, this.sj);
    }]);
    if (canRun) extra.push(["\u25b6 run job", () => this.dispatch(jid)]);
    extra.push(["\u00d7 delete job", async () => {
      if (!(await uiConfirm("Delete job " + jid + "?", "",
        {okLabel: "delete", danger: true}))) return;
      const r = await this.api.del("/api/jobs/" + encodeURIComponent(jid));
      if (!r || r.ok === false){ toast((r && r.error) || "delete failed", "err"); return; }
      if (this.onChanged) this.onChanged();
    }]);
    gatherMenu(ev, app, { agent: ca, id: jid, extra: extra });
  }
  render(list, sj){
    this.allJobs = list || [];
    this.sj = sj || this.sj || [];
    this._paintScope();
    this.jobs = this.allJobs.filter(j => this._inScope(j) && this._matchFilter(j));
    /* 2026-11-20 (operator: "SJ are the subagents inline in the chat, jobs are
       between the agents of the team"): the two ledgers are DIFFERENT objects and
       never share a counter. The header describes the TEAM jobs this panel is
       about; the in-chat SJ ledger below carries its own count and says it is not
       dispatched. Team rows come first so the panel opens on its subject. */
    $("jobsCount").textContent = this._countText(this.jobs);
    const _teamHtml = this.jobs.map(j => {
      // JAG-322/335/484 + JAG-326/1ff7d486083f: the job's SUBJOBS, indented by org depth in
      // HIERARCHICAL natural order, are drawn by `_subRows`. bdeb903f735c/v1494b: the open
      // body (write conflicts + work product + thread + those subjob rows) is ONE
      // builder, `_openBody`, shared with the BOARD card — so a card click expands.
      const canRun = (j.status !== "running" && j.status !== "blocked");
      // 1ab4eabcda21 (operator: "no sense A12->A12, it's a self giving work"): the coordinator is
      // named ONCE, and the arrow appears only when there is a DISTINCT crew to hand to.
      const crew = (j.agents || []).filter(a => a && a !== j.coordinator);
      const relHtml = (j.coordinator || crew.length
        ? '<span class="rl" title="coordinator ' + esc(j.coordinator || "") + ' · team ' + esc(crew.join(",")) + '">' +
          esc(j.coordinator || "unassigned") + (crew.length ? ' ⇢ ' + esc(crew.join(",")) : "") + '</span>' : "") +
        /* 2026-11-18 (operator, same report): `blocked_by` is a dependency of a job
           that has NOT started; once it runs or finishes the chip read as "still
           blocked" on a DONE row (live: J35/J32/J29 done, each wearing "blocked by
           J3x"). The chip is painted only while the dependency can still hold. */
        ((j.blocked_by && j.blocked_by.length && ["pending", "queued", "blocked"].indexOf(j.status) >= 0)
          ? '<span class="rl" title="job dependencies">blocked by ' + esc(j.blocked_by.join(", ")) + '</span>' : "");
      const relationHtml = relHtml ? '<div class="job-meta">' + relHtml + '</div>' : "";
      return '<div class="job-item"><div class="job" data-id="' + esc(j.id) + '" data-kind="team">' +
        '<span class="jstack"><span class="st ' + esc(j.status) + '">' + esc(j.status) + '</span>' +
        '<span class="aid">' + esc(j.id) + '</span></span>' +
        '<span class="muted job-goal" title="' + esc(j.aim || j.goal || "") + '">' + esc(j.aim || j.goal || "") + '</span>' +
        this._tagHtml(j) + this._commentChip(j) +
        /* b393ef4ac309: run/delete are ONE vertical menu, so the aim keeps the row's width. */
        '<button class="btn ghost mini icon-action dots" data-jmore="' + esc(j.id) + '" data-canrun="' + (canRun ? "1" : "0") + '"' +
        ' aria-haspopup="menu" aria-label="job actions for ' + esc(j.id) + '" title="job actions for ' + esc(j.id) + '">⋮</button></div>' +
        relationHtml + this._openBody(j) + '</div>'; }).join("");
    const _teamSep = this.jobs.length
      ? '<div class="sj-sep"><b>Team jobs</b><span>coordinator + org team \u00b7 dependency waves</span></div>'
      : "";
    const _empty = '<div class="empty">' + (this._filterText()
        ? ('no job matches \u201c' + esc(this._filterText()) + '\u201d \u2014 clear the filter to see all jobs.')
        : (this.scope === "session"
            ? (this.scopeAgent
                ? "no team job names this agent yet \u2014 switch to all jobs to see every job."
                : "this session has no agent id yet \u2014 no team jobs.")
            : "no team jobs yet \u2014 write an aim and pick who to give it to.")) + '</div>';
    /* 452bdeda0f29 (IS-2): board mode replaces the flat list with columns by status (the
       SJ ledger stays below — a different object). Cards reuse the list anatomy, so
       the shared handlers below wire them identically. */
    const _body = (this.mode === "board")
      ? (this.jobs.length ? this._boardHtml() : _empty)
      : (_teamSep + (_teamHtml || _empty));
    /* 2026-12-12 (operator: "the strategic [board] view goes crazy after a while"):
       the 5s poll re-renders this list. Replacing `#jobs.innerHTML` re-creates the
       board card scroller, so its horizontal position snapped back to 0 every five
       seconds (measured: 220 -> 0 while the operator was reading a later column).
       Remember BOTH scroll axes and put them back on the new DOM, so a live refresh
       can never yank the view out from under a finger. */
    const _jobsEl = $("jobs");
    const _keepTop = _jobsEl ? _jobsEl.scrollTop : 0;
    const _oldBoard = _jobsEl ? _jobsEl.querySelector(".jobboard") : null;
    const _keepLeft = _oldBoard ? _oldBoard.scrollLeft : 0;
    $("jobs").innerHTML = _body + this._sjHtml();
    const _newBoard = $("jobs").querySelector(".jobboard");
    if (_jobsEl && _keepTop) _jobsEl.scrollTop = _keepTop;
    if (_newBoard && _keepLeft) _newBoard.scrollLeft = _keepLeft;
    $("jobs").querySelectorAll("[data-jmore]").forEach(b => { b.onclick = (e) => {
      e.stopPropagation();
      this.openJobMenu(e, b.dataset.jmore, b.dataset.canrun === "1");
    }; });
    // 2026-11-16 (operator): the same job menu on right-click, at the pointer.
    $("jobs").querySelectorAll(".job[data-id]").forEach(el => {
      el.oncontextmenu = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, a, button")) return;
        ev.preventDefault();
        const rb = el.querySelector("[data-jmore]");
        this.openJobMenu(ev, el.dataset.id, !!(rb && rb.dataset.canrun === "1"));
      };
    });
    // JAG-335 / JAG-484: a subjob row is NOT a second "open the agent" click (that
    // is the ORG chart's job) — it only swallows the click so it cannot collapse the
    // job. The explicit "\u2197 session" button on the right does the navigation and
    // REUSES the deck's shared onOpenAgent callback (no duplicated open logic).
    $("jobs").querySelectorAll("[data-sub]").forEach(el => {
      el.onclick = (e) => e.stopPropagation(); });
    $("jobs").querySelectorAll("[data-go]").forEach(b => {
      b.onclick = (e) => { e.stopPropagation();
        if (this.onOpenAgent) this.onOpenAgent(b.dataset.go); }; });
    $("jobs").querySelectorAll(".job:not([data-sj])").forEach(el => {
      // JAG-431r4: a double-click also fires two `click`s first, and the first
      // click's render() replaced #jobs.innerHTML — destroying the node the dblclick
      // needed — so "double-click to open the coordinator" was unreliable and always
      // left the row collapsed. Debounce the expand toggle so dblclick cancels it
      // (same 210ms pattern used for the constellation nodes).
      let jt = null;
      // 2026-12-02: a LEFT click ALSO selects the job's coordinator, silently (the
      // operator's "click one and select the other"). The expand toggle is unchanged.
      el.onclick = () => { clearTimeout(jt);
        if (this.onSelect) this.onSelect(this._coord(el.dataset.id));
        jt = setTimeout(() => {
          const id = el.dataset.id;
          this.open = (this.open === id) ? null : id;
          this.openDetail = null;                 // never leak the previous job's detail
          this.render(this.allJobs, this.sj);
          if (this.open === id) this._loadDetail(id);   // conflicts (I-7) + work product (IS-4)
        }, 210); };
      el.ondblclick = () => { clearTimeout(jt);
        if (this.onOpenAgent) this.onOpenAgent(this._coord(el.dataset.id)); };
    });
    // In-session subagent jobs are introspection: clicking expands the subjob rows,
    // there is no dispatch/delete door (the SJ lifecycle belongs to the agent).
    $("jobs").querySelectorAll("[data-sj]").forEach(el => {
      el.onclick = () => {
        const key = "sj:" + String(el.dataset.sj);
        this.open = (this.open === key) ? null : key;
        this.render(this.allJobs, this.sj);
      };
    });
  }
  /* b45a709c376e/670b74bf0bd6: the Sessions Plan panel hands us a job or subjob id
     (postMessage longrun-focus-job) — expand the parent job, scroll the
     exact row into view and ring it, so the two panels never disagree about
     which job is which. Job and subjob are different entities: J17 rings the
     job row, J17.4 rings that subjob's own row. */
  focusJob(jid){
    let full = String(jid == null ? "" : jid).trim();
    if (/^\d+(\.\d+)*$/.test(full)) full = "J" + full;
    const m = full.match(/^[jJ](\d+(\.\d+)*)$/);
    if (m) full = "J" + m[1];
    if (!full) return;
    const dot = full.indexOf(".");
    const parent = dot < 0 ? full : full.slice(0, dot);
    let rec = this.jobs.find(j => String(j.id) === parent);
    // The Plan panel's J-chip can name a job outside this session's slice. The
    // handover must still land: widen the scope to ALL and re-render, then focus.
    if (!rec && this.scope === "session"){
      const wide = this.allJobs.find(j => String(j.id) === parent);
      if (wide){ this.scope = "all"; this._paintScope(); this.jobs = this.allJobs.slice(); rec = wide; }
    }
    if (!rec) return;
    this.open = rec.id;
    this.openDetail = null;
    this.render(this.allJobs, this.sj);
    this._loadDetail(rec.id);   // bdeb903f735c: conflicts + work product arrive with the detail
    const panel = document.querySelector('section.panel[data-panel="jobs"]');
    if (panel && panel.hidden === false) {
      try { panel.scrollIntoView({ block: "nearest", behavior: "smooth" }); } catch (_) {}
    }
    // subjob row first (exact row), else the job row itself.
    const el = (dot >= 0 && document.querySelector('.runrow[data-sub="' + full + '"]')) ||
               document.querySelector('.job[data-id="' + parent + '"]');
    if (!el) return;
    try { el.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (_) {}
    el.classList.add("focusring");
    clearTimeout(window.__jobFocusT);
    window.__jobFocusT = setTimeout(() => el.classList.remove("focusring"), 3200);
  }
  async dispatch(jid){
    const r = await this.api.post("/api/jobs/" + encodeURIComponent(jid) + "/dispatch", {});
    // JAG-322: a refused run (no agents left, blocked, already running) must be
    // visible — before, the click silently did nothing.
    if (!r || r.ok === false) toast((r && r.error) || "could not run job", "err");
    if (this.onChanged) this.onChanged();
  }
}

// M4: module exports
export { JobsView };
