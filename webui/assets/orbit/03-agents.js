/* ----------------------------------------------------- Agents (table) ---- */

// M4: cross-module imports
import { $, esc, fillSelect, genState } from './01-api.js';
import { closePopover, openPopover, toast, uiConfirm, uiNotice } from './02-popovers.js';

class AgentsView {
  constructor(api, onChanged, onOpenAgent){ this.api = api; this.onChanged = onChanged;
    this.onOpenAgent = onOpenAgent; this.agents = [];
    this.models = []; this.teams = []; this.open = null; this.running = new Set();
    // JAG-536: the official icon+colour palette, straight from GET /api/teams — the
    // create bar and the edit form render their picker from it, so the UI can never
    // offer an icon the backend would not accept.
    this.palette = [];
    // JAG-431r4: full (unfiltered) agent roster — the team-scoped `this.agents` list
    // must not be used to build the REPORTS-TO dropdown, or a manager outside the
    // selected team vanishes and its edge can be silently cleared.
    this.roster = [];
    // JAG-2.4: every SESSION (designated agents + plain sessions) — the assign pool.
    this.pool = [];
    // I-9: `{agentId: {at, run_id, section, tool}}` — the newest Architect write per
    // agent, from the ONE automation ledger (`GET /api/architect/writes`). Empty =
    // no prompt on this board was written by an automation, and no badge renders.
    this.written = {};
    // JAG-2.8: leadership first is the DEFAULT order — an orchestrator must sit at the
    // top of its team, not wherever its A-id lands. "id" keeps the old flat order.
    // f853eef9ef04: sort key AND direction come from the shared filter panel; the page keeps
    // only the value it applies (no second list of modes here).
    this.sort = "leader"; this.dir = "asc";
    // projmenu-groupsort: the UPPER level has its own shared key (the group spec in
    // filtersort.js), read the same way — the value only, the spec lives there.
    this.gsort = "manual"; this.gdir = "asc";
    // 2026-12-11: the session id whose ROLE.md ✨ draft is IN FLIGHT (null when idle).
    // The 5s poll rebuilds the table; a draft that takes longer than the poll wrote
    // its text into a textarea the rebuild had already replaced — the field looked
    // dead ("some generate icons don't work"). While this is set, render() defers.
    this._genBusy = null;
    this.closed = new Set(); this._groupIds = [];
    // ec021d5524a9: row order shares the Sessions sidebar store (GET/PATCH
    // /api/sidebar/order, kind "session") through the shared DragSort engine
    // (webui/assets/dragsort.js) — the same reorder code as webui/index.html,
    // keyed by session id so both pages agree. No second order truth.
    // f3f81935554b: team order too (kind "team") — the group headers drag exactly
    // like the Sessions sidebar team labels.
    this._order = {revision: 0, sessions: {}, teams: []};
    this._orderBase = {};
    this._teamBase = [];
    this._orderSaving = false;
    this._orderLoaded = false;
    // JAG-2.3: the team currently scoping the board ("ALL", a team id, "__none__").
    // groupsOf needs it to keep the SELECTED team visible even when it is empty.
    this.scope = "ALL";
    this._seen = new Set(); this.focusSid = null;
    // 2026-12-17 (operator): Ctrl/Cmd+click multi-select — a Set of session ids,
    // toggled without moving the focusAgent selection. render() re-adds .msel from
    // this set on every poll so the highlight survives a rebuild.
    this.checked = new Set();
    // 2026-12-17 (operator): touch has no Ctrl and no right-click — the Select toggle
    // puts the table in tap-to-toggle mode over the SAME this.checked set. Off by
    // default, so desktop Ctrl+click and right-click are unchanged.
    this.selMode = false;
    // f853eef9ef04: set by OrbitApp — a row drop switches the shared sort to "manual".
    this.onManualOrder = null;
    // projmenu-groupsort: set by OrbitApp — a header drop switches the shared group sort.
    this.onManualGroupOrder = null;
    // JAG-2.9: set by OrbitApp — mirrors a row selection into the org chart node.
    this.onHighlight = null; }
  /* projmenu-groupsort: the metric object the shared group comparator reads —
     same shape the rail builds for its team/project headers, no second spec. */
  _gmetric(g){
    let recent = 0, count = 0;
    (g.ms || []).forEach(a => { count++;
      const u = Number(a.updated) || 0; if (u > recent) recent = u; });
    return {name: g.name || g.id, recent, count};
  }
  teamById(id){ return (this.teams || []).find(t => t.id === id); }
  render(tree, models, running, teams, roster, pool){
    if (tree) this.agents = tree.agents || [];
    if (roster) this.roster = roster;
    // JAG-2.4: `pool` = EVERY session (designated agents + plain sessions), the list
    // the assign picker offers. `roster` stays designated-only because a reports-to
    // edge needs a real agent id.
    if (pool) this.pool = pool;
    if (models && models.length) this.models = models;
    if (running) this.running = running;
    if (teams) this.teams = teams;
    // JAG-2.4: report what is really there — agents AND the sessions that are not
    // designated yet (they are listed, exactly like in the Sessions page).
    const nAg = this.agents.filter(a => a.id).length;
    const nSes = this.agents.length - nAg;
    $("agCount").textContent = nSes ? (nAg + " agents · " + nSes + " sessions")
                                    : (nAg + " agents");
    // JAG-2.1: ONE list — the editable table grouped by team (collapsible header rows).
    // ec021d5524a9: each group's rows follow the SHARED sidebar order (same store the
    // Sessions page writes), falling back to the current sort for newcomers —
    // the identical rule webui/index.html applies via DragSort.orderByIds.
    const groups = this.groupsOf(this._sorted(this.agents));
    this._groupIds = groups.map(g => g.id);
    this._paintToggle();   // 11eb9c7b0bfe: the fold glyph follows the real groups
    this._ensureOrder();
    // f853eef9ef04: the stored drag order is the "manual" SORT MODE, never a silent override —
    // under any other key the rank list is empty so the chosen sort reaches every row
    // (the bug: a group dragged once kept its old order and looked unsorted).
    const manual = this.sort === "manual";
    if (window.DragSort) groups.forEach(g => {
      g.ms = DragSort.orderByIds(g.ms || [], manual ? ((this._order.sessions || {})[g.id] || []) : [],
        a => a.session, null, null);
    });
    // f3f81935554b: the groups THEMSELVES follow the shared team order (same store
    // the Sessions sidebar team labels write) — "__none__" and stray buckets
    // are not teams, so they keep their relative place after ranked teams.
    // projmenu-groupsort: the upper level sorts through the SHARED group comparator
    // (FilterSort.groupCmp) — team name / latest member update / member rows — the
    // same spec the Sessions rail reads for its team AND project headers. Manual
    // keeps the stored drag order (today's behaviour); any other key reorders the
    // headers while the drag still wins the moment the operator grabs one.
    if (window.DragSort) {
      const _gm = (this.gsort || "manual") === "manual";
      const _gc = window.FilterSort ? FilterSort.groupCmp(this.gsort || "manual", this.gdir || "asc") : null;
      const ordered = DragSort.orderByIds(groups, _gm ? (this._order.teams || []) : [],
        g => g.id,
        (_gm || !_gc) ? null : ((a, b) => _gc(this._gmetric(a), this._gmetric(b))),
        null);
      groups.length = 0;
      ordered.forEach(g => groups.push(g));
    }
    this._orderBase = {};
    groups.forEach(g => { this._orderBase[g.id] = (g.ms || []).map(a => a.session); });
    this._teamBase = groups.map(g => g.id);
    // JAG-424e: team groups start COLLAPSED — the board opens as tidy header rows. A
    // group seen for the first time is also collapsed; an expand sticks until toggled back.
    groups.forEach(g => { if (!this._seen.has(g.id)) { this._seen.add(g.id); this.closed.add(g.id); } });
    const body = $("agBody");
    // JAG-295-fix: this table is rebuilt by the 5s auto-poll. Rebuilding while the
    // user is mid-edit (a focused text field) or has unsaved text in the ROLE.md
    // editor would wipe their input every 5 seconds. Defer the rebuild until the
    // next poll (after blur/save); counts above still update.
    const ae = document.activeElement;
    // JAG-329: a native <SELECT> (the MODEL / REPORTS-TO dropdown) is a form control
    // too. An OPEN dropdown has that select as activeElement, and rebuilding the table
    // mid-selection CLOSED it ("the model tab disappears after a timer even while it is
    // open for selection"). Guard every form control, not just text fields.
    const editing = ae && body.contains(ae)
      && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA" || ae.tagName === "SELECT");
    const roleTA = body.querySelector("textarea[data-p='role']");
    const roleDirty = !!(roleTA && this.openText != null && roleTA.value !== this.openText);
    // ec021d5524a9: a poll rebuild mid-drag would wipe the dragged row out from under
    // the pointer (the engine marks it .dragging) — defer like an edit.
    // 2026-12-11: a ROLE.md ✨ draft in flight is the SAME hazard — the rebuild
    // replaces the textarea the reply is about to fill, so the draft vanished.
    if (editing || roleDirty || this._genBusy || body.querySelector(".dragging")) return;
    // Preserve scroll: a poll rebuild recreates the ROLE.md textarea, resetting
    // its internal scrollTop (and the panel scroll) to 0 — the reported reset.
    const _prevTA = body.querySelector("textarea[data-p='role']");
    const _prevScroll = _prevTA ? {top: _prevTA.scrollTop, selStart: _prevTA.selectionStart, selEnd: _prevTA.selectionEnd} : null;
    const _wrap = $("agTableWrap");
    const _wrapScroll = _wrap ? _wrap.scrollTop : 0;
    body.innerHTML = groups.length
      ? groups.map(g => this.groupHtml(g)).join("")
      : '<tr><td colspan="4" class="empty">no agents — create one with ＋ above.</td></tr>';
    this.bind();
    // JAG-2.4: these two selects hand an id to the JOBS layer, so they only ever list
    // DESIGNATED agents — a plain session has no A-id to schedule yet.
    const withId = this.agents.filter(a => a.id);
    fillSelect($("jobTo"), withId, "assign to…");
    if ($("rtAgent")) fillSelect($("rtAgent"), withId, "agent…");
    this._applyFocus();
    this._fitModelCol();
    if (_wrap && _wrapScroll) _wrap.scrollTop = _wrapScroll;
    if (_prevScroll) {
      const _ta = body.querySelector("textarea[data-p='role']");
      if (_ta) { _ta.scrollTop = _prevScroll.top;
        try { if (_prevScroll.selStart != null) _ta.setSelectionRange(_prevScroll.selStart, _prevScroll.selEnd); } catch (_) {} }
    }
  }
  /* JAG-451: highlight the agent picked elsewhere (e.g. the org chart).
     5bbfde468f54: selection NEVER moves a camera by default — scroll=true is ONLY for
     explicit navigation (the Sessions rail "focus agent" menu). Every poll
     re-render calls _applyFocus, so the scroll is one-shot (_scrollNext). */
  focusAgent(sid, scroll){
    if (!sid) return;
    const sc = (scroll === true);
    const a = this.agents.find(x => x.session === sid);
    if (a){
      const ids = (a.teams && a.teams.length) ? a.teams : ["__none__"];
      ids.forEach(id => this.closed.delete(id));   // reveal its (collapsed) team group
    }
    this.focusSid = sid;
    this._scrollNext = sc;
    this.render();
    if (this.onHighlight) this.onHighlight(sid, sc);   // JAG-2.9: same node stays selected
  }
  _applyFocus(){
    const sid = this.focusSid; if (!sid) return;
    const body = $("agBody"); if (!body) return;
    let tr = null;
    body.querySelectorAll("tr[data-sid]").forEach(r => { if (r.getAttribute("data-sid") === sid) tr = r; });
    if (!tr) return;
    tr.classList.add("rowsel");
    if (!this._scrollNext) return;   // 5bbfde468f54: highlight always, scroll only when asked
    this._scrollNext = false;
    try { tr.scrollIntoView({block: "center", behavior: "smooth"}); }
    catch (e) { try { tr.scrollIntoView(); } catch (e2) {} }
  }
  /* ac54eb79e627 (operator: "the LLM model shall not overlap the agent name … the prefix
     openrouter can disappear in case of need, squeeze just the initial model name"):
     the NAME is never the one that pays. The model column may take only what is left
     after a readable name, and its LABEL degrades in steps as room shrinks:
       0  the whole ref          openrouter:z-ai/glm-5.3-flash
       1  without the provider   z-ai/glm-5.3-flash
       2  the model name only    glm-5.3-flash
       3  the same, ellipsized by CSS (when even 2 does not fit)
     The full ref is kept in the cell's tooltip and in `data-m`, so nothing is lost. */
  _modelLabel(ref, level){
    const r = String(ref || "default");
    const noProv = r.replace(/^[a-z0-9_-]+:/i, "");
    const last = noProv.split("/").slice(-1)[0] || noProv;
    return level <= 0 ? r : (level === 1 ? noProv : last);
  }
  _fitModelCol(){
    const tbl = document.querySelector("#agTableWrap table.at");
    const col = tbl && tbl.querySelector("col.c-model");
    const first = tbl && tbl.querySelector("td.mcell .cv");
    if (!tbl || !col || !first) return;
    const wrap = tbl.parentElement;
    const avail = (wrap ? wrap.clientWidth : tbl.clientWidth) || 0;
    const cells = [...tbl.querySelectorAll("td.mcell .cv")];
    if (!avail || !cells.length) return;
    const cs = getComputedStyle(first);
    const ctx = this._mctx || (this._mctx = document.createElement("canvas").getContext("2d"));
    if (!ctx) return;
    ctx.font = cs.fontStyle + " " + cs.fontWeight + " " + cs.fontSize + " " + cs.fontFamily;
    const PAD = 14;        // the value button + the cell padding
    const ID_W = 58;       // the A-id gutter (col.c-id)
    const ACT_W = 26;      // the ⋮ column (col.c-act)
    const MIN_NAME = 110;  // the agent name never goes below a readable width
    const room = Math.max(56, avail - ID_W - ACT_W - MIN_NAME);
    const widest = (lvl) => cells.reduce((m, el) =>
      Math.max(m, ctx.measureText(this._modelLabel(el.getAttribute("data-m"), lvl)).width), 0);
    let level = 3, w = room;
    for (let l = 0; l <= 2; l++){
      const need = widest(l) + PAD;
      if (need <= room){ level = l; w = Math.ceil(need); break; }
    }
    col.style.width = Math.min(w, room) + "px";
    cells.forEach(el => {
      const t = this._modelLabel(el.getAttribute("data-m"), Math.min(level, 2));
      if (el.textContent !== t) el.textContent = t;
    });
  }
  row(a, grp){
    const hid = (grp != null && this.closed.has(grp)) ? ' hidden' : '';
    // 64dc10710223: the values are READ here; the editors live in the popover (`openAgentEditor`).
    // a2214b96efd4 (operator: "the llm model shall be all visible if there is space and
    // squeeze only if stretched"): show the WHOLE ref. `_fitModelCol` sizes the
    // column to it and the cell ellipsizes only when the panel runs out of room.
    const modelLabel = a.model ? String(a.model) : "default";
    const repLabel = a.reports_to ? ("\u21b3 " + a.reports_to) : "\u21b3 \u2014";
    // JAG-2.4: a plain session has no agent id yet — show a dash that says so.
    // JAG-2.9: the id is a button: clicking it selects the agent (row + org node).
    // RH-20: every session IS an agent (stores.ensure_agent), so the roster carries
    // its `A<n>` even when the record is only an identity (kind="session") and the
    // org chart therefore excludes it. Showing "—" for a session that HAS a number
    // was the deck's own blind spot: `tree()` filters identity records out, and the
    // row threw away `sessions[].agent`. The dash now means "no id at all".
    const aid = a.id || a.agent || null;
    const idCell = aid
      ? '<button class="aidbtn" data-org="1" title="' + (a.id
          ? "select this agent in the table and the organigram"
          : "the session's own agent id — it is not part of the org chart until you give it a name and a team") +
        '">' + esc(aid) + '</button>'
      : '<span class="muted" data-org="1" style="cursor:pointer" title="no agent record for this session">—</span>';
    const open = this.open === a.session;
    const run = this.running.has(a.session) ? '<span class="dotr" title="running"></span>' : "";
    // JAG-2.8: a VOID prompt (no ROLE.md) is a real state, not a cosmetic one — such
    // an agent runs on the bare system prompt. Say so on the button itself.
    const voidP = (a.prompt_chars === 0);
    const roleText = open ? esc(this.openText == null ? "" : this.openText) : "";
    const brief = open ? '<tr class="brief" data-grp="' + esc(grp) + '"' + hid + '><td></td><td colspan="3">' +
      (voidP ? '<div class="small warnbox">This prompt is <b>EMPTY</b> — the agent runs on the bare ' +
        'system prompt with no role of its own. Write two or three lines and save.</div>' : "") +
      '<div class="small muted">Prompt — the role and a few behaviour notes for this session. It is the SAME <b>ROLE.md</b> you edit in the Sessions tab (Inspector &sect; Role): it is merged into the system prompt, never replaces it.</div>' +
      /* 2026-12-31: the trigger's OWN home — the row's expanded body. Hover (desktop)
         and this line (tap/click, every width) are the only places it is drawn; the
         row itself no longer pays for it. */
      (a.trigger ? '<div class="small muted atrig-full">\u21B3 call when: ' + esc(a.trigger) + '</div>' : "") +
      '<textarea class="inp" name="agent-prompt" aria-label="agent prompt (ROLE.md)" data-p="role" placeholder="Role: API designer&#10;- answer only with the endpoint list and JSON schema">' + roleText + '</textarea>' +
      '<div class="row" style="margin-top:6px;gap:6px"><button class="btn primary" data-save="' + esc(a.session) + '">save prompt</button>' +
      '<button class="btn ghost" data-genrole="' + esc(a.session) + '" title="draft this ROLE.md with AI — the harness knows this agent\u2019s name, team, model and reporting line">✨ generate</button>' +
      '<button class="btn ghost" data-restore="' + esc(a.session) + '" title="reset this ROLE.md to the default body the repo ships for this session">↺ restore default</button>' +
      '<span class="small muted" data-genrole-st=""></span>' +
      '<button class="btn ghost" data-close="1">close</button></div></td></tr>' : "";
    // b393ef4ac309: the row's three actions (open / clear / release) live in ONE ⋮ menu
    // (`openAgentMenu`) instead of three 22px buttons on every row.
    // I-9: provenance for a prompt an AUTOMATION wrote. Without it a ROLE.md
    // Architect produced is indistinguishable from one the operator typed.
    const w = (aid && this.written) ? this.written[aid] : null;
    let when = "";
    if (w){ try { when = new Date((w.at || 0) * 1000).toLocaleString(); } catch (_) { when = ""; } }
    const aiBadge = w
      ? '<span class="aibadge" title="ROLE.md written by Architect (section: ' +
        esc(w.section || "?") + ", " + esc(when) + ")" + (w.chars ? ", " + w.chars + " chars" : "") +
        ' — run ' + esc(String(w.run_id || "").slice(0, 40)) + '">\u2726</span>'
      : '';
    // a2214b96efd4: an EMPTY ROLE.md stays visible as a tiny mark on the row's SECOND line
    // (vertical space that was already there) instead of a red pill in a column.
    const voidMark = voidP ? '<span class="req" title="EMPTY ROLE.md - this agent runs on the bare system prompt">*</span>' : '';
    // 2026-11-16 (operator): the boss sees each subordinate's context saturation here,
    // next to the role and the reporting line — no number means "never ran" (no 0%).
    const _ctxN = (a.ctx_pct == null) ? null : Number(a.ctx_pct);
    const ctxChip = (_ctxN == null || !isFinite(_ctxN)) ? ''
      : '<span class="actx' + (_ctxN >= 70 ? ' hot' : '') + '" title="context: '
        + _ctxN + '% of the budget">ctx ' + Math.round(_ctxN) + '%</span>';
    /* 2026-12-31 (operator, phone screenshot: the agents table is bloated by each
       row's "Call X when …" line): the trigger is NOT row content any more. On the
       row it lives in the `title` only (hover, desktop); its full text is drawn in
       the row's OWN expanded body (tap/click, every width), so the row stays one
       compact name line and no information is lost. */
    const trigTitle = a.trigger ? ' title="' + esc("call when: " + a.trigger) + '"' : "";
    return '<tr data-sid="' + esc(a.session) + '" data-grp="' + esc(grp) + '"' + (this.checked.has(a.session) ? ' class="msel"' : '') + hid + trigTitle + '>' +
      '<td class="aid"><span class="aidbox"><span class="rowgrip" title="drag to reorder this agent">⋮⋮</span>' + idCell + run + '</span></td>' +
      '<td class="acell">' +
        '<button type="button" class="linklike" data-aedit="name" data-sid="' + esc(a.session) + '" title="edit name and role" aria-label="edit name and role"><span class="aname">' + esc(a.name || "\u2014") + '</span></button>' +
        '<span class="asub">' + aiBadge + voidMark + ctxChip +
          // 2026-12-16 (operator: "why agents have ROLE void if not true you have a
          // role and why for some i cannot expand"): the cell used to be an INERT
          // span when agents.json carried no short `role` label (every
          // kind="session" agent), while ROLE.md still existed — so the row could
          // not open its prompt panel at all. It is ALWAYS the same button now;
          // an empty label shows "—" but still opens the ROLE.md editor.
            '<button type="button" class="linklike arole" data-aprompt="' + esc(a.session) + '" title="edit the agent\u2019s prompt (ROLE.md)" aria-label="edit prompt for ' + esc(a.name || a.session) + '">' + esc(a.role || "\u2014") + '</button>' +
          '<button type="button" class="linklike rep" data-aedit="reports_to" data-sid="' + esc(a.session) + '" title="reports to ' + esc(a.reports_to || "nobody") + '" aria-label="edit reports to">' + esc(repLabel) + '</button></span>' +
      '</td>' +
      '<td class="mcell"><button class="btn ghost mini cbtn' + (a.model ? '' : ' empty') + '" data-aedit="model" data-sid="' + esc(a.session) + '" title="model: ' + esc(a.model || "router default") + '" aria-label="edit model"><span class="cv" data-m="' + esc(a.model || "default") + '">' + esc(modelLabel) + '</span></button></td>' +
      '<td class="c-act"><button class="btn ghost mini dots" data-amore="' + esc(a.session) + '" data-aid="' + esc(aid || "") + '"' +
      ' aria-haspopup="menu" aria-label="agent actions for ' + esc(aid || "this session") + '"' +
      ' title="agent actions for ' + esc(aid || "this session") + '">⋮</button></td></tr>' + brief;
  }
  /* 64dc10710223: ONE editor per compact cell — same `POST /api/agents` the inline controls
     used, so nothing moved in the backend; only the door got smaller. */
  openAgentEditor(ev, a, kind){
    const sid = a.session;
    let form = "";
    if (kind === "model"){
      /* Shared model picker: SAME .model-menu surface as the chat picker
         (app.css #modelMenu) — search, grouped list, active highlight — so
         the agent model door looks identical to the chat box. The list is
         built from this.models (already loaded); picking commits at once. */
      const curRef = a.model || "";
      const itemHtml = (m, active) => '<div class="mi' + (active ? " active" : "") + '" data-mref="' + esc(m.ref) + '" title="' + esc(m.ref) + '">' +
        '<span>' + (active ? "\u25cf" : "\u25cb") + '</span>' +
        '<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(m.label || m.ref) + '</span></div>';
      const defaultItem = '<div class="mi' + (!curRef ? " active" : "") + '" data-mref="" title="router default"><span>' + (!curRef ? "\u25cf" : "\u25cb") + '</span><span style="flex:1">router default</span></div>';
      const listHtml = (q) => {
        const query = String(q || "").toLowerCase();
        const hits = (this.models || []).filter(m => !query || String(m.ref).toLowerCase().includes(query) || String(m.label || "").toLowerCase().includes(query));
        return defaultItem + (hits.length ? hits.map(m => itemHtml(m, m.ref === curRef)).join("") : '<div class="mi">no model</div>');
      };
      form = '<form onsubmit="return false" style="display:flex;flex-direction:column;gap:6px;padding:4px 2px;min-width:280px;white-space:normal">' +
        '<span class="lbl" style="padding:0">model</span>' +
        '<div class="model-menu" data-aedit-f="model" data-mcur="' + esc(curRef) + '" style="max-height:300px;overflow:auto;border:1px solid var(--line2);border-radius:8px;background:var(--panel2);padding:4px">' +
        '<input class="inp" data-msearch placeholder="search models\u2026" style="width:calc(100% - 16px);margin:2px 8px 6px;padding:6px 8px;font-size:12px" aria-label="search models">' +
        '<div data-mlist>' + listHtml("") + '</div></div></form>';
    } else if (kind === "reports_to"){
      const roster = (this.roster && this.roster.length) ? this.roster : this.agents;
      const ropts = '<option value="">\u2014 none \u2014</option>' +
        roster.filter(x => x.id && x.id !== a.id).map(x => '<option value="' + esc(x.id) + '"' + (a.reports_to === x.id ? " selected" : "") + '>' + esc(x.name || x.id) + ' \u00b7 ' + esc(x.id) + '</option>').join("");
      /* 2026-11-28 (operator): picking the manager auto-saves — no save button, which
         was unreachable because selecting an agent closed the popover. */
      form = '<form onsubmit="return false" style="display:flex;flex-direction:column;gap:6px;padding:4px 2px;min-width:250px;white-space:normal">' +
        '<span class="lbl" style="padding:0">reports to</span>' +
        '<select class="inp" data-aedit-f="reports_to">' + ropts + '</select></form>';
    } else {
      form = '<form onsubmit="return false" style="display:flex;flex-direction:column;gap:5px;padding:4px 2px;min-width:340px;white-space:normal">' +
        '<span class="lbl" style="padding:0">name</span>' +
        '<input class="inp" data-aedit-f="name" value="' + esc(a.name || "") + '" aria-label="agent name">' +
        // 2026-12-16 (operator: "why agents have ROLE void if not true you have a role"):
        // this box is the SHORT label of the org table, NOT the agent's prompt — a
        // session agent has no label at all while its ROLE.md is full of text, so an
        // empty box read as "this agent has no role". Say what it is and give the door.
        '<span class="lbl" style="padding:0" title="one-line label shown in the org table">role label</span>' +
        // 2026-12-10 (operator: the prompt boxes are tiny single-line inputs — a
        // long prompt needs a text editor): role and when-to-call are resizable
        // multi-line editors, not fixed one-line inputs. `commit` and the ✨
        // draft both use `.value`, so they work unchanged on textareas.
        '<textarea class="inp" data-aedit-f="role" rows="3" placeholder="a short label for the org table (the full prompt lives in ROLE.md)" aria-label="agent role label" style="font:inherit;line-height:1.4;resize:vertical;min-height:52px">' + esc(a.role || "") + '</textarea>' +
        '<button class="btn ghost mini" type="button" data-aedit-openrole title="open the agent\u2019s ROLE.md — the real prompt merged into the system prompt">\u270E open ROLE.md' +
          ((a.prompt_chars === 0) ? ' \u2731 empty' : '') + '</button>' +
        // 2026-12-06: the WHEN-TO-CALL line (the delegation router the manager
        // reads in its org chart) — with its own ✨ (surface `agent.trigger`).
        '<span class="lbl" style="padding:0" title="one sentence — the scenarios a manager should delegate to this agent">when to call</span>' +
        '<div style="display:flex;gap:5px;align-items:flex-start">' +
        '<textarea class="inp" data-aedit-f="trigger" rows="3" placeholder="Use for …" aria-label="when to call this agent" style="flex:1;font:inherit;line-height:1.4;resize:vertical;min-height:52px">' + esc(a.trigger || "") + '</textarea>' +
        '<button class="btn ghost mini" data-aedit-gentrig type="button" title="draft the when-to-call line with AI — it reads this agent\u2019s name, role and ROLE.md">✨</button></div>' +
        '<div style="display:flex;justify-content:flex-end;margin-top:4px"><button class="btn primary" data-aedit-save type="button">save</button></div></form>';
    }
    const m = openPopover(ev, form, {w: 380, h: kind === "name" ? 340 : 150});
    // ✨ drafts the trigger INTO the field; the operator still presses save.
    const genT = m.querySelector('[data-aedit-gentrig]');
    if (genT) genT.onclick = async () => {
      const inp = m.querySelector('[data-aedit-f="trigger"]');
      genT.disabled = true; genT.classList.add("gen-busy"); genT.setAttribute("aria-busy", "true");
      let r = {};
      try { r = await this.api.post("/api/generate", { surface: "agent.trigger", session: sid,
                                                       context: { agent: sid } }); }
      catch (e){ r = { error: String(e) }; }
      genT.disabled = false; genT.classList.remove("gen-busy"); genT.removeAttribute("aria-busy");
      if (!r || !r.ok){ toast("AI draft failed — " + ((r && r.error) || "unknown error"), "err"); return; }
      if (inp) inp.value = String(r.text || "").trim();
    };
    const commit = () => {
      const patch = {};
      m.querySelectorAll('[data-aedit-f]').forEach(el => {
        if (el.dataset.aeditF === "model" && el.classList && el.classList.contains("model-menu")) {
          patch.model = el.getAttribute("data-mcur") || "";
        } else {
          patch[el.dataset.aeditF] = (el.value || "").trim();
        }
      });
      closePopover();
      this.save(sid, patch);
    };
    // Shared model list: filter on search, pick commits immediately (same
    // auto-commit as the old native select, same graphics as the chat menu).
    const _mm = m.querySelector(".model-menu[data-aedit-f='model']");
    if (_mm) {
      const _search = _mm.querySelector("[data-msearch]");
      const _list = _mm.querySelector("[data-mlist]");
      const _cur = _mm.getAttribute("data-mcur") || "";
      const _items = () => [..._list.querySelectorAll(".mi[data-mref]")];
      const _paint = (q) => {
        const query = String(q || "").toLowerCase();
        const hits = (this.models || []).filter(x => !query || String(x.ref).toLowerCase().includes(query) || String(x.label || "").toLowerCase().includes(query));
        const def = '<div class="mi' + (!_cur ? " active" : "") + '" data-mref="" title="router default"><span>' + (!_cur ? "\u25cf" : "\u25cb") + '</span><span style="flex:1">router default</span></div>';
        const rows = hits.length ? hits.map(x => '<div class="mi' + (x.ref === _cur ? " active" : "") + '" data-mref="' + esc(x.ref) + '" title="' + esc(x.ref) + '"><span>' + (x.ref === _cur ? "\u25cf" : "\u25cb") + '</span><span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(x.label || x.ref) + '</span></div>').join("") : '<div class="mi">no model</div>';
        _list.innerHTML = def + rows;
        _items().forEach(it => { it.onclick = () => { _mm.setAttribute("data-mcur", it.getAttribute("data-mref") || ""); commit(); }; });
      };
      if (_search) _search.oninput = () => _paint(_search.value);
      _items().forEach(it => { it.onclick = () => { _mm.setAttribute("data-mcur", it.getAttribute("data-mref") || ""); commit(); }; });
      if (_search) _search.focus();
    }
    // Single-choice pickers commit on selection; the text editor keeps an explicit save.
    const sel = m.querySelector('select[data-aedit-f]');
    if (sel) sel.onchange = commit;
    const saveBtn = m.querySelector('[data-aedit-save]');
    if (saveBtn) saveBtn.onclick = commit;
    // 2026-12-16: the empty `role` box is a LABEL, not the prompt — this door opens the
    // agent's real ROLE.md through the ONE opener, so "role void" can never read as
    // "this agent has no role" again.
    const openRole = m.querySelector('[data-aedit-openrole]');
    if (openRole) openRole.onclick = () => { closePopover(); this.openPrompt(a); };
  }
  /* a2214b96efd4 (operator: "the edit button shall be placed in the three dot menu inside
     edit prompt"): the ROLE.md editor lives here, and the org chart's own menu calls
     the SAME `openPrompt`, so both doors behave identically. */
  openPrompt(a){
    if (!a) return;
    let row = document.querySelector('#agBody tr[data-sid="' + a.session + '"]');
    if (!row){
      // 2026-12-08 (operator: "edit prompt role in the menu of agents doesnt work"):
      // the table only carries the agents the CURRENT filter kept, so an agent outside the
      // selected team (or hidden by "hide empty") had NO row and this returned in silence.
      // Clear the TWO filters that can hide it (the shared FilterSort panel owns the state)
      // and let the app rebuild; only then admit it is unreachable.
      const app = window.__orbitApp;
      try { if (app && app.fs) app.fs.set({ team: "ALL", hideEmpty: false }); } catch (_) {}
      row = document.querySelector('#agBody tr[data-sid="' + a.session + '"]');
      if (!row){
        try { console.warn("[agents] no row for", a.session, "- not in the rendered table"); } catch (_) {}
        return;
      }
    }
    // JAG-431r4: team groups start COLLAPSED (JAG-424e), so the brief row is hidden
    // and "edit prompt" appeared to do nothing. Expand the group that owns it first.
    // 2026-12-08: the handler is bound to `.grp-toggle` (below), while this clicked the
    // `.grp-h` WRAPPER — a click bubbles UP, never down, so the group never opened and
    // the editor stayed inside `tr[hidden]{display:none}`. Click the control, not its box.
    const grp = row.dataset.grp;
    const head = [...document.querySelectorAll("#agBody tr.grp-head")].find(tr => tr.getAttribute("data-grp") === grp);
    const h = head && head.querySelector(".grp-toggle");
    if (h && row.hidden) h.click();
    // Toggle: clicking the agent name / role again collapses the editor (operator
    // 2026-12-16). togglePrompt already closes when open === sid.
    this.togglePrompt(a.session);
    const again = document.querySelector('#agBody tr[data-sid="' + a.session + '"]');
    if (again){ try { again.scrollIntoView({block: "center"}); } catch (_) {} }
  }
  togglePrompt(sid){
    if (this.open === sid){ this.open = null; this.openText = null; this.render(null, null); return; }
    // JAG-431r4: set openText to null (NOT "") before re-rendering. With "" the
    // render() dirty-guard (roleTA.value !== openText) saw the PREVIOUS agent's
    // still-mounted textarea as dirty, aborted the rebuild, and the async fetch
    // then wrote agent Y's ROLE.md into agent X's row.
    this.open = sid; this.openText = null; this.render(null, null);
    this.api.get("/api/roles?session=" + encodeURIComponent(sid)).then(r => {
      if (this.open !== sid) return;
      // JAG-367: the role loads ASYNC; write it straight into the textarea so the
      // dirty-guard cannot keep the box VOID after the fetch lands.
      this.openText = (r && r.text) || "";
      const ta = $("agBody").querySelector('textarea[data-p="role"]');
      if (ta) ta.value = this.openText;
    });
  }
  /* b393ef4ac309: the row's own menu. Same three actions the buttons did, same endpoints. */
  openAgentMenu(ev, a, aid){
    // 2026-12-17: the right-clicked row is IN the selected set and more than one is
    // selected -> the menu gains a bulk "Assign N selected to team…" item.
    const multi = this.checked.has(a.session) && this.checked.size > 1;
    const box = '<div style="display:flex;flex-direction:column;gap:2px;min-width:190px">' +
      (aid ? '<button type="button" class="btn ghost mi" data-amenu="go">↗ open ' + esc(aid) + '\u2019s session</button>' : '') +
      // 2026-12-02 (operator: "the dot menu in the AGENT panel doesnt allow to go to
      // map"): the SAME gather verbs the org node / constellation / job row carry —
      // one vocabulary, so the row menu is never the panel you cannot leave.
      '<button type="button" class="btn ghost mi" data-amenu="org">\u25c6 show in Org chart</button>' +
      '<button type="button" class="btn ghost mi" data-amenu="const">\u25c6 show in Map</button>' +
      '<div class="sep"></div>' +
      '<button type="button" class="btn ghost mi" data-amenu="prompt">\u270E edit prompt (ROLE.md)' +
        ((a.prompt_chars === 0) ? ' \u2731' : '') + '</button>' +
      '<button type="button" class="btn ghost mi" data-amenu="teams">⊞ teams…</button>' +
      (multi ? '<button type="button" class="btn ghost mi" data-amenu="assignsel">⊞ Assign ' + this.checked.size + ' selected to team…</button>' : '') +
      '<button type="button" class="btn ghost mi" data-amenu="clear">↺ clear chat + tasks</button>' +
      '<button type="button" class="btn ghost mi" data-amenu="del">× release agent</button></div>';
    const m = openPopover(ev, box, {w: 232, h: 250});
    // a2214b96efd4 (operator: "the edit button shall be placed in the three dot menu inside
    // edit prompt"): the ROLE.md editor is this item — the row has no pencil cell.
    // 2026-12-16 (operator: "for some i cannot expand the underneath panel"):
    // `togglePrompt` alone never expanded a COLLAPSED team group, so the editor
    // landed inside `tr[hidden]` and looked dead for every agent in a closed
    // group (the same reason openPrompt expands the group first). Same door.
    m.querySelector('[data-amenu="prompt"]').onclick = () => { closePopover(); this.openPrompt(a); };
    const go = m.querySelector('[data-amenu="go"]');
    if (go) go.onclick = () => { closePopover(); if (this.onOpenAgent) this.onOpenAgent(aid); };
    // the two "show in" verbs are wired by the app (it owns the panel switch), so the
    // table stays a pure view and there is ONE navigation path (gatherMenu's).
    const org = m.querySelector('[data-amenu="org"]');
    if (org) org.onclick = () => { closePopover(); if (this.onShowOrg) this.onShowOrg(a); };
    const cst = m.querySelector('[data-amenu="const"]');
    if (cst) cst.onclick = () => { closePopover(); if (this.onShowConst) this.onShowConst(a); };
    // 9063761dd8c2: the Teams picker that used to be its own column lives here now.
    m.querySelector('[data-amenu="teams"]').onclick = () => { closePopover(); this.openTeamPicker(ev, a); };
    // 2026-12-17: multi-select bulk assign — one team picker, one loop over the
    // SAME setTeamMembership (no second endpoint, no duplicated membership logic).
    if (multi){
      m.querySelector('[data-amenu="assignsel"]').onclick = () => { closePopover(); this.openMultiTeamPicker(ev); };
    }
    m.querySelector('[data-amenu="clear"]').onclick = async () => {
      closePopover();
      if (!(await uiConfirm("Clear this session?",
        "It wipes the chat history and task list (the agent + its role stay).",
        {okLabel: "clear"}))) return;
      const r = await this.api.post("/api/sessions/" + encodeURIComponent(a.session) + "/clear", {});
      if (!r || r.ok === false){ toast((r && r.error) || "clear failed", "err"); return; }
      if (this.onChanged) this.onChanged();
    };
    m.querySelector('[data-amenu="del"]').onclick = async () => {
      closePopover();
      if (!(await uiConfirm("Release this agent?",
        "The session stays but loses the agent badge.", {okLabel: "release"}))) return;
      const r = await this.api.del("/api/agents/" + encodeURIComponent(a.session));
      if (!r || !r.ok){ toast((r && r.error) || "release refused", "err"); return; }
      if (this.onChanged) this.onChanged();
    };
  }
  bind(){
    // a2214b96efd4: the Model column re-fits whenever the panel changes width (window resize
    // or a splitter drag) — one observer, created once.
    if (window.ResizeObserver && !this._mcolRO){
      const wrap = $("agTableWrap");
      if (wrap){ this._mcolRO = new ResizeObserver(() => this._fitModelCol()); this._mcolRO.observe(wrap); }
    }
    const body = $("agBody");
    this._bindRowDrag(body);
    // 2026-12-17 (operator): touch long-press on a row toggles the same multi-select
    // membership. The handler lives on each rebuilt row (bind() runs after render()).
    body.querySelectorAll("tr[data-sid]").forEach(tr => this._bindLongPress(tr));
    // 2026-12-17 (operator): SELECT MODE — one capture-phase listener on #agBody itself
    // (never replaced by the 5s poll, so it is bound ONCE). A row is mostly buttons
    // (name, role, model, ⋮), so a plain click guard would never reach the row: in
    // select mode the WHOLE row is the tap target and the button's own action is
    // suppressed for that tap.
    if (!body._selModeBound){
      body._selModeBound = true;
      body.addEventListener("click", (ev) => {
        if (!this.selMode) return;
        const tr = ev.target.closest && ev.target.closest("tr[data-sid]");
        if (!tr) return;
        if (ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable]")) return;
        // the \u22ee stays a menu door in select mode \u2014 it is the only way to reach
        // "Assign N selected to team\u2026" on a touch screen.
        if (ev.target.closest && ev.target.closest("[data-amore]")) return;
        ev.preventDefault(); ev.stopPropagation();
        this._toggleChecked(tr.dataset.sid, tr);
      }, true);
    }
    // JAG-484 (agents table): the row's own session button — same shared opener
    // the jobs list uses. Stop the row click so it selects nothing else.
    body.querySelectorAll("[data-amore]").forEach(b => { b.onclick = (ev) => {
      ev.stopPropagation();
      const a = this.agents.find(x => x.session === b.dataset.amore);
      if (a) this.openAgentMenu(ev, a, b.dataset.aid || "");
    }; });
    // 2026-11-16 (operator): right-click on a row opens the SAME row menu, at the
    // pointer — the table had one gesture (the ⋮) and every other list has two.
    body.querySelectorAll("tr[data-sid]").forEach(tr => {
      tr.oncontextmenu = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, [contenteditable], a, button")) return;
        ev.preventDefault();
        const a = this.agents.find(x => x.session === tr.dataset.sid);
        if (!a) return;
        const aidEl = tr.querySelector("[data-org]");
        this.openAgentMenu(ev, a, (aidEl && aidEl.textContent) || "");
      };
    });
    // 2026-12-02 (operator: "still selecting sessions, AGENT panel"): clicking the row
    // itself selects — before this only the narrow A-id cell did, so most clicks felt
    // dead. Interactive cells (model select, ⋮, drag grip) keep their own click.
    body.querySelectorAll("tr[data-sid]").forEach(tr => {
      tr.onclick = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable], a, button")) return;
        if (window.DragSort && DragSort.consumeClick(ev)) return;
        const sid = tr.dataset.sid;
        // 2026-12-17: Ctrl/Cmd+click toggles MULTI-select membership only — it never
        // moves the focusAgent selection. The class flips in place; render() re-adds
        // it from this.checked on every poll so the highlight survives a rebuild.
        if (ev.ctrlKey || ev.metaKey){
          this._toggleChecked(sid, tr);
          return;
        }
        this.focusAgent(sid, true);
      };
    });
    // JAG-2.9: the A-id is the row's handle — click it to select this agent in BOTH
    // the table (persistent .rowsel) and the org chart node (.sel, survives polling).
    // 5bbfde468f54: select ONLY — neither camera moves (scroll defaults to false).
    body.querySelectorAll("tr[data-sid] td.aid [data-org]").forEach(el => { el.onclick = (ev) => {
      if (window.DragSort && DragSort.consumeClick(ev)) return;
      ev.stopPropagation();
      const tr = el.closest("tr");
      // 09c53a1285a2: scroll=true — the row centers AND the org node scrolls into view,
      // so the click visibly lands in both panels instead of highlighting a node
      // that stays off-screen (5bbfde468f54 no-travel default kept for polls/bridges).
      if (tr) this.focusAgent(tr.dataset.sid, true);
    }; });
    // JAG-2.1: collapsible group header rows inside the SAME table.
    body.querySelectorAll("tr.grp-head .grp-toggle").forEach(h => {
      const toggleGroup = (ev) => {
        // f3f81935554b: a header drag ends here too — swallow its tail click.
        if (ev && window.DragSort && DragSort.consumeClick(ev)) return;
        const id = h.closest("tr.grp-head").getAttribute("data-grp");
        if (this.closed.has(id)) this.closed.delete(id); else this.closed.add(id);
        this._applyGroupState(id);
      };
      h.onclick = toggleGroup;
      // JAG-2.8: Enter/Space do the same thing — the header is reachable by Tab.
      h.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " "){ e.preventDefault(); toggleGroup(); }
      };
    });
    // JAG-482: the team kebab must NOT toggle the group — stop the header click.
    body.querySelectorAll("[data-tmbulk]").forEach(b => { b.onclick = (ev) => {
      ev.stopPropagation();
      this.openTeamMenu(ev, b.dataset.tmbulk);
    }; });
    // 2026-11-16 (operator): right-click on the team header is the SAME menu, at the
    // pointer — the header had a ⋮ and every other list has two gestures.
    body.querySelectorAll("tr.grp-head").forEach(tr => {
      tr.oncontextmenu = (ev) => {
        if (ev.target.closest && ev.target.closest("input, textarea, a, button")) return;
        ev.preventDefault();
        const id = tr.getAttribute("data-grp");
        if (id) this.openTeamMenu(ev, id);
      };
    });
    // JAG-2.3: the per-team assign picker — same stopPropagation rule (it sits in
    // the group header, which toggles the group on click).
    body.querySelectorAll("[data-tmadd]").forEach(b => { b.onclick = (ev) => {
      ev.stopPropagation();
      this.openAssignPicker(ev, b.dataset.tmadd);
    }; });
    /* 64dc10710223: the table holds no editable form control any more — name, role, model and
       reports-to open in `openAgentEditor`, which commits ONCE on its own save button.
       The JAG-2.6 typing story (a type-ahead keystroke must not write) is structural
       now: browsing the <select> in the popover writes nothing until you press save. */
    // JAG-2.0: the Teams cell opens a checkbox picker (one or more teams per agent).
    // JAG-2.4: addressed by SESSION, so a plain (not yet designated) session works too.
    // 64dc10710223: every compact cell opens its editor (the value stays visible in the row).
    body.querySelectorAll("[data-aedit]").forEach(b => { b.onclick = (ev) => {
      if (window.DragSort && DragSort.consumeClick(ev)) return;
      ev.stopPropagation();
      const a = this.agents.find(x => x.session === b.dataset.sid);
      if (a) this.openAgentEditor(ev, a, b.dataset.aedit);
    }; });
    body.querySelectorAll("[data-tm]").forEach(b => { b.onclick = (ev) => {
      ev.stopPropagation();
      const a = this.agents.find(x => x.session === b.dataset.sid);
      if (a) this.openTeamPicker(ev, a);
    }; });
    // 2026-12-08: the role label is a button too (same door as the ⋮ menu item).
    body.querySelectorAll("[data-aprompt]").forEach(b => { b.onclick = (ev) => {
      if (window.DragSort && DragSort.consumeClick(ev)) return;
      ev.stopPropagation();
      const a = this.agents.find(x => x.session === b.dataset.aprompt);
      if (a) this.openPrompt(a);
    }; });
    body.querySelectorAll("[data-close]").forEach(b => { b.onclick = () => { this.open = null; this.openText = null; this.render(null, null); }; });
    body.querySelectorAll("[data-save]").forEach(b => { b.onclick = async () => {
      const tr = b.closest("tr"), sid = b.dataset.save;
      const text = tr.querySelector('textarea[data-p="role"]').value;
      const r = await this.api.post("/api/roles", {session: sid, text});
      if (!r || !r.ok){ toast((r && r.error) || "save failed", "err"); return; }
      this.open = null; this.openText = null;
      if (this.onChanged) this.onChanged();
    }; });
    // The DEFAULT a repo carries is a real state: a resident session starts from a
    // seed body (`agent/role_seeds.py`), so an operator who edited it away can get
    // that text back without hand-copying it. The restored body lands in the
    // textarea — the operator still sees exactly what will be kept.
    body.querySelectorAll("[data-restore]").forEach(b => { b.onclick = async () => {
      const tr = b.closest("tr"), sid = b.dataset.restore;
      const st = tr.querySelector("[data-genrole-st]");
      b.disabled = true;
      let r = {};
      try { r = await this.api.post("/api/roles/restore", {session: sid}); }
      catch (e){ r = { error: String(e) }; }
      b.disabled = false;
      if (!r || !r.ok){
        // "no seed for this session" is an ANSWER, not a failure to hide.
        genState(st, "warn", (r && r.error) || "restore failed");
        return;
      }
      const got = await this.api.get("/api/roles?session=" + encodeURIComponent(sid));
      const ta = tr.querySelector('textarea[data-p="role"]');
      if (ta && got) ta.value = got.text || "";
      this.openText = (got && got.text) || r.text || null;
      genState(st, "ok", "default restored to ROLE.md (" + (r.bytes || 0) + " bytes)");
      if (this.onChanged) this.onChanged();
    }; });
    // K-5: the ✨ of this agent's ROLE.md. Same server surface as the Sessions tab
    // (`agent.role`) and the same non-destructive contract: it DRAFTS into the
    // textarea, the operator still presses "save prompt".
    body.querySelectorAll("[data-genrole]").forEach(b => { b.onclick = async () => {
      const tr0 = b.closest("tr"), ta0 = tr0 && tr0.querySelector('textarea[data-p="role"]');
      const st0 = tr0 && tr0.querySelector("[data-genrole-st]");
      const sid = b.dataset.genrole;
      // 2026-12-11: hold the poll off for the WHOLE draft — the row must not be
      // rebuilt out from under the reply (see the render guard). Clear it in every
      // exit so a failed draft never freezes the table.
      this._genBusy = sid;
      b.disabled = true; b.classList.add("gen-busy"); b.setAttribute("aria-busy", "true");
      genState(st0, "");
      let r = {};
      try { r = await this.api.post("/api/generate", { surface: "agent.role", session: sid,
                                                        current: ta0 ? ta0.value : "", context: { agent: sid } }); }
      catch (e){ r = { error: String(e) }; }
      this._genBusy = null;
      // Re-resolve the LIVE editor row: a poll (or this handler's own re-render) may
      // have swapped the nodes while the model answered; the draft must land on the one
      // the operator can see, never on a detached textarea. The textarea lives in the
      // `.brief` row — the `data-sid` row carries NO field — so re-query THAT row, not
      // the agent row (doing so once silently skipped the write and left the field
      // looking dead, caught by the live probe).
      const tr = document.querySelector('#agBody tr.brief') || tr0;
      const ta = tr ? tr.querySelector('textarea[data-p="role"]') : ta0;
      const st = tr ? tr.querySelector("[data-genrole-st]") : st0;
      const btn = tr ? tr.querySelector("[data-genrole]") : b;
      if (btn){ btn.disabled = false; btn.classList.remove("gen-busy"); btn.removeAttribute("aria-busy"); }
      if (!r || !r.ok){ genState(st, "warn", "AI draft failed — " + ((r && r.error) || "unknown error")); return; }
      if (ta) ta.value = r.text;
      genState(st, "ok", "AI draft is in the field — press save prompt to keep it");
    }; });
  }
  /* ec021d5524a9: row drag-and-drop runs on the SHARED DragSort engine
     (webui/assets/dragsort.js) — the identical engine, hold time, drop marks
     and click suppression the Sessions sidebar uses. Only the adapters are
     this table's own: rows are tr[data-sid], groups are data-grp, an empty
     group accepts the append drop, order persists to the SAME sidebar-order
     store (kind "session", ids are session ids) so both pages agree. */
  _setOrder(d){
    this._order = {revision: d.revision, sessions: d.sessions || {}, teams: d.teams || []};
  }
  _ensureOrder(){
    if (this._orderLoaded || this._orderSaving) return;
    this._orderLoaded = true;
    this.api.get("/api/sidebar/order").then(d => {
      if (d && typeof d.revision === "number"){
        this._setOrder(d);
        if (this.onChanged) this.onChanged();
      }
    }).catch(() => {});
  }
  async _persistGroupOrder(group, ids){
    if (this._orderSaving) return false;
    // the server only stores team groups (T<n>) and the __none__/__pinned__
    // buckets — a stray/unknown group id reorders locally only, never 400s.
    if (!/^(?:T[1-9][0-9]*|__(?:none|pinned)__)$/.test(group)) return false;
    this._orderSaving = true;
    try {
      const d = await this.api.patch("/api/sidebar/order",
        {kind: "session", group, ids, revision: this._order.revision});
      if (!d) return false;
      if (d.order){
        this._setOrder(d.order);
        if (this.onChanged) this.onChanged();
        return false;
      }
      if (d.error){
        const fresh = await this.api.get("/api/sidebar/order").catch(() => null);
        if (fresh && typeof fresh.revision === "number")
          this._setOrder(fresh);
        if (this.onChanged) this.onChanged();
        return false;
      }
      this._setOrder(d);
      if (this.onChanged) this.onChanged();
      return true;
    } catch (e) {
      const fresh = await this.api.get("/api/sidebar/order").catch(() => null);
      if (fresh && typeof fresh.revision === "number")
        this._setOrder(fresh);
      if (this.onChanged) this.onChanged();
      return false;
    } finally {
      this._orderSaving = false;
    }
  }
  async _persistTeamOrder(ids){
    // f3f81935554b: team moves persist to the SAME kind=team store the Sessions
    // sidebar labels write — one truth, both pages agree.
    if (this._orderSaving) return false;
    this._orderSaving = true;
    try {
      const d = await this.api.patch("/api/sidebar/order",
        {kind: "team", ids, revision: this._order.revision});
      if (!d) return false;
      if (d.order){
        this._setOrder(d.order);
        if (this.onChanged) this.onChanged();
        return false;
      }
      if (d.error){
        const fresh = await this.api.get("/api/sidebar/order").catch(() => null);
        if (fresh && typeof fresh.revision === "number") this._setOrder(fresh);
        if (this.onChanged) this.onChanged();
        return false;
      }
      this._setOrder(d);
      if (this.onChanged) this.onChanged();
      return true;
    } catch (e) {
      const fresh = await this.api.get("/api/sidebar/order").catch(() => null);
      if (fresh && typeof fresh.revision === "number") this._setOrder(fresh);
      if (this.onChanged) this.onChanged();
      return false;
    } finally {
      this._orderSaving = false;
    }
  }
  _bindRowDrag(body){
    if (!window.DragSort || !body) return;
    const table = body.closest("table") || body;
    // f3f81935554b: TEAM headers drag whole groups (Sessions sidebar parity — its
    // .gname label drags the team). Only real teams persist (kind=team);
    // "__none__"/stray buckets reorder locally only, never pollute the store.
    body.querySelectorAll("tr.grp-head").forEach(tr => {
      const handle = tr.querySelector(".grp-h") || tr;
      DragSort.bind(handle, {
        container: table, source: tr, id: tr.getAttribute("data-grp"),
        itemSel: "tr.grp-head", idKey: "grp",
        scrollEl: $("agTableWrap"),
        isSaving: () => this._orderSaving,
        onCommit: ({id: cid, targetId, after}) => {
          const teamsOnly = (arr) => (arr || []).filter(id => !!this.teamById(id));
          const base = teamsOnly(this._teamBase);
          const next = DragSort.moveItem(base, cid, targetId, after);
          // projmenu-groupsort: a header drop IS an upper-level order choice — the
          // shared group sort switches to manual first, like a row drop does for rows.
          if (next.some((x, i) => x !== base[i])) { if (this.onManualGroupOrder) this.onManualGroupOrder(); this._persistTeamOrder(next); }
        }
      });
    });
    body.querySelectorAll("tr[data-sid]").forEach(tr => {
      const handle = tr.querySelector("td.aid") || tr;
      const grp = tr.getAttribute("data-grp") || "__none__";
      DragSort.bind(handle, {
        container: table, source: tr, id: tr.getAttribute("data-sid"), group: grp,
        itemSel: "tr[data-sid]", idKey: "sid",
        grpKey: "grp",
        emptySel: "tr.grp-empty", emptyGrpKey: "grp",
        scrollEl: $("agTableWrap"),
        isSaving: () => this._orderSaving,
        onCommit: ({id: cid, targetId, after}) => {
          const base = this._orderBase[grp] || [];
          const next = DragSort.moveItem(base, cid, targetId, after);
          if (next.some((x, i) => x !== base[i])) {
            // f853eef9ef04: a drop IS an order choice — switch the shared sort to "manual",
            // else the active sort re-places the row on the next poll.
            if (this.onManualOrder) this.onManualOrder();
            this._persistGroupOrder(grp, next);
          }
        }
      });
    });
  }
  /* JAG-2.1: team label used by the "team" sort option. */
  _teamLabel(a){
    const ids = a.teams || [];
    if (!ids.length) return "";
    const t = this.teamById(ids[0]);
    return t ? (t.name || t.id) : ids[0];
  }
  /* JAG-2.1: depth-first reports_to walk, so orchestrators rank before their reports. */
  _orgRank(agents){
    const byId = {}; agents.forEach(a => { byId[a.id] = a; });
    const by = {}; agents.forEach(a => { const p = a.reports_to || ""; (by[p] = by[p] || []).push(a); });
    // JAG-2.8: orchestrators (agents with reports) rank before leaves among siblings
    for (const p of Object.keys(by)) {
      by[p].sort((a, b) => {
        const ha = by[a.id] ? 1 : 0, hb = by[b.id] ? 1 : 0;
        if (ha !== hb) return hb - ha;  // has reports = first
        return (a.n || 0) - (b.n || 0);
      });
    }
    const rank = {}; const seen = {}; let i = 0;
    const walk = a => { if (!a || seen[a.id]) return; seen[a.id] = 1; rank[a.session] = i++; (by[a.id] || []).forEach(walk); };
    (by[""] || []).slice().forEach(walk);
    agents.forEach(a => { if (a.reports_to && !byId[a.reports_to] && !seen[a.id]) walk(a); });
    agents.forEach(a => { if (!seen[a.id]) walk(a); });
    return rank;
  }
  /* JAG-2.1: sort the (already team-scoped) agent list by the chosen criterion. */
  /* f853eef9ef04: the sort keys ARE the shared spec (webui/assets/filtersort.js) — the
     same eight modes the Sessions rail offers. `dir` is applied to every key
     except "leader", which is a fixed org-tree walk. */
  _sorted(agents){
    const list = agents.slice();
    const k = this.sort || "leader";
    const mul = this.dir === "asc" ? 1 : -1;
    const txt = (x, y) => String(x || "").localeCompare(String(y || ""));
    const byN = (a, b) => (a.n || 0) - (b.n || 0);
    if (k === "updated") list.sort((a, b) => ((a.updated || 0) - (b.updated || 0)) * mul || byN(a, b));
    else if (k === "name") list.sort((a, b) => txt(a.name, b.name) * mul);
    else if (k === "role") list.sort((a, b) => txt(a.role, b.role) * mul);
    else if (k === "model") list.sort((a, b) => txt(a.model, b.model) * mul);
    else if (k === "team") list.sort((a, b) => txt(this._teamLabel(a), this._teamLabel(b)) * mul || byN(a, b));
    // ascending = running rows first (the natural direction of "running first")
    else if (k === "running") list.sort((a, b) => ((this.running.has(a.session) ? 0 : 1) - (this.running.has(b.session) ? 0 : 1)) * mul || byN(a, b));
    else if (k === "id") list.sort((a, b) => byN(a, b) * mul);
    else {   // leader | org | default: leadership first (the same order as the Sessions rail)
      const r = this._orgRank(list);
      list.sort((a, b) => {
        const ra = r[a.session], rb = r[b.session];
        const ha = ra === undefined ? 1 : 0, hb = rb === undefined ? 1 : 0;
        if (ha !== hb) return ha - hb;
        if (!ha && ra !== rb) return ra - rb;
        return byN(a, b);
      });
    }
    return list;
  }
  /* JAG-2.1: one collapsible group per team (plus stray teams and "No team").
     JAG-2.3: a team with ZERO agents is still shown when it is the SELECTED scope —
     otherwise creating a team and selecting it rendered an empty table with no way
     to see the team, let alone add anyone to it. Out of scope, an empty team is
     noise and stays hidden. */
  groupsOf(agents){
    const groups = [];
    const scope = this.scope || "ALL";
    // a36188345680 (operator: "se filtro per team mi appaiono altri team … multi teams in
    // AGENTS"): the SCOPE owns the grouping. Every team used to be grouped again
    // over the already-scoped rows, so an agent belonging to two teams was listed
    // under BOTH headers and the other teams came back into a one-team view.
    //   visible(id)  = belongs to the current view  -> the only groups rendered
    //   selected(id) = IS the scope -> the only reason to render an EMPTY group
    const visible = id => scope === "ALL" || scope === id;
    const selected = id => scope === id;
    (this.teams || []).forEach(t => {
      if (!visible(t.id)) return;
      const ms = agents.filter(a => (a.teams || []).includes(t.id));
      if (ms.length || selected(t.id)) groups.push({id: t.id, name: t.name, symbol: t.symbol, ms});
    });
    // agents in a team id the deck does not know about (defensive: never hide them
    // while they are inside the scope).
    const stray = {};
    agents.forEach(a => (a.teams || []).forEach(id => {
      if (!visible(id) || this.teamById(id)) return;
      (stray[id] = stray[id] || []).push(a); }));
    Object.keys(stray).sort().forEach(id => groups.push({id, name: id, symbol: "", ms: stray[id]}));
    const none = agents.filter(a => !(a.teams || []).length);
    if (none.length || scope === "ALL" || scope === "__none__")
      groups.push({id: "__none__", name: "No team", symbol: "", ms: none});
    return groups;
  }
  groupHtml(g){
    const closed = this.closed.has(g.id);
    const hid = closed ? ' hidden' : '';
    // JAG-482: only a REAL team (one the deck knows) gets the bulk kebab;
    // unknown/stray group ids have no team to act on. 8b6ff15dc187: EXCEPT the "No team"
    // bucket — it is a SCOPE, not a team, and it gets the SAME kebab bound to
    // the shared __none__ route (the Sessions rail renders the same menu), so
    // a pile of stray sessions is cleanable in one move.
    const isTeam = !!this.teamById(g.id);
    const hasKebab = isTeam || g.id === "__none__";
    const head = '<tr class="grp-head" data-grp="' + esc(g.id) + '"><td colspan="4">' +
      // JAG-2.8: the header is a real control — groups start COLLAPSED, so without
      // tabindex/Enter a keyboard-only operator could not open a single group.
      // f3f81935554b: the header is ALSO the team drag handle (Sessions sidebar parity —
      // its .t label drags the team). Grip shows it; the engine moves the whole
      // group, the SAME kind=team store both pages share.
      '<div class="grp-h">' +
      // axe (2026-11-07): the toggle no longer CONTAINS the two actions (that was
      // `nested-interactive`), and it carries no aria-label — its own text IS its name,
      // so `label-content-name-mismatch` cannot fire on the glyphs/count.
      '<div class="grp-toggle" tabindex="0" role="button" aria-expanded="' + (closed ? "false" : "true") + '">' +
      '<span class="rowgrip" title="drag to reorder this team">⋮⋮</span>' +
      '<span class="caret">' + (closed ? '▸' : '▾') + '</span>' +
      (g.symbol ? '<span>' + esc(g.symbol) + '</span>' : '') +
      '<span>' + esc(g.name) + '</span><span class="gc">' + (g.ms || []).length + '</span>' +
      '</div>' +
      // JAG-2.3: assign ANY agent to THIS team from the header — before this the only
      // picker lived on an agent row, so an empty team (or a scoped view) had nothing
      // to click: you could not add an agent to a new team at all.
      /* b393ef4ac309: the header's two controls are ICONS now — "assign" and a VERTICAL
         dots menu — so a narrow column keeps the team name on one line. */
      (isTeam ? '<button class="btn ghost mini tmadd" data-tmadd="' + esc(g.id) + '" ' +
        'title="assign agents to ' + esc(g.name) + '" aria-label="assign agents to ' + esc(g.name) + '">⊕</button>' : '') +
      (hasKebab ? '<button class="kebab" data-tmbulk="' + esc(g.id) + '" aria-label="' +
        (isTeam ? "team actions" : "no-team actions") + '" aria-haspopup="menu" title="' +
        (isTeam ? "team actions — all sessions of this team"
                : "no-team actions — every session without a team") + '">\u22EE</button>' : '') +
      '</div></td></tr>';
    const rows = (g.ms || []).length
      ? (g.ms || []).map(a => this.row(a, g.id)).join("")
      : '<tr class="grp-empty" data-grp="' + esc(g.id) + '"' + hid + '><td colspan="4" class="empty">' +
        (isTeam ? 'no agents in this team yet — use ＋ assign (or the Teams cell of any agent).'
                : 'no agents in this group.') + '</td></tr>';
    return head + rows;
  }
  /* JAG-2.1: show/hide a group's rows in place (keeps any in-progress edit alive). */
  _applyGroupState(id){
    const body = $("agBody"); if (!body) return;
    const closed = this.closed.has(id);
    const head = [...body.querySelectorAll("tr.grp-head")].find(tr => tr.getAttribute("data-grp") === id);
    if (head){
      const c = head.querySelector(".caret"); if (c) c.textContent = closed ? "▸" : "▾";
      // JAG-2.8: keep the a11y state truthful on an in-place toggle (the attribute is
      // only rendered at build time, so without this it lagged one interaction behind).
      const h = head.querySelector(".grp-toggle"); if (h) h.setAttribute("aria-expanded", closed ? "false" : "true");
    }
    [...body.querySelectorAll("tr[data-grp]")].forEach(tr => {
      if (tr !== head && tr.getAttribute("data-grp") === id) tr.hidden = closed;
    });
  }
  collapseAll(){ this._groupIds.forEach(id => this.closed.add(id)); this._groupIds.forEach(id => this._applyGroupState(id)); this._paintToggle(); }
  expandAll(){ this._groupIds.forEach(id => this.closed.delete(id)); this._groupIds.forEach(id => this._applyGroupState(id)); this._paintToggle(); }
  /* 11eb9c7b0bfe: one control — if ANY group is closed the click opens them all. */
  toggleAll(){
    if (this._groupIds.some(id => this.closed.has(id))) this.expandAll();
    else this.collapseAll();
  }
  _paintToggle(){
    const b = document.getElementById("agToggleAll"); if (!b) return;
    const anyClosed = this._groupIds.some(id => this.closed.has(id));
    b.classList.toggle("is-open", !anyClosed && this._groupIds.length > 0);
    const l = anyClosed ? "expand all groups" : "collapse all groups";
    b.title = l; b.setAttribute("aria-label", l);
  }
  /* JAG-2.0: checkbox popover that adds/removes the agent from teams one by one. */
  openTeamPicker(ev, a){
    const m = openPopover(ev, (this.teams && this.teams.length)
      ? this.teams.map(t => {
          const on = (a.teams || []).includes(t.id);
          return '<label class="tmopt"><input type="checkbox" data-tid="' + esc(t.id) + '"' + (on ? " checked" : "") + '> ' +
            esc(t.symbol || "") + ' ' + esc(t.name) + '</label>';
        }).join("")
      : '<div class="muted small" style="padding:6px 10px">no teams yet — create one above.</div>',
      {cls: "tmmenu", w: 240, h: 220});
    m.querySelectorAll('input[type="checkbox"]').forEach(cb => {
      cb.onchange = () => this.setTeamMembership(a.session, cb.dataset.tid, cb.checked);
    });
  }
  /* 2026-12-17 (operator): ONE home for toggling multi-select membership. Ctrl/Cmd+click
     (desktop), the long press and the Select-mode tap (touch) all land here, so the set
     and the .msel class can never disagree. */
  _toggleChecked(sid, tr){
    if (this.checked.has(sid)) this.checked.delete(sid); else this.checked.add(sid);
    if (tr) tr.classList.toggle("msel", this.checked.has(sid));
  }
  /* 2026-12-17 (operator): touch has no Ctrl and no right-click — a LONG PRESS on a row
     toggles the SAME membership as Ctrl+click. 500ms, cancelled by any move or lift, and
     the trailing synthesized click is swallowed so the press does not ALSO select the row. */
  _bindLongPress(tr){
    let timer = null, fired = false;
    const clear = () => { if (timer){ clearTimeout(timer); timer = null; } };
    tr.addEventListener("touchstart", (ev) => {
      if (ev.target.closest && ev.target.closest("input, textarea, select, [contenteditable], a, button")) return;
      if (ev.touches && ev.touches.length > 1) return;
      fired = false; clear();
      timer = setTimeout(() => { timer = null; fired = true; this._toggleChecked(tr.dataset.sid, tr); }, 500);
    }, {passive: true});
    tr.addEventListener("touchmove", clear, {passive: true});
    tr.addEventListener("touchend", (ev) => {
      clear();
      if (fired){ ev.preventDefault(); fired = false; }
    }, {passive: false});
    tr.addEventListener("touchcancel", () => { clear(); fired = false; }, {passive: true});
  }
  /* 2026-12-17 (operator): the visible Select toggle in the Agents panel header — the
     no-hidden-gesture door to the same multi-select on touch. */
  toggleSelectMode(on){
    this.selMode = (on == null) ? !this.selMode : !!on;
    const b = document.getElementById("agSelect");
    if (b){
      b.setAttribute("aria-pressed", this.selMode ? "true" : "false");
      b.classList.toggle("on", this.selMode);
    }
    const wrap = $("agTableWrap"); if (wrap) wrap.classList.toggle("selmode", this.selMode);
    return this.selMode;
  }
  /* 2026-12-17 (operator): Ctrl/Cmd+click multi-select — pick ONE team and assign
     EVERY selected session to it. It reuses the SAME setTeamMembership per session
     (no second endpoint, no duplicated membership logic): keepOpen keeps the roster
     truthful through the loop, then the view refreshes ONCE. */
  openMultiTeamPicker(ev){
    const sids = [...this.checked];
    const m = openPopover(ev, (this.teams && this.teams.length)
      ? this.teams.map(t =>
          '<button type="button" class="btn ghost mi" data-mt="' + esc(t.id) + '">' +
          esc(t.symbol || "") + ' ' + esc(t.name) + '</button>').join("")
      : '<div class="muted small" style="padding:6px 10px">no teams yet — create one above.</div>',
      {cls: "tmmenu", w: 240, h: 220});
    m.querySelectorAll('[data-mt]').forEach(b => {
      b.onclick = async () => {
        closePopover();
        const _oc = this.onChanged;
        this.onChanged = null;   // one refresh at the end, not once per session
        try {
          for (const sid of sids){
            await this.setTeamMembership(sid, b.dataset.mt, true, true);
          }
        } finally {
          this.onChanged = _oc;
        }
        if (this.onChanged) this.onChanged();
      };
    });
  }
  /* JAG-2.4: `ref` is a SESSION id. The server resolves it to an agent id and, when
     the session was never designated, designates it first — so "assign this chat to a
     team" works for every row, not only the designated ones. */
  async setTeamMembership(ref, tid, add, keepOpen){
    const r = await this.api.post("/api/teams/" + encodeURIComponent(tid) + "/members",
      {session: ref, action: add ? "add" : "remove"});
    if (!r || r.ok === false){ toast((r && r.error) || "membership update failed", "err"); return; }
    if (keepOpen){
      // JAG-2.3: the assign picker stays open for a multi-select. Keep the local
      // roster truthful so a second toggle does not fight a stale membership list;
      // the next poll re-reads the server anyway.
      const a = (this.pool || []).concat(this.roster || []).find(x => x.session === ref);
      if (a){ const s = new Set(a.teams || []); add ? s.add(tid) : s.delete(tid); a.teams = [...s]; }
      if (this.onChanged) this.onChanged();
      return;
    }
    closePopover();
    if (this.onChanged) this.onChanged();
  }
  /* JAG-2.3/2.4: assign ANY session to one team from that team's header. The pool is
     EVERY session (this.pool), not the team-scoped list, so a scoped board can still
     fill the team it is showing — including chats that were never designated. */
  openAssignPicker(ev, tid){
    const t = this.teamById(tid); if (!t) return;
    const pool = (this.pool && this.pool.length) ? this.pool
      : ((this.roster && this.roster.length) ? this.roster : (this.agents || []));
    const html = pool.length
      ? '<div class="tmhead">' + esc(t.symbol || "") + ' ' + esc(t.name || tid) +
        ' <span class="muted">— tick to assign</span></div>' +
        pool.map(a => '<label class="tmopt"><input type="checkbox" data-asg="' + esc(a.session) + '"' +
          (((a.teams || []).includes(tid)) ? " checked" : "") + '> ' +
          (a.id ? '<span class="aid">' + esc(a.id) + '</span> '
                : '<span class="muted small">session</span> ') + esc(a.name || "") + '</label>').join("")
      : '<div class="muted small" style="padding:6px 10px">no sessions exist yet — create one with ＋ new agent.</div>';
    const m = openPopover(ev, html, {cls: "tmmenu", w: 300, h: 320});
    m.querySelectorAll('input[data-asg]').forEach(cb => {
      cb.onchange = () => this.setTeamMembership(cb.dataset.asg, tid, cb.checked, true);
    });
  }
  /* JAG-482: TEAM-wide bulk actions. The kebab on a team header row opens this
     menu; the actions hit ONE server route that walks the team's member
     sessions — no per-session loop in the browser, no third data source.
     8b6ff15dc187: the "No team" bucket (__none__) opens the SAME menu minus the two
     team-only items (Edit team / Delete team) plus "Delete ALL sessions…" —
     the real delete, served by the SAME __none__ route the Sessions rail uses. */
  openTeamMenu(ev, tid){
    const none = tid === "__none__";
    const t = none ? null : this.teamById(tid);
    if (!t && !none) return;
    const n = none
      ? (this.agents || []).filter(a => !(a.teams || []).length).length
      : ((this.agents || []).filter(a => (a.teams || []).includes(tid))).length;
    const subj = none ? ("all " + n + " no-team session(s)")
                      : ("all " + n + " session(s) of " + (t.name || tid));
    const m = openPopover(ev,
      (none ? '' : '<div data-a="edit">\u270E Edit team\u2026</div>') +
      '<div data-a="reset">\u21BA Reset all sessions\u2026</div>' +
      '<div data-a="compact">\u2261 Compact all sessions\u2026</div>' +
      '<div data-a="dropold">\u2715 Drop OLD plans\u2026</div>' +
      '<div class="sep"></div>' +
      (none ? '' : '<div data-a="del">\u2716 Delete team\u2026</div>') +
      '<div data-a="delall">\u2716 Delete ALL sessions\u2026</div>', {w: 224, h: 214});
    const edit = m.querySelector('[data-a="edit"]');
    if (edit) edit.onclick = () => this.openTeamEdit(ev, tid);
    const del = m.querySelector('[data-a="del"]');
    if (del) del.onclick = async () => { closePopover();
      const members = ((this.agents || []).filter(a => (a.teams || []).includes(tid))).length;
      if (!(await uiConfirm("Delete team \"" + (t.name || tid) + "\"?",
        (members ? members + " agent(s) stay \u2014 only the team link disappears.\n" : "") +
        "This cannot be undone.", {okLabel: "delete", danger: true}))) return;
      const r = await this.api.del("/api/teams/" + encodeURIComponent(tid));
      if (!r || r.ok === false){ toast((r && r.error) || "delete failed", "err"); return; }
      if (this.onChanged) this.onChanged();
    };
    m.querySelector('[data-a="reset"]').onclick = async () => { closePopover();
      if (await uiConfirm("Reset " + subj + "?",
        "Their chat history and task list are wiped — the agents, their names and " +
        "their ROLE.md stay. Nothing is deleted.", {okLabel: "reset"}))
        this.teamBulk(tid, "reset"); };
    m.querySelector('[data-a="compact"]').onclick = async () => { closePopover();
      if (await uiConfirm("Compact " + subj + "?",
        "The older half of each transcript is summarised so the context shrinks.",
        {okLabel: "compact"}))
        this.teamBulk(tid, "compact"); };
    m.querySelector('[data-a="dropold"]').onclick = async () => { closePopover();
      if (await uiConfirm("Drop ALL old plans in every session of " +
        (none ? "the No-team bucket" : (t.name || tid)) + " (" + n + " session(s))?",
        "Only plans below each session's current one are deleted — current work, " +
        "chats and agents stay.", {okLabel: "drop"}))
        this.teamBulk(tid, "drop-old-plans"); };
    const delall = m.querySelector('[data-a="delall"]');
    if (delall) delall.onclick = async () => { closePopover();
      if (await uiConfirm("Delete " + subj + " and their agents?",
        "The REAL delete: every chat, task list and agent record in scope goes. " +
        "Jobs and routines that name them are scrubbed; an agent with reports " +
        "re-points them to nobody. This cannot be undone.",
        {okLabel: "delete all", danger: true}))
        this.teamBulk(tid, "delete-sessions"); };
  }
  /* JAG-536: a team was create-and-forget — every property was frozen at birth.
     The server has always supported POST /api/teams/<tid> (name/symbol/colour/
     description); this form is its only UI door. */
  /* JAG-536: the icon was free text in the ONLY form that could set it, while every
     SAVED team shows a palette icon. Create and edit now share ONE picker rendered
     from the palette the backend itself chooses from; "auto" asks Architect. */
  iconOptions(sel){
    return '<option value=""' + (sel ? "" : " selected") + '>auto · Architect picks</option>' +
      (this.palette || []).map(p =>
        '<option value="' + esc(p.symbol) + '" data-color="' + esc(p.color) + '"' +
        (p.symbol === sel ? " selected" : "") + '>' + esc(p.symbol) + '  ' + esc(p.color) +
        '</option>').join("");
  }
  fillIconPicker(){
    const sel = $("tmNewIcon");
    if (sel) sel.innerHTML = this.iconOptions(sel.value);
    // 64dc10710223: the palette option carries its colour; the swatch follows it until the
    // operator picks one by hand (then it wins, and is sent as the team's property).
    const c = $("tmNewColor");
    if (c && !c.__bound){
      c.__bound = true;
      c.addEventListener("input", () => { c.dataset.touched = "1"; });
    }
    if (sel && c && !c.dataset.touched){
      const o = sel.selectedOptions && sel.selectedOptions[0];
      c.value = (o && o.dataset.color) || ((this.palette || [])[0] || {}).color || c.value;
      sel.onchange = () => {
        const op = sel.selectedOptions && sel.selectedOptions[0];
        if (op && op.dataset.color && !c.dataset.touched) c.value = op.dataset.color;
      };
    }
  }
  openTeamEdit(ev, tid){
    const t = this.teamById(tid); if (!t) return;
    const fld = (k, label, val) =>
      '<span class="lbl" style="padding:0">' + label + '</span>' +
      '<input class="inp" data-f="' + k + '" value="' + esc(val || "") + '">';
    const form =
      '<form onsubmit="return false" style="display:flex;flex-direction:column;gap:5px;' +
      'padding:4px 2px;white-space:normal;min-width:320px;max-height:min(72vh,540px);overflow:auto">' +
      fld("name", "name", t.name) +
      '<span class="lbl" style="padding:0">icon · colour</span>' +
      '<select class="inp" data-f="symbol">' + this.iconOptions(t.symbol) + '</select>' +
      '<input class="inp" data-f="color" type="color" value="' + esc(t.color || "#3B82F6") +
        '" title="the colour of this team\'s boxes in the org chart" style="width:52px;height:30px;padding:2px">' +
      '<span class="lbl" style="padding:0" title="this team\'s ROLE.md — the Architect reads it when it designs the team\'s agents and jobs; it also steers the icon">ROLE.md</span>' +
      '<textarea class="inp" data-f="description" rows="4" aria-label="team ROLE.md" placeholder="what this team is for, who it serves, and how it works with the other teams" style="min-height:76px;max-height:260px;resize:none;line-height:1.45">' + esc(t.description || "") + '</textarea>' +
      '<div style="display:flex;gap:6px;margin-top:4px">' +
      '<button class="btn ghost" data-a="gen" type="button" title="ask Architect for the icon that matches the name + description">✨ generate icon</button>' +
      '<button class="btn primary" data-a="save" type="button">save</button>' +
      '</div></form>';
    const m = openPopover(ev, form, {w: 372, h: 430});
    const gv = k => (m.querySelector('[data-f="' + k + '"]').value || "").trim();
    // 431fa66d0dc4 (operator: "description box shall be named ROLE.md and be expand with text
    // not a line, a box wider"): the box GROWS with its text up to a cap, so a team's
    // role is readable while it is being written instead of scrolling one line.
    const descBox = m.querySelector('[data-f="description"]');
    const growDesc = () => {
      if (!descBox) return;
      descBox.style.height = "auto";
      descBox.style.height = Math.min(260, Math.max(76, descBox.scrollHeight + 2)) + "px";
    };
    if (descBox){ descBox.addEventListener("input", growDesc); growDesc(); }
    const selI = m.querySelector('[data-f="symbol"]'), colI = m.querySelector('[data-f="color"]');
    if (selI && colI) selI.onchange = () => {
      const o = selI.selectedOptions && selI.selectedOptions[0];
      if (o && o.dataset.color) colI.value = o.dataset.color;
    };
    m.querySelector('[data-a="gen"]').onclick = async (ev2) => {
      const btn = ev2.currentTarget; btn.disabled = true; btn.textContent = "generating…";
      const r = await this.api.post("/api/teams/" + encodeURIComponent(tid),
        { description: gv("description"), regenerate_icon: true });
      btn.disabled = false; btn.textContent = "✨ generate icon";
      if (!r || r.ok === false){ toast((r && r.error) || "could not generate the icon", "err"); return; }
      const team = r.team || {};
      if (selI && team.symbol) selI.value = team.symbol;
      if (colI && team.color) colI.value = team.color;
      if (this.onChanged) this.onChanged();
    };
    m.querySelector('[data-a="save"]').onclick = async () => {
      const r = await this.api.post("/api/teams/" + encodeURIComponent(tid), {
        name: gv("name"), symbol: gv("symbol"), color: gv("color"), description: gv("description") });
      if (!r || r.ok === false){ toast((r && r.error) || "save failed", "err"); return; }
      closePopover();
      if (this.onChanged) this.onChanged();
    };
  }
  async teamBulk(tid, action){
    const r = await this.api.post("/api/teams/" + encodeURIComponent(tid) + "/" + action, {});
    if (!r || r.ok === false){ toast((r && r.error) || (action + " failed"), "err"); return; }
    const bad = (r.results || []).filter(x => x.error || (x.result && x.result.error));
    const lines = (r.results || []).map(x => {
      const err = x.error || (x.result && x.result.error);
      if (err) return "  " + x.session + " — " + err;
      if (action === "compact"){
        const q = x.result || {};
        return "  " + x.session + " — " + (q.input_tokens != null
          ? q.input_tokens + " \u2192 " + (q.tokens_after != null ? q.tokens_after : "?") + " tokens"
          : "compacted");
      }
      if (action === "drop-old-plans"){
        const q = x.result || {};
        return "  " + x.session + " — dropped " + (q.plans || []).join(", ") +
          " (" + (q.removed || 0) + " step(s), current " + (q.current != null ? q.current : "?") + ")";
      }
      if (action === "delete-sessions"){
        return "  " + x.session + " — deleted";
      }
      return "  " + x.session + " — reset";
    });
    // 8b6ff15dc187: a bucket can hold 100+ sessions — the notice lists the first lines and
    // counts the rest instead of becoming unreadable.
    const shown = lines.slice(0, 12).join("\n") +
      (lines.length > 12 ? "\n  … and " + (lines.length - 12) + " more" : "");
    await uiNotice(action + ": " + (r.count || 0) + " session(s)" +
      (r.deleted != null ? " \u2014 " + r.deleted + " deleted" : "") +
      (bad.length ? " \u2014 " + bad.length + " issue(s)" : ""), shown);
    if (this.onChanged) this.onChanged();
  }
  async save(sid, patch){
    const r = await this.api.post("/api/agents", Object.assign({session: sid}, patch));
    if (!r || !r.ok){ toast((r && r.error) || "save failed", "err"); return; }
    if (this.onChanged) this.onChanged();
  }
  async create(){
    const name = $("agNewName").value.trim();
    if (!name){ toast("give the agent a name", "err"); return; }
    if (this.agents.some(a => (a.name||"").toLowerCase() === name.toLowerCase())){
      toast("name already in use: " + name, "err"); return; }
    const s = await this.api.post("/api/orbit/sessions", {title: name});
    if (!s || !s.ok){ toast((s && s.error) || "could not create session", "err"); return; }
    // 2026-12-06: the WHEN-TO-CALL line — same field the agent editor exposes.
    const trig = $("agNewTrigger") ? $("agNewTrigger").value.trim() : "";
    const r = await this.api.post("/api/agents", {session: s.session, name,
      role: $("agNewRole").value.trim() || undefined,
      trigger: trig || undefined});
    if (!r || !r.ok){ toast((r && r.error) || "could not designate", "err"); return; }
    $("agNewName").value = ""; $("agNewRole").value = "";
    if ($("agNewTrigger")) $("agNewTrigger").value = "";
    if (this.onChanged) this.onChanged();
  }
}

// M4: module exports
export { AgentsView };
