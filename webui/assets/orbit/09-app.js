/* ---------------------------------------------------------------- App --- */

// M4: cross-module imports
import { $, Api, esc, genState, short } from './01-api.js';
import { closePopover, toast, uiAsk, uiConfirm } from './02-popovers.js';
import { AgentsView } from './03-agents.js';
import { OrgChartView } from './04-org.js';
import { Constellation } from './05-constellation.js';
import { JobsView } from './06-jobs.js';
import { RoutinesView } from './07-routines.js';
import { FeedView } from './08-feed.js';

class OrbitApp {
  constructor(){
    this.api = new Api();
    // 2026-11-16: the Sessions page opens ONE panel in a reusable window. The
    // panel and the active chat arrive as query params; neither may rewrite the
    // Control tab's saved view, sort or filter (the frame is a guest).
    const _qs = new URLSearchParams(location.search);
    const _wantPanel = String(_qs.get("panel") || "");
    this.embedPanel = ["agents", "routines", "jobs", "org", "const", "feed"].includes(_wantPanel)
      ? _wantPanel : "";
    this.scopeSession = String(_qs.get("session") || "");
    this.agents = new AgentsView(this.api, () => this.refresh(), (aid) => this.openAgent(aid));
    this.lastAgents = [];
    this.team = "ALL";        // JAG-339: the selected team scopes the whole board
    this.teams = [];
    this.tac = new Constellation(this.api);
    // 2026-11-16 (operator): a constellation right-click may SELECT without travelling;
    // it reuses the one selection the Agents table and the org chart share.
    this.tac.onFocus = (a) => { if (a) this.selectAgentSession(a.session); };   // 2026-12-02: SILENT cross-select
    this.org = new OrgChartView(
      // onPick: the menu's explicit "Constellation" — open it; a hosted single-panel
      // frame must bring that panel into view (the host owns the tab strip).
      (a) => {
        this.tac.open(a, "agent");
        if (this.embedPanel) this.applyView("const");
      },
      // onGoTo: double-click / "View agent sheet" — open the agent's session.
      (a) => this.tac.gotoAgent(a),
      // onPrompt: edit its ROLE.md.
      // 2026-12-08: unlike every sibling verb here, this one did NOT reveal the pane — in a
      // single-panel/embedded frame the editor was built inside a `display:none` section, so
      // "edit prompt" from the org chart looked dead. Show the Agents panel first.
      (a) => { if (this.embedPanel) this.applyView("agents"); this.agents.openPrompt(a); },
      // onSelect: single click — sync the selection everywhere, open nothing.
      (a) => { if (this.agents && a) this.agents.focusAgent(a.session); },
      // onAgents: "Show in AGENTS" — a hosted single-panel frame switches the panel;
      // either way the row is revealed and scrolled into view.
      (a) => { if (this.embedPanel) this.applyView("agents");
               if (this.agents && a) this.agents.focusAgent(a.session, true); },
      // onOpen: single click in the hosted ORG float panel — open the agent's session in
      // the main LH rail/chat and KEEP the panel (the same open path with keepPanel=true).
      (a) => { if (this.embedPanel && a) this.tac.gotoAgent(a, true); }
    );
    // JAG-2.9: picking a row's A-id selects the matching node in the organigram, and
    // the selection is REMEMBERED (org.selSid) so the 5s poll cannot drop it.
    // 2026-11-01: the SAME selection also focuses the constellation — the operator
    // picked an agent in Agents/Org and the diagram kept another one ("deve esserci
    // sincronia"). One selection, three panels: no panel owns it, the app does.
    this.agents.onHighlight = (sid, scroll) => {
      try { this.org.selectNode(sid, scroll); } catch (_) {}
      try { this.tac.selectSession(sid); } catch (_) {}
    };
    // 2026-12-02: the Agents row's ⋮ gains the same gather verbs every other object
    // has — show this agent in the Org chart / in the Map. The APP owns the panel
    // switch (in the hosted window `applyView` tells the host to move its tabs).
    this.agents.onShowOrg = (a) => {
      if (!a || !a.session) return;
      this.applyView("org"); try { this.org.selectNode(a.session, true); } catch (_) {}
    };
    this.agents.onShowConst = (a) => {
      if (!a || !a.session) return;
      this.applyView("const"); try { this.tac.selectSession(a.session); } catch (_) {}
    };
    if (window.ResizeObserver) new ResizeObserver(() => { try { if (this.org.auto) this.org.fit(); } catch (_) {} }).observe($("orgtree"));
    this.jobs = new JobsView(this.api, () => this.refresh(), (aid) => this.openAgent(aid));
    // 2026-12-02: a jobs row selects its coordinator silently (the ONE selection), and
    // the job menu resolves the coordinator agent the same way — one lookup, here.
    this.jobs.onSelect = (aid) => { const ca = this.tac.agentById(aid); if (ca) this.selectAgentSession(ca.session); };
    this.jobs.agentOf = (aid) => this.tac.agentById(aid);
    this.jobs.onScopeChange = () => this.refresh();
    this.routines = new RoutinesView(this.api, () => this.refresh());
    this.feed = new FeedView(this.api, () => this.refresh());
    this.tac.mount();
    $("agNew").onclick = () => this.agents.create();
    $("agPolicy").onclick = () => this.applyModelPolicy();
    $("tmNew").onclick = () => this.createTeam();
    // 11eb9c7b0bfe: ONE fold control, glyph = state (two arrows were the same job twice).
    if ($("agToggleAll")) $("agToggleAll").onclick = () => this.agents.toggleAll();
    // 2026-12-17 (operator): the visible Select toggle — touch's door to the same
    // multi-select the desktop reaches with Ctrl+click.
    if ($("agSelect")) $("agSelect").onclick = () => this.agents.toggleSelectMode();
    // f853eef9ef04: the ONE filter+sort control of this page — the same module, spec and
    // persisted state shape the Sessions rail mounts (webui/assets/filtersort.js).
    // The panel owns the state; the board only reads it back, so no second truth.
    this.fs = window.FilterSort ? FilterSort.mount({
      key: "agents", button: $("agFilterBtn"), host: document.body, panelId: "fsPanelAgents",
      // projmenu-groupsort: the group-sort button opens the SAME panel — the shared
      // groups row inside it orders the team headers here exactly like in the rail.
      button2: $("agGroupBtn"),
      ids: { team: "teamSel", sort: "agSort", dir: "agDir",
             hideEmpty: "agHideEmpty", running: "agRunning",
             gsort: "agGsort", gsdir: "agGsdir" },
      defaults: { sort: "leader", dir: "asc" },
      // A guest frame must not rewrite the Control tab's persisted filter.
      noPersist: !!this.embedPanel,
      teams: () => this.teamOptions(),
      onChange: (st) => {
        const teamChanged = this.team !== st.team;
        this.team = st.team;
        this.agents.sort = st.sort; this.agents.dir = st.dir;
        this.agents.gsort = st.gsort; this.agents.gdir = st.gdir;
        if (teamChanged) { this.tac.data = null; this.tac.focus = null; }
        this.refresh();
      }
    }) : null;
    if (this.fs) {
      this.agents.sort = this.fs.get().sort; this.agents.dir = this.fs.get().dir;
      this.agents.gsort = this.fs.get().gsort; this.agents.gdir = this.fs.get().gdir;
      // The window is opened FOR one session: show it even when the deck's saved
      // filter would hide it. In-memory only — Control's stored filter is untouched.
      if (this.embedPanel) {
        const st = this.fs.get();
        st.team = "ALL"; st.hideEmpty = false; st.running = false;
        this.team = "ALL";
      }
      // f853eef9ef04: a row drop switches the shared sort to "manual (drag order)" and the
      // panel repaints to say so (setSilent: no onChange — the persist path refreshes).
      this.agents.onManualOrder = () => {
        if (this.fs.get().sort !== "manual") this.fs.setSilent({ sort: "manual" });
        this.agents.sort = "manual";
      };
      // projmenu-groupsort: a header drop does the same on the UPPER level — the
      // shared group sort switches to manual, never a second rule.
      this.agents.onManualGroupOrder = () => {
        if (this.fs.get().gsort !== "manual") this.fs.setSilent({ gsort: "manual" });
        this.agents.gsort = "manual";
      };
    }
    $("jobCreate").onclick = () => this.createJob();
    $("rtCreate").onclick = () => this.routines.create();
    // JAG-424e: the create forms are revealed on demand, so the toolbar stays ONE tidy row.
    const addBar = (bar, btn, focus) => { const b = $(bar), t = $(btn); const show = b.hidden;
      b.hidden = !show; if (t) t.setAttribute("aria-expanded", show ? "true" : "false");
      if (show && focus) $(focus).focus(); };
    $("agNewBtn").onclick = () => addBar("agAddBar", "agNewBtn", "agNewName");
    $("tmNewBtn").onclick = () => addBar("tmAddBar", "tmNewBtn", "tmNewName");
    $("agAddCancel").onclick = () => addBar("agAddBar", "agNewBtn");
    $("tmAddCancel").onclick = () => addBar("tmAddBar", "tmNewBtn");
    // K-5 (2026-11-02): ONE delegated ✨ handler for the deck's static editable fields
    // (team description, routine aim, job aim). The button carries its surface id;
    // the SERVER owns the prompt and the model, and the DRAFT is never saved here —
    // the operator still presses create. `genExtra` sends the live object identity so
    // the draft is written for THIS team/agent, not for a generic one.
    // 2026-12-11 (operator: "the assign to shall be generated by the autogenerate job
    // icon … everything relevant shall be generated"): the job/routine ✨ writes the
    // assignee TOO, so the request carries the picker's OWN options as candidates —
    // the model may only return an id that is really selectable, so the draft can
    // always be applied and never points at an agent the operator cannot pick.
    const _cands = (sel) => sel ? [...sel.options].filter(o => o.value)
      .map(o => ({ id: o.value, label: o.textContent })) : [];
    const genExtra = (sid) => {
      // feat/automation-task-dialog harmonisation: the routine aim + agent picker moved
      // from the inline bar (`#rtGoal`/`#rtAgent`) into the Edit Automation Task modal
      // (`.rt-aim`/`.rt-agent`). The trunk's "generate the assignee too" intent still
      // holds, so the modal select is the ONE source and the old inline ids stay as a
      // fallback for any deck built before the modal. Reading only the inline ids here
      // silently degraded the draft to an aim with no agent.
      if (sid === "routine.goal") {
        const sel = document.querySelector(".rt-agent") || $("rtAgent");
        const o = sel && sel.selectedOptions && sel.selectedOptions[0];
        return { name: (o && o.textContent) || "", candidates: _cands(sel) };
      }
      if (sid === "job.goal") {
        const sel = $("jobTo"), o = sel && sel.selectedOptions && sel.selectedOptions[0];
        return { name: (o && o.textContent) || "", job: "new", candidates: _cands(sel) };
      }
      if (sid === "team.description") return { name: ($("tmNewName") || {}).value || "" };
      return {};
    };
    // The job/routine reply is ONE JSON object that fills SEVERAL fields. A model that
    // ignored the shape still drafted the aim, so this returns false and the caller
    // falls back to putting the whole reply in the target field.
    const _jsonFill = (sid, text) => {
      const s = String(text || ""), a = s.indexOf("{"), b = s.lastIndexOf("}");
      if (a < 0 || b <= a) return false;
      let d = null; try { d = JSON.parse(s.slice(a, b + 1)); } catch (_) { return false; }
      if (!d || typeof d !== "object") return false;
      const isRt = (sid === "routine.goal");
      const goalText = d.goal ? String(d.goal) : "";
      const pick = d[isRt ? "agent" : "assignee"] ? String(d[isRt ? "agent" : "assignee"]) : "";
      const gEl = isRt
        ? (document.querySelector(".rt-aim") || $("rtGoal"))
        : $("jobGoal");
      if (gEl && goalText) gEl.value = goalText;
      const sel = isRt
        ? (document.querySelector(".rt-agent") || $("rtAgent"))
        : $("jobTo");
      const okPick = !!(sel && pick && [...sel.options].some(o => o.value === pick));
      if (okPick) sel.value = pick;
      return !!(goalText || okPick);
    };
    document.addEventListener("click", async (ev) => {
      const b = ev.target && ev.target.closest ? ev.target.closest("[data-genfield]") : null;
      if (!b) return;
      ev.preventDefault();
      const sid = b.dataset.genfield;
      const ta = document.querySelector(b.dataset.genTarget);
      const st = document.querySelector('[data-genstatus="' + sid + '"]');
      b.disabled = true; b.classList.add("gen-busy"); b.setAttribute("aria-busy", "true");
      genState(st, "");
      let r = {};
      try { r = await this.api.post("/api/generate", { surface: sid, session: "",
        current: ta ? (ta.value || "") : "", context: genExtra(sid) }); }
      catch (e) { r = { error: String(e) }; }
      b.disabled = false; b.classList.remove("gen-busy"); b.removeAttribute("aria-busy");
      if (!r || !r.ok) { genState(st, "warn", "AI draft failed — " + ((r && r.error) || "unknown error")); return; }
      // A multi-field surface (job / routine) fills the aim AND the assignee; only
      // when that fails (a model that ignored the shape) does the raw reply go into
      // the target field, so the click still leaves a usable draft.
      if ((sid === "job.goal" || sid === "routine.goal") && _jsonFill(sid, r.text)) {
        genState(st, "ok", "aim + assignee drafted — press create to keep them");
        return;
      }
      if (ta) ta.value = r.text;
      genState(st, "ok", "AI draft is in the field — press create to keep it");
    });
    // 9f016c066b20: the rail owns single panes AND named custom views (up to 3
    // panels side by side). Same `applyView` truth, persisted views —
    // the rail buttons + view list just call it; applyView repaints
    // aria-current itself so there is exactly ONE place that decides
    // what is shown.
    this.PANELS = ["agents", "routines", "jobs", "org", "const", "feed"];
    this.PANEL_LABEL = {agents: "Agents", routines: "Routines", jobs: "Jobs",
      org: "Org chart", const: "Constellation", feed: "Feed"};
    this.views = this.loadViews();
    {
      document.querySelectorAll("#deckRail button[data-view]").forEach(b => {
        b.onclick = () => this.applyView(b.dataset.view);
      });
      const addBtn = document.querySelector("#deckRail button[data-view-add]");
      if (addBtn) addBtn.onclick = () => this.viewCreate();
      if ($("viewRename")) $("viewRename").onclick = () => this.viewRename();
      if ($("viewAddGo")) $("viewAddGo").onclick = () => this.viewAddPanel($("viewAddPanel") && $("viewAddPanel").value);
      if ($("viewDelete")) $("viewDelete").onclick = () => this.viewDelete();
      // per-column ◀ ▶ ✕, one span per panel header — visible only in a view.
      document.querySelectorAll("section.panel[data-panel] > h2").forEach(h => {
        const key = h.parentElement.getAttribute("data-panel");
        const s = document.createElement("span");
        s.className = "vcols";
        s.innerHTML = '<button data-vmove="-1" title="move column left">◀</button>' +
          '<button data-vmove="1" title="move column right">▶</button>' +
          '<button data-vrm title="remove column from this view">✕</button>';
        h.appendChild(s);
        s.querySelector('[data-vmove="-1"]').onclick = (e) => { e.stopPropagation(); this.viewMove(key, -1); };
        s.querySelector('[data-vmove="1"]').onclick = (e) => { e.stopPropagation(); this.viewMove(key, 1); };
        s.querySelector('[data-vrm]').onclick = (e) => { e.stopPropagation(); this.viewRemove(key); };
      });
      let saved = null;
      try { saved = localStorage.getItem("orbit_view_v1"); } catch (e){ saved = null; }
      // the stacked "All panels" board is gone — an old saved "all" (or
      // anything unknown) lands on the first custom view.
      // A guest panel window opens on ITS panel, not on the Control tab's view.
      this.applyView(this.embedPanel || saved || ("view:" + this.views[0].id));
      // 2026-11-01: the durable copy lives on the server; adopt it when it differs.
      this.hydrateViews();
    }
    if ($("lraAutoBtn")) $("lraAutoBtn").onclick = () => {
      // The scope line is decoration: when it cannot be computed the bar must
      // still open (it did not, because a label bug ate the click).
      try { this.labelTeamorgScope(); } catch (_) {}
      addBar("lraAutoBar", "lraAutoBtn", "lraAutoInp");
      this.loadReport(true);   // a7231e0c1e17: the record rides with the bar it belongs to
    };
    if ($("lraAutoCancel")) $("lraAutoCancel").onclick = () => addBar("lraAutoBar", "lraAutoBtn");
    if ($("lraAutoRun")) $("lraAutoRun").onclick = () => this.runTeamorgAutomate();
    // a7231e0c1e17 (operator: "remove what it wrote … it occupies space"): the ledger has no
    // button of its own any more — the ✨ opens the bar and the bar SHOWS the record
    // (`loadReport(true)`, collapsed to nothing when the ledger is empty).
  }
  /* I-8: the automate scope is the Team filter, so SAY it (and how many agents it
     holds) instead of letting the operator guess what "Teamorg" will touch.
     `lastAgents` is THIS app's scoped roster (it already carries `prompt_chars`);
     the AgentsView's own fields are not reachable from here. */
  labelTeamorgScope(){
    const el = $("lraAutoScope");
    if (!el) return;
    const list = (this.lastAgents || []).filter(a => a.id);
    const name = this.team === "ALL"
      ? "ALL teams"
      : (this.team === "__none__" ? "No team"
         : (((this.teams || []).find(t => t.id === this.team) || {}).name || this.team));
    const empty = list.filter(a => a.prompt_chars === 0).length;
    el.textContent = "scope: " + name + " · " + list.length + " agent" + (list.length === 1 ? "" : "s")
      + " (" + empty + " without ROLE.md)";
  }
  async runTeamorgAutomate(){
    const inp = $("lraAutoInp"), btn = $("lraAutoRun"), st = $("lraAutoStatus");
    const instruction = (inp && inp.value || "").trim();
    if (!instruction){ if (st) st.textContent = "enter an instruction"; return; }
    // 3fb3b361c31a: the choice reads as a word, not as the absence of a tick.
    const onlyEmpty = (($("lraAutoPrompts") || {}).value || "empty") !== "all";
    if (btn) btn.disabled = true;
    // db4a5c28f295 (operator: "the autogenerate icon shall animate when running the LLM"):
    // the same in-place pulse every other ✨ uses — the state is the glyph, never a word.
    const spark = $("lraAutoBtn");
    if (spark){ spark.classList.add("gen-busy"); spark.setAttribute("aria-busy", "true"); }
    if (st) st.textContent = "Architect is working…";
    try {
      // 5fe07bb7a727: the bar used to await this call with no way out — a local model (or a
      // runaway loop) could hold it for minutes. The run is bounded by `max_steps` on
      // the server; the UI stops WAITING after 4 minutes and says the run may continue.
      const r = await Promise.race([
        this.api.post("/api/architect/automate", {
        section: "teamorg", instruction,
        // db4a5c28f295: one team.create + one agent.create per agent + one verification is
        // already more than 6 calls — the first live run died at max_steps=6.
        max_steps: 10,
        context: {
          team_scope: this.team,
          scope_agents: (this.lastAgents || []).filter(a => a.id).map(a => a.id),
          only_empty: onlyEmpty,
        }
        }).catch(e => ({ ok: false, error: String(e) })),
        new Promise(res => setTimeout(() => res({
          ok: false,
          error: "no answer after 4 minutes — the run is bounded by its step budget and " +
                 "may still finish; open the record below",
        }), 240000)),
      ]);
      if (r && r.ok){
        if (st) st.textContent = "✓ " + (r.result || "done").slice(0, 200);
        if (inp) inp.value = "";
        // The run is stateless: it erases its own session and graph, so show the
        // ledger of what it actually wrote in THIS panel, right after the run.
        this.loadReport(true);
        this.refresh();
      } else {
        if (st) st.textContent = "✗ " + ((r && r.error) || "failed");
      }
    } finally {
      if (btn) btn.disabled = false;
      if (spark){ spark.classList.remove("gen-busy"); spark.removeAttribute("aria-busy"); }
    }
  }
  /* I-9: the record of what Architect wrote — the ONLY surface that survives a
     stateless run (it wipes messages, tool cards, injects and the task graph before
     AND after: `architect.reset_stateless_session`). Reads the single ledger the
     backend appends to (`GET /api/architect/reports`), so the panel can never
     show a run the backend did not record. */
  async loadReport(open){
    const box = $("lraRep");
    if (!box) return;
    if (open !== undefined) this.repOpen = !!open;
    if (!this.repOpen){ box.style.display = "none"; box.innerHTML = ""; return; }
    box.style.display = "";
    const r = await this.api.get("/api/architect/reports?limit=8").catch(() => null);
    const runs = (r && r.runs) || [];
    const when = (t) => { try { return new Date((t || 0) * 1000).toLocaleTimeString(); }
                          catch (_) { return ""; } };
    // 5fe07bb7a727 (operator: "i cannot collapse the architect work by a single word"): the
    // record is ONE disclosure — a single word that opens and closes it — instead of a
    // block that is always open under the bar.
    box.innerHTML = runs.length
      ? '<details class="replog"><summary class="small muted">what Architect wrote · ' +
        runs.length + (runs.length === 1 ? ' run' : ' runs') +
        ' <span class="small muted">(its own session is wiped by design, so this is the record)</span>' +
        '</summary>' +
        runs.map(run => {
          const writes = (run.detail || []).map(w =>
            '<div class="small" style="padding-left:12px">' +
            (w.ok === false ? "✗ " : (w.ok === null ? "? " : "✓ ")) +
            esc(w.tool || "") + (w.target ? " → " + esc(w.target) : "") +
            (w.chars ? " (" + w.chars + " chars)" : "") + "</div>").join("");
          return '<div style="border-top:1px solid var(--line);padding:3px 0">' +
            '<div class="small">' + (run.ok ? "✓" : "✗") + " <b>" + esc(run.section || "") +
            "</b> · " + esc(when(run.at)) + " · " + esc(run.model || "") + " · " +
            (Number(run.writes) || 0) + " write(s)" + "</div>" +
            writes +
            (run.summary ? '<div class="small muted" style="padding-left:12px">' +
              esc(String(run.summary).slice(0, 240)) + "</div>" : "") +
            "</div>";
        }).join("") + '</details>'
      : '';
    if (!runs.length) box.style.display = "none";   // a7231e0c1e17: an empty ledger costs no row
  }
  /* f853eef9ef04: the scope list is the SHARED filter panel's team select — the panel
     generates it (id #teamSel) from teamOptions(), so the option list has ONE
     writer. The module clamps a stored team that no longer exists back to ALL,
     and this method mirrors the resulting value onto the board (one truth). */
  teamOptions(){
    // JAG-513: the "No team" bucket the AGENTS table already shows (stray agents)
    // must have a voice in the scope filter, else those agents can never be isolated.
    // 2026-11-22: the option SPEC is the shared module's (`FilterSort.teamOptions`) —
    // the same one the Sessions rail renders — so the two scopes name teams identically.
    return window.FilterSort ? FilterSort.teamOptions(this.teams)
      : [{ id: "ALL", label: "ALL teams" }, { id: "__none__", label: "No team" }];
  }
  renderTeams(){
    if (!this.fs) return;
    this.fs.refreshTeams();
    this.team = this.fs.get().team;
  }
  /* v883 (operator: "model policy not working"): the policy is SERVER state and it
     already exists — `POST /api/teams/<id>/models` -> `teams.assign_models()`, whose
     lead/member refs come from config/routing.yaml (`roles.team_lead` / `team_member`,
     at most `limits.team_local_slots` local model per machine). The deck must NOT
     re-decide models on the client: the v882 draft did exactly that and picked
     `openrouter:spotcheck/fake-model-xyz` (a zero-context probe entry) as the worker.
     What the deck adds is the honest REPORT — the models the server says it used, and
     the per-agent before -> after the table now shows. Scope = the filter's team. */
  async applyModelPolicy(){
    const scope = this.team || "ALL";
    if (scope === "__none__"){ toast("'No team' is not a team — pick a team or ALL", "err"); return; }
    const ids = scope === "ALL" ? (this.teams || []).map(t => t.id) : [scope];
    if (!ids.length){ toast("model policy: no team to apply it to", "err"); return; }
    const before = {};
    (this.agents || []).forEach(a => { if (a.session) before[a.session] = a.model || ""; });
    // efcbae2aa223 (operator: "the model policy button does nothing"): under ALL this fires one
    // request per team, so the control now shows an IN-FLIGHT state and a RESULT state
    // instead of one modal at the end. `=` means "every agent already follows it" —
    // which is the normal case and used to read as a dead button.
    const btn = $("agPolicy"), st = $("agPolicySt");
    if (btn){ btn.disabled = true; btn.classList.add("gen-busy"); btn.setAttribute("aria-busy", "true"); }
    genState(st, "");
    try {
      const msg = [];
      for (const tid of ids){
        const r = await this.api.post("/api/teams/" + encodeURIComponent(tid) + "/models", {});
        if (r && r.ok){
          msg.push(tid + ": " + r.assigned + " set · lead " + (r.lead_model || "?")
                   + " · member " + (r.member_model || "?")
                   + " · " + ((r.local_kept || []).length) + " local kept");
        } else { msg.push(tid + ": " + ((r && r.error) || "failed")); }
      }
      const tree = await this.api.get("/api/agents/tree").catch(() => null);
      const short = ref => (String(ref || "").split(/[:/]/).pop() || "default");
      const changed = [];
      ((tree && tree.agents) || []).forEach(a => {
        if (!a.session || before[a.session] === undefined) return;
        const was = before[a.session], now = a.model || "";
        if (was !== now) changed.push(a.id + "  " + short(was) + " → " + short(now));
      });
      const why = (changed.length
          ? (changed.length + " agent(s) changed · " + changed.slice(0, 8).join(" · ")
             + (changed.length > 8 ? " · …" : ""))
          : "already compliant — every agent in scope follows the policy")
        + "  ||  " + msg.join(" · ");
      genState(st, changed.length ? "ok" : "same", why);
      /* 2026-11-28 (operator: "nothing happens when I click the gear"): the result was
         only a tiny ✓/= glyph. An explicit toast makes every click acknowledge itself. */
      toast(changed.length
        ? ("model policy: " + changed.length + " agent(s) updated")
        : "model policy: already compliant — nothing to change");
      this.refresh();
    } finally {
      if (btn){ btn.disabled = false; btn.classList.remove("gen-busy"); btn.removeAttribute("aria-busy"); }
    }
  }

  /* 9f016c066b20: ref is a single panel key (alone, full height) or "view:<id>"
     (up to 3 panels side by side). The stacked "All" board is gone. */
  _storedViews(){
    let vs = null;
    try { vs = JSON.parse(localStorage.getItem("orbit_views_v1") || "null"); } catch (e){ vs = null; }
    return (Array.isArray(vs) && vs.length) ? vs : null;
  }
  loadViews(){
    let vs = this._storedViews();
    if (!vs) vs = [{id: "v-desk", name: "Desk", panels: ["agents", "jobs", "org", "const"]}];
    vs = vs.map(v => ({
      id: String((v && v.id) || ("v-" + Math.floor(Math.random() * 1e9))),
      name: String((v && v.name) || "View").slice(0, 40),
      panels: ((v && v.panels) || []).filter(p => this.PANELS.includes(p)).slice(0, 6)
    })).filter(v => v.panels.length)
      /* 2026-11-08 (operator): "the attached shall be the default format of the Desk
         view" — Agents | Jobs | Org chart | Constellation in ONE row. A Desk view that
         is still the untouched three-panel seed is upgraded; a view the operator built
         by hand is left alone. */
      .map(v => (v.id === "v-desk" && v.panels.join(",") === "agents,jobs,org")
        ? Object.assign({}, v, {panels: ["agents", "jobs", "org", "const"]}) : v);
    if (!vs.length) vs = [{id: "v-desk", name: "Desk", panels: ["agents", "jobs", "org", "const"]}];
    return vs;
  }
  /* 2026-11-01: the views are SERVER state (`/api/orbit/views` → data/orbit_views.json).
     localStorage stays the instant first paint, because it is per ORIGIN (http :8790,
     https :8791, LAN vs Tailscale) and made a view built on one entry point look
     "reset" on another. The server wins as soon as it answers; a browser that has views
     but no server document yet pushes its copy up once (the migration). */
  async hydrateViews(){
    let doc = null;
    try { doc = await this.api.get("/api/orbit/views"); } catch (e) { return; }
    if (!doc || !Array.isArray(doc.views) || !doc.views.length) return;
    const seed = (doc.views[0].panels || []).join(",");
    const virgin = !doc.revision && doc.views.length === 1 && doc.views[0].id === "v-desk"
      && (seed === "agents,jobs,org" || seed === "agents,jobs,org,const");
    const local = this._storedViews();
    if (virgin && local) { this.saveViews(); return; }   // first run after this change
    const before = (doc.views || []).map(v => (v.panels || []).join(",")).join("|");
    const views = doc.views.map(v => ({id: String(v.id), name: String(v.name || "View").slice(0, 40),
      panels: (v.panels || []).filter(p => this.PANELS.includes(p)).slice(0, 6)}))
      .filter(v => v.panels.length)
      // 2026-11-08: same upgrade as loadViews — the stored seed gains Constellation.
      .map(v => (v.id === "v-desk" && v.panels.join(",") === "agents,jobs,org")
        ? Object.assign({}, v, {panels: ["agents", "jobs", "org", "const"]}) : v);
    if (!views.length) return;
    this.views = views;
    // the 4-panel Desk seed replaced the 3-panel one: write the upgrade back once, so
    // every entry point (LAN, Tailscale, https) opens the same Desk.
    if (before !== views.map(v => v.panels.join(",")).join("|")) this.saveViews();
    this.renderViewList();
    this._markSync(true);
    const want = String(doc.active || "");
    const active = this.findView(want.replace("view:", "")) ? want : ("view:" + this.views[0].id);
    if (!this.embedPanel) this.applyView(active);
  }
  saveViews(){
    // The embedded panel window is a guest: it must not rewrite the server's view
    // (the Control tab owns that state).
    if (this.embedPanel) return;
    try { localStorage.setItem("orbit_views_v1", JSON.stringify(this.views)); } catch (e){ /* private mode */ }
    clearTimeout(this._saveT);
    this._saveT = setTimeout(() => {
      try {
        this.api.post("/api/orbit/views", {views: this.views, active: this.view})
          .then(r => this._markSync(!!(r && !r.error), r && r.error))
          .catch(e => this._markSync(false, String(e).slice(0, 90)));
      } catch (e) { this._markSync(false, String(e).slice(0, 90)); }
    }, 400);
  }
  /* The operator asked "dove sono salvate le config utente grafiche?" — so the answer
     is on screen and it tells the truth when the write fails (then the browser copy is
     the ONLY copy and a restart on another entry point loses it). */
  _markSync(ok, err){
    this._syncOk = ok;
    const el = $("viewStore"); if (!el) return;
    el.classList.toggle("bad", !ok);
    el.textContent = ok ? "saved on the server" : "not saved · browser only";
    if (!ok) el.title = "the server refused the write: " + (err || "offline") +
      " — this browser keeps the only copy";
  }
  findView(id){ return this.views.find(v => v.id === id); }
  activeView(){
    if (!this.view || this.view.indexOf("view:") !== 0) return null;
    return this.findView(this.view.slice(5)) || null;
  }
  isPanelVisible(key){
    const p = document.querySelector('section.panel[data-panel="' + key + '"]');
    return !!(p && !p.hidden);
  }
  renderViewList(){
    const box = $("viewList"); if (!box) return;
    box.innerHTML = "";
    this.views.forEach(v => {
      const b = document.createElement("button");
      b.dataset.cview = v.id;
      b.textContent = "▦ " + v.name;
      b.title = v.panels.map(p => this.PANEL_LABEL[p]).join(" · ") || "empty view";
      if (this.view === "view:" + v.id) b.setAttribute("aria-current", "page");
      b.onclick = () => this.applyView("view:" + v.id);
      box.appendChild(b);
    });
  }
  paintViewBar(){
    const v = this.activeView();
    if ($("viewName")) $("viewName").textContent = v ? v.name : "—";
    const sel = $("viewAddPanel");
    if (sel && v){
      const rest = this.PANELS.filter(p => !v.panels.includes(p));
      sel.innerHTML = rest.map(p => '<option value="' + p + '">＋ ' + esc(this.PANEL_LABEL[p]) + '</option>').join("") ||
        '<option value="">view is full (3/3)</option>';
      sel.value = rest[0] || "";
    }
    // arrows at the edges do nothing — disable them so the affordance is honest.
    document.querySelectorAll(".vcols").forEach(s => {
      const key = s.parentElement && s.parentElement.parentElement.getAttribute("data-panel");
      const i = v ? v.panels.indexOf(key) : -1;
      s.querySelectorAll("button[data-vmove]").forEach(b => {
        b.disabled = !(v && ((b.getAttribute("data-vmove") === "-1" && i > 0) ||
          (b.getAttribute("data-vmove") === "1" && i >= 0 && i < v.panels.length - 1)));
      });
    });
  }
  async viewCreate(){
    const name = String((await uiAsk({title: "Name the new view",
      hint: "Up to 6 panels side by side.",
      value: "View " + (this.views.length + 1), placeholder: "view name"})) || "").trim().slice(0, 40);
    if (!name) return;
    const id = "v-" + Date.now().toString(36);
    this.views.push({id, name, panels: ["agents"]});
    this.saveViews(); this.renderViewList();
    this.applyView("view:" + id);
  }
  async viewRename(){
    const v = this.activeView(); if (!v) return;
    const name = String((await uiAsk({title: "Rename view", value: v.name,
      placeholder: "view name"})) || "").trim().slice(0, 40);
    if (!name) return;
    v.name = name; this.saveViews(); this.renderViewList(); this.paintViewBar();
  }
  async viewDelete(){
    const v = this.activeView(); if (!v) return;
    if (this.views.length <= 1){ toast("keep at least one view", "err"); return; }
    if (!(await uiConfirm("Delete view '" + v.name + "'?", "",
      {okLabel: "delete", danger: true}))) return;
    this.views = this.views.filter(x => x.id !== v.id);
    this.saveViews(); this.renderViewList();
    this.applyView("view:" + this.views[0].id);
  }
  /* 2026-11-08: the column ratios are keyed by INDEX (`vrat:<view>:<row>:<col>`), so
     adding, removing or reordering a panel re-points them at a different panel — after
     the Desk view gained Constellation the saved 0.02 put the FIRST panelled column
     out of shape and squeezed Jobs to 32px (header only). Drop the view's saved shape
     with its panel list; the layout falls back to an even share, the same rule a
     freshly created view uses. */
  _dropRatios(vid){
    const pre = "vrat:" + (vid ? ("view:" + vid) : this.view) + ":";
    const preH = "vrowh:" + (vid ? ("view:" + vid) : this.view) + ":";
    try {
      const s = JSON.parse(localStorage.getItem("orbit_layout_v2") || "{}");
      let hit = false;
      Object.keys(s).forEach(k => {
        if (k.indexOf(pre) === 0 || k.indexOf(preH) === 0){ delete s[k]; hit = true; }
      });
      if (hit) localStorage.setItem("orbit_layout_v2", JSON.stringify(s));
    } catch (e){ /* private mode */ }
  }
  viewAddPanel(key){
    const v = this.activeView(); if (!v || !key) return;
    if (v.panels.includes(key)) return;
    if (v.panels.length >= 6){ toast("a view holds at most 6 panels side by side", "err"); return; }
    v.panels.push(key); this._dropRatios(); this.saveViews(); this.applyView(this.view);
  }
  viewRemove(key){
    const v = this.activeView(); if (!v) return;
    v.panels = v.panels.filter(p => p !== key);
    if (!v.panels.length) v.panels = ["agents"];
    this._dropRatios(); this.saveViews(); this.applyView(this.view);
  }
  viewMove(key, dir){
    const v = this.activeView(); if (!v) return;
    const i = v.panels.indexOf(key), j = i + dir;
    if (i < 0 || j < 0 || j >= v.panels.length) return;
    const t = v.panels[i]; v.panels[i] = v.panels[j]; v.panels[j] = t;
    this._dropRatios(); this.saveViews(); this.applyView(this.view);
  }
  applyView(name){
    let view = String(name || ""), v = null;
    if (view.indexOf("view:") === 0) v = this.findView(view.slice(5));
    if (v){ view = "view:" + v.id; }
    else if (!this.PANELS.includes(view)){ view = "view:" + this.views[0].id; v = this.views[0]; }
    const _prev = this.view;
    this.view = view;
    /* 2026-11-16 (operator): hosted as ONE panel, the HOST owns the tab strip. A menu
       that switches the visible panel here (org ▸ Constellation, an agent ▸ Jobs …) must
       move the host's tabs too, or the window keeps naming the panel it no longer shows.
       Only a real change is announced, so the boot switch never fights the host. */
    if (this.embedPanel && _prev && view !== _prev && /^(agents|jobs|org|const)$/.test(view)){
      try { window.parent.postMessage({ type: "longrun-panel-request", panel: view }, "*"); } catch (e) {}
    }
    const cols = !!v;
    const main = document.querySelector("main");
    if (main){ main.classList.toggle("view-one", !cols); main.classList.toggle("view-cols", cols); }
    const show = cols ? v.panels : [view];
    document.querySelectorAll("section.panel[data-panel]").forEach(p => {
      const key = p.getAttribute("data-panel");
      p.hidden = !show.includes(key);
      // a view orders its columns explicitly — DOM order is fixed
      // (agents, routines, jobs, org, const, feed), so pin the visual order.
      p.style.order = cols ? String(show.indexOf(key)) : "";
    });
    document.querySelectorAll("main .grid2").forEach(row => {
      const kids = [...row.querySelectorAll("section.panel[data-panel]")];
      row.hidden = kids.length > 0 && kids.every(k => k.hidden);
    });
    // the rail highlight lives HERE, next to the hiding — one decider.
    document.querySelectorAll("#deckRail button[data-view]").forEach(b => {
      if (b.dataset.view === view) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    if ($("viewBar")) $("viewBar").hidden = !cols;
    this.renderViewList();
    if (cols) this.paintViewBar();
    this._layoutViewCols();
    if (!this.embedPanel) try { localStorage.setItem("orbit_view_v1", view); } catch (e){ /* private mode */ }
    // a lone panel or fresh columns take viewport heights (org/constellation
    // canvases size from their box) — tell resize listeners to re-fit.
    try { window.dispatchEvent(new Event("resize")); } catch (e){}
    /* 2026-12-02 (operator: "selecting … AGENT panel, some agents doesnt align other
       sheets to that agent, org, constellation (map)"): the ONE selection must be
       VISIBLE on whatever sheet is being shown. Switching to Org centres the selected
       node, to Map focuses that agent's cluster. Before this, the highlight existed
       but the sheet you opened stayed on its own camera. */
    const _sel = (this.agents && this.agents.focusSid) || "";
    if (_sel) {
      if (show.includes("org") && this.org) { try { this.org.selectNode(_sel, true); } catch (_) {} }
      if (show.includes("const") && this.tac
          && !(this.tac.focus && this.tac.focus.session === _sel && this.tac.mode === "agent")) {
        try { this.tac.selectSession(_sel); } catch (_) {}
      }
    }
  }
  /* 9492d704b44e: view layout is an explicit rows × columns grid (the pattern used by
     docked dashboards / editor split views). Panels are chunked into rows of
     N columns, N = how many ≥280px columns the deck currently fits, so when a
     panel wraps to the next row it fills that row's width. Column widths are
     stored as per-row RATIOS (not px) → drags are reversible and scale with
     the window; the structure can always flow back to the first row. Row
     heights resize per ROW via a horizontal splitter between rows. Mobile
     (≤1200px) keeps the plain vertical stack. */
  _layoutViewCols(){
    const main = document.querySelector("main");
    const deck = main ? main.querySelector(".deckBody") : null;
    // idempotent rebuild: restore every panel home FIRST (a marker comment
    // pins its original slot — panels must never be destroyed with the row),
    // THEN drop the row containers. v626.1: the previous version removed the
    // rows first, so any re-entrant applyView (boot, poll, resize) destroyed
    // the desk panels entirely.
    document.querySelectorAll("section.panel[data-panel]").forEach(p => {
      if (p._vmark){
        try { p._vmark.parentElement.insertBefore(p, p._vmark); } catch (_){}
        p._vmark.remove(); delete p._vmark;
      }
      p.style.order = ""; p.style.flex = ""; p.style.flexBasis = "";
    });
    document.querySelectorAll(".vrow,.rz-vcol,.rz-vrow").forEach(el => el.remove());
    if (deck) deck.classList.remove("vrows");
    if (!main || !main.classList.contains("view-cols") || !deck) return;
    if (window.matchMedia("(max-width:1200px)").matches) return; // mobile stack
    const vis = [...document.querySelectorAll("section.panel[data-panel]")].filter(p => !p.hidden);
    if (!vis.length) return;
    // v626.3: chunk rows in the VIEW's panel order (the ◀ ▶ arrows rewrite
    // v.panels) — DOM order is fixed by the markup, so without this sort a
    // moved panel snapped back to its markup position and the arrows died.
    const vcur = this.view.indexOf("view:") === 0 ? this.findView(this.view.slice(5)) : null;
    if (vcur) vis.sort((a, b) => vcur.panels.indexOf(a.dataset.panel) - vcur.panels.indexOf(b.dataset.panel));
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem("orbit_layout_v2") || "{}"); } catch (_) {}
    /* 2026-11-09: the official default Desk keeps the operator-approved proportions
       (Agents 25 · Jobs 15 · Org chart 36 · Constellation 24). Both earlier defaults —
       the "agents ≥ 40%" bias and the one-day equal split — wrote THEIR ratios into
       this store, so an inherited shape survived the rule change. Drop the saved desk
       ratios ONCE (one flag, not per view) and WRITE the trimmed store back, so the
       official default applies; the operator's own drags still save. The eq_v1 flag
       of the equal day is dead weight — remove it too. */
    if (!localStorage.getItem("orbit_desk_def_v1")){
      Object.keys(saved).forEach(k => { if (k.indexOf("vrat:view:v-desk:") === 0) delete saved[k]; });
      try { localStorage.removeItem("orbit_desk_eq_v1");
        localStorage.setItem("orbit_desk_def_v1", "1");
        localStorage.setItem("orbit_layout_v2", JSON.stringify(saved)); } catch (_) {}
    }
    /* 2026-11-08: a column below 5% is not a layout — it is a panel squeezed by ratios
       that were saved for a DIFFERENT panel list (see `_dropRatios`). Drop the view's
       shape so every column shares the row again. */
    const _pre = "vrat:" + this.view + ":";
    if (Object.keys(saved).some(k => k.indexOf(_pre) === 0 && saved[k] < 0.05)){
      Object.keys(saved).forEach(k => { if (k.indexOf(_pre) === 0) delete saved[k]; });
      try { localStorage.setItem("orbit_layout_v2", JSON.stringify(saved)); } catch (_) {}
    }
    const minCol = 280;
    const ncols = Math.max(1, Math.min(vis.length, Math.floor(Math.max(minCol, deck.clientWidth - 12) / minCol) || 1));
    this._vlastNCols = ncols;
    deck.classList.add("vrows");
    const rows = [];
    for (let i = 0; i < vis.length; i += ncols) rows.push(vis.slice(i, i + ncols));
    rows.forEach((rowPanels, r) => {
      const row = document.createElement("div");
      row.className = "vrow";
      const h = saved["vrowh:" + this.view + ":" + r];
      if (h) { row.style.height = h + "px"; row.style.flex = "0 0 auto"; }
      // 4ba7e14e7c7f: a ratio set written by the OLD drag math does not add up to 1
      // (measured: 16.6 + 15.7 + 18.3 + 83.3 = 133.8%), so it is corrupt, not a
      // shape anybody chose — fall back to equal shares instead of reproducing
      // it. A valid set is kept as it is.
      let ratios = rowPanels.map((p, c) => this._vcolRatio(saved, r, c, rowPanels));
      const rsum = ratios.reduce((a, b) => a + b, 0);
      if (rsum < 0.9 || rsum > 1.1) ratios = this._deskDefault(rowPanels);
      // 2026-11-09 (operator, with screenshot): the fallback shape of the official
      // Desk is the operator-approved proportions (_deskDefault) — not 1/n and not
      // the old "agents ≥ 40%" bias; the operator's own drags still save their ratios.
      rowPanels.forEach((p, c) => {
        if (!p._vmark){
          p._vmark = document.createComment("vslot:" + (p.dataset.panel || ""));
          p.parentElement.insertBefore(p._vmark, p);
        }
        row.appendChild(p);
        // 4ba7e14e7c7f: GROW factors, not basis percentages. A percentage basis is a
        // share of the row that does NOT know about the gaps and the 5px
        // splitters, so any saved set (even 4 × 25%) overflowed the deck and a
        // stale drag could hand ONE panel 83% — the last panel then ran past
        // the right border instead of ending on it (operator: "la fine
        // dell'ultimo RH panel non si allinea al bordo esterno"). Grow factors
        // are normalised by the flexbox itself: whatever is saved, the row
        // always ends exactly on the deck border and every panel keeps its
        // share.
        p.style.flex = ratios[c] + " 1 0";
      });
      deck.appendChild(row);
      rowPanels.forEach((p, c) => {
        if (c + 1 >= rowPanels.length) return;
        const A = rowPanels[c], B = rowPanels[c + 1];
        const sp = document.createElement("div");
        sp.className = "rz-vcol"; sp.title = "drag to resize these columns";
        row.insertBefore(sp, B);
        sp.addEventListener("pointerdown", (e) => {
          e.preventDefault();
          try { sp.setPointerCapture(e.pointerId); } catch (_) {}
          const rowW = row.getBoundingClientRect().width;
          const a0 = A.getBoundingClientRect().width, b0 = B.getBoundingClientRect().width;
          const x0 = e.clientX;
          const move = (ev) => {
            const dx = ev.clientX - x0;
            const a = Math.min(rowW - 180, Math.max(180, a0 + dx));
            const b = Math.max(180, b0 - (a - a0));
            // 4ba7e14e7c7f: the two dragged panels get their new width as grow factors
            // in PIXELS of this row; the untouched panels freeze at their
            // current width so the row keeps ending on the deck border (a
            // percentage basis grew the sum past 100% and pushed the last
            // panel off the right edge).
            rowPanels.forEach(p => {
              if (p !== A && p !== B) p.style.flex = p.getBoundingClientRect().width + " 1 0";
            });
            A.style.flex = a + " 1 0";
            B.style.flex = b + " 1 0";
          };
          const up = () => {
            sp.removeEventListener("pointermove", move); sp.removeEventListener("pointerup", up);
            this._saveRowRatios(r, rowPanels, row);
          };
          sp.addEventListener("pointermove", move); sp.addEventListener("pointerup", up);
        });
      });
    });
    // 9492d704b44e: horizontal splitter BETWEEN rows — resizes the whole ROW above,
    // not any single panel (a wrapped panel makes its own row).
    for (let r = 0; r + 1 < rows.length; r++){
      const rowA = rows[r][0].parentElement, rowB = rows[r + 1][0].parentElement;
      const sp = document.createElement("div");
      sp.className = "rz-vrow"; sp.title = "drag to resize this row";
      deck.insertBefore(sp, rowB);
      sp.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        try { sp.setPointerCapture(e.pointerId); } catch (_) {}
        const h0 = rowA.getBoundingClientRect().height, y0 = e.clientY;
        const move = (ev) => {
          const h = Math.max(220, Math.min(3000, h0 + (ev.clientY - y0)));
          rowA.style.flex = "0 0 auto";   // b393ef4ac309: an explicit height beats the share
          rowA.style.height = h + "px";
        };
        const up = () => {
          sp.removeEventListener("pointermove", move); sp.removeEventListener("pointerup", up);
          try {
            const s = JSON.parse(localStorage.getItem("orbit_layout_v2") || "{}");
            s["vrowh:" + this.view + ":" + r] = Math.round(rowA.getBoundingClientRect().height);
            localStorage.setItem("orbit_layout_v2", JSON.stringify(s));
          } catch (_) {}
        };
        sp.addEventListener("pointermove", move); sp.addEventListener("pointerup", up);
      });
    }
    // window resize: re-flow when the number of columns that fit changes
    if (!this._vresizeBound){
      this._vresizeBound = true;
      let t = null;
      window.addEventListener("resize", () => {
        clearTimeout(t);
        t = setTimeout(() => {
          const m = document.querySelector("main");
          const d = m && m.classList && m.classList.contains("view-cols") ? m.querySelector(".deckBody") : null;
          if (!d) return;
          // 2026-11-15: crossing DOWN into the single-column deck must remove an
          // existing rows layout (its inline row heights / grow factors would keep
          // squeezing the panels side by side). Reset the memo so crossing back up
          // rebuilds the columns.
          if (window.matchMedia("(max-width:1200px)").matches) {
            if (d.classList.contains("vrows")) this._layoutViewCols();
            this._vlastNCols = 0;
            return;
          }
          // v626.2: count VISIBLE panels live — the closure's `vis` goes stale
          // after switching views, which would mis-size the re-flow.
          const n = [...document.querySelectorAll("section.panel[data-panel]")].filter(p => !p.hidden).length;
          const c = Math.max(1, Math.min(n, Math.floor(Math.max(minCol, d.clientWidth - 12) / minCol) || 1));
          if (c !== this._vlastNCols) this._layoutViewCols();
        }, 150);
      });
    }
  }
  /* 2026-11-09 (operator, with screenshot: "queste devono essere il layout della desk
     view ufficiale di default … con queste proporzioni di width tra le 4 panel"): the
     official default Desk keeps THESE proportions — Agents 25 · Jobs 15 · Org chart 36 ·
     Constellation 24 — measured off the operator's screenshot (the dragged shape the
     operator approved; a board needs a wide Org chart and a slim Jobs rail). It is the
     FALLBACK only: a saved drag always wins, any other row shape or view keeps the
     equal share 1/n. The previous defaults — the "agents ≥ 40%" bias (809e302) and the
     one-day equal split — are both gone. */
  _deskDefault(rowPanels){
    if (rowPanels.length === 4 &&
        rowPanels.map(p => p.dataset.panel).join(",") === "agents,jobs,org,const"){
      return [0.25, 0.15, 0.36, 0.24];
    }
    return rowPanels.map(() => 1 / rowPanels.length);
  }
  _vcolRatio(saved, r, c, rowPanels){
    const v = saved["vrat:" + this.view + ":" + r + ":" + c];
    if (typeof v === "number" && v > 0 && v < 1) return v;
    return this._deskDefault(rowPanels)[c];
  }
  _saveRowRatios(r, rowPanels, row){
    try {
      // 4ba7e14e7c7f: ratios are shares of the columns' own total (not of the row,
      // which also contains the gaps + splitters), so they always sum to 1 and
      // the saved shape matches what is on screen.
      const widths = rowPanels.map(p => p.getBoundingClientRect().width);
      const total = widths.reduce((a, b) => a + b, 0) || 1;
      const s = JSON.parse(localStorage.getItem("orbit_layout_v2") || "{}");
      rowPanels.forEach((p, c) => {
        s["vrat:" + this.view + ":" + r + ":" + c] = Math.max(0.02, widths[c] / total);
      });
      localStorage.setItem("orbit_layout_v2", JSON.stringify(s));
    } catch (_) {}
  }
  async createTeam(){
    // JAG-2.0: create a team from the deck, persisted via the teams backend.
    // JAG-536: the description is now a first-class field — Architect reads it
    // together with the name to pick the icon, and it was unreachable from here.
    const name = $("tmNewName").value.trim();
    if (!name){ toast("give the team a name", "err"); return; }
    const description = ($("tmNewDesc").value || "").trim();
    const sel = $("tmNewIcon");
    const symbol = sel ? (sel.value || "") : "";
    const opt = (sel && sel.selectedOptions && sel.selectedOptions[0]) || null;
    // 64dc10710223: only an OPERATOR-chosen swatch is explicit — an untouched one only mirrors the
    // palette and would override the colour Architect picks from the name/purpose.
    const sw = $("tmNewColor");
    const color = ((sw && sw.dataset.touched && sw.value) || "")
      || ((symbol && opt && opt.dataset.color) || "");
    const r = await this.api.post("/api/teams", { name,
      description: description || undefined,
      symbol: symbol || undefined, color: color || undefined });
    if (!r || !r.ok){ toast((r && r.error) || "could not create team", "err"); return; }
    $("tmNewName").value = ""; $("tmNewDesc").value = "";
    if (sel) sel.value = "";
    this.refresh();
  }
  openAgent(aid){
    // RH-20: an identity-only row carries its A<n> in `agent`, not in `id` — resolve
    // both, so the ↗ button works for every session the table lists.
    const a = (this.lastAgents || []).find(x => x.id === aid || x.agent === aid);
    if (a) this.tac.gotoAgent(a);
  }
  /* JAG-2.9: select ONE session everywhere it is visible — the AGENTS row (persistent
     .rowsel, its team group revealed and scrolled into view) and the org chart node
     (.sel, remembered across the 5s poll). Used by the Sessions rail menu: this is
     the ONE explicit "take me there", so it keeps scroll=true on both sides (5bbfde468f54). */
  focusAgentSession(sid){
    if (!sid || !this.agents) return;
    this.agents.focusAgent(sid, true);
    if (this.org) this.org.selectNode(sid, true);
  }
  /* 2026-12-02: the SILENT half of focusAgentSession — the SAME one selection, but
     scroll=false, so a mere cross-panel pick (a constellation node, a job row) never
     yanks the other panel's camera and never switches the view. */
  selectAgentSession(sid){
    if (!sid || !this.agents) return;
    this.agents.focusAgent(sid, false);   // onHighlight cascades to org + constellation, silently
  }
  refresh(){
    if (this._refreshInFlight) {
      this._refreshAgain = true;
      return this._refreshInFlight;
    }
    this._refreshInFlight = Promise.resolve().then(async () => {
      try {
        do {
          this._refreshAgain = false;
          await this._refreshOnce();
        } while (this._refreshAgain);
      } finally {
        this._refreshInFlight = null;
      }
    });
    return this._refreshInFlight;
  }
  /* 2026-12-12 (operator: the hosted panel "flickers before stabilizing"): opening
     the window sends show-panel + scope-session + scope-filter in ONE burst, and the
     last two each asked for a full refresh. `refresh()` collapses CONCURRENT calls,
     but a burst that arrives a tick apart still painted twice in a row. One short
     window turns the burst into a single paint. */
  requestRefresh(){
    if (this._rfDebounce) return;
    this._rfDebounce = setTimeout(() => {
      this._rfDebounce = null;
      try { this.refresh(); } catch (_) {}
    }, 80);
  }
  async _refreshOnce(){
    const [tree, jobs, routines, models, sess, tms, wrote] = await Promise.all([
      this.api.get("/api/agents/tree").catch(() => null),
      this.api.get("/api/jobs").catch(() => null),
      this.api.get("/api/routines").catch(() => null),
      this.api.get("/api/orbit/models").catch(() => null),
      this.api.get("/api/orbit/sessions").catch(() => null),
      this.api.get("/api/teams").catch(() => null),
      // I-9: WHO wrote each agent's prompt (the automation ledger). A missing route
      // renders no badge — never a guessed one.
      this.api.get("/api/architect/writes").catch(() => null)
    ]);
    this.agents.written = (wrote && wrote.targets) || {};
    // 2026-11-16: the session-scoped Jobs panel also reads the in-session
    // subagent ledger (SJ<n>). Read-only, same session as the window.
    let sj = null;
    if (this.scopeSession) {
      try { sj = await this.api.get("/api/sessions/" + encodeURIComponent(this.scopeSession) + "/sj"); }
      catch (_) { sj = {jobs: []}; }
    }
    if (tms) this.teams = tms.teams || [];
    if (this.org) this.org.teams = this.teams;   // 64dc10710223: the org chart tints by team
    // JAG-536: the palette lives on the VIEW (it owns the picker), and it is the
    // palette the backend publishes — never a copy hardcoded in the browser.
    if (tms && tms.palette && tms.palette.length) this.agents.palette = tms.palette;
    this.agents.fillIconPicker();
    this.renderTeams();
    // JAG-339: the selected team scopes agents, org chart, jobs and constellation.
    // JAG-513: `__none__` = the stray agents (no team), the same bucket the AGENTS
    // table groups under "No team".
    const team = this.team;
    const inTeam = (a) => (!team || team === "ALL"
      || (team === "__none__" ? !((a.teams || []).length) : ((a.teams || []).includes(team))));
    const allRoutines = (routines && routines.routines) || [];
    // JAG-2.4: the roster is EVERY session, exactly like the Sessions page — a chat
    // does not need to be designated first. Designated agents carry an A-id; the rest
    // are listed as plain sessions (id null) and live in the "No team" bucket until
    // one is assigned, which designates it server-side.
    const designated = (tree && tree.agents) || [];
    const dsids = new Set(designated.map(a => a.session));
    const sessRows = (sess && sess.sessions) || [];
    // JAG-2.8: the prompt size comes from the SESSION roster (the tree does not carry
    // it), so attach it to both kinds of row — then the deck can mark a VOID prompt.
    const promptChars = {};
    sessRows.forEach(s => { promptChars[s.id] = s.prompt_chars; });
    designated.forEach(a => { a.prompt_chars = promptChars[a.session]; });
    // 2026-11-16 (operator): the manager reads its subordinates' context saturation
    // beside the role — the same value the Sessions rail paints on every row.
    const ctxBySid = {};
    sessRows.forEach(s => { ctxBySid[s.id] = s.ctx_pct; });
    designated.forEach(a => { a.ctx_pct = ctxBySid[a.session]; });
    const extras = sessRows.filter(s => !dsids.has(s.id))
      .map(s => ({session: s.id, id: null, agent: s.agent || null, undesignated: true, n: 1e9,
                  name: s.title || ("session " + String(s.id).slice(0, 6)),
                  role: "", model: s.model || "", teams: [], reports_to: null,
                  prompt_chars: s.prompt_chars, ctx_pct: s.ctx_pct, updated: s.updated || 0}));
    const pool = designated.concat(extras);
    // f853eef9ef04: status filters and the newest-first sort key are shared with the Sessions
    // rail — same panel state, same meaning. `hide empty` here means a VOID prompt
    // (the dot this table already flags), `running only` means a turn in flight.
    const fs = this.fs ? this.fs.get() : {hideEmpty: false, running: false};
    const running = new Set(sessRows.filter(s => s.running).map(s => s.id));
    const sessMeta = {};
    sessRows.forEach(s => { sessMeta[s.id] = s; });
    designated.forEach(a => { const m = sessMeta[a.session]; a.updated = m ? (m.updated || 0) : 0; });
    const keepStatus = (a) => (!fs.hideEmpty || a.prompt_chars !== 0)
      && (!fs.running || running.has(a.session));
    const dTree = tree ? Object.assign({}, tree, {agents: designated.filter(a => inTeam(a) && keepStatus(a))}) : null;
    const fTree = tree ? Object.assign({}, tree,
      {agents: designated.filter(a => inTeam(a) && keepStatus(a)).concat(extras.filter(a => inTeam(a) && keepStatus(a)))}) : null;
    const ids = new Set(designated.filter(inTeam).map(a => a.id));
    /* 2026-12-31 (operator, phone screenshot: "the Jobs board lists nothing" while its
       header read 62 jobs against the API's 88): with NO team chosen the deck scoped
       the list to the DESIGNATED agents' ids, so every job with `agents: []` (24 live)
       or naming a non-designated agent (2 live) silently vanished from the board AND
       from its count. The team filter applies ONLY to a real team choice; "ALL"/unset
       shows exactly the rows `GET /api/jobs` returned, so the panel count reconciles. */
    const teamScope = team && team !== "ALL";
    const fJobs = jobs ? {jobs: (jobs.jobs || []).filter(j =>
      !teamScope || (j.agents || []).some(x => ids.has(x)))} : null;
    const fRoutines = routines ? {routines: allRoutines.filter(r => !team || team === "ALL" || ids.has(r.agent))} : null;
    // 76f64a41f747: the SAME model printed as `deepseek/...` here and as
    // `openrouter:deepseek/...` in Settings ▸ Models — two shapes for one object
    // (operator: "il formato cambia da pannello a pannello"). The option text is
    // the canonical ref now, so both panels name a model the same way.
    const list = models ? ((models.providers) || []).reduce((acc, p) =>
      acc.concat((p.models || []).map(m => { const ref = m.ref || (p.id + ":" + m.id);
        return {ref: ref, label: ref}; })), []) : [];
    // 2026-11-08 (operator): the roster sentence that used to print here ("N sessions ·
    // M not in the org chart · K with an EMPTY prompt") is REMOVED — it cost a whole row
    // of the panel head to restate what the NO TEAM group and the prompt asterisk show.
    if (fTree) this.lastAgents = fTree.agents || [];
    this.agents.scope = team;
    // feat/automation-task-dialog: the task modal picks agent + model itself.
    try { this.routines.setLookups(pool, list); } catch (_) {}
    if (fTree) this.agents.render(fTree, list, running, tms ? tms.teams : null, designated, pool);
    if (dTree) this.org.render(dTree);
    if (this.scopeSession) {
      const _scopeRow = sessRows.find(s => s.id === this.scopeSession);
      this.jobs.setSession(this.scopeSession, (_scopeRow && _scopeRow.agent) || "");
    } else {
      this.jobs.setSession("", "");
      this.jobs.setScope("all");
    }
    if (fJobs) this.jobs.render(fJobs.jobs, sj);
    if (fRoutines) this.routines.render(fRoutines.routines);
    // JAG-297: the constellation is a docked panel — keep it fresh, but never
    // yank an open chat-extract popover out from under the user.
    const _markReady = () => { this._ready = true; };
    if (!$("constBody").querySelector(".cpop"))
      await this.tac.load(true, team).then(() => { try { this.tac.draw(); } catch (_) {} _markReady(); })
        .catch(() => _markReady());
    else _markReady();
  }
  async createJob(){
    const aim = $("jobGoal").value.trim(), assignee = $("jobTo").value;
    if (!aim || !assignee){ toast("a job needs an aim and someone to give it to", "err"); return; }
    const r = await this.api.post("/api/jobs", {aim, assignee});
    if (!r || !r.ok){ toast((r && r.error) || "create failed", "err"); return; }
    $("jobGoal").value = "";
    /* 2026-12-02 (operator: "no job appears when clicking +job"): a session-scoped
       panel filters the list to the session's agent, so a job given to ANOTHER
       agent was created and then vanished on the very next paint — a silent no-op.
       REVEAL what was just made (widen the scope when the new job is out of the
       current filter) and NAME it, never swallow it. */
    const job = (r && r.job) || {};
    if (job.id && this.jobs && !this.jobs._inScope(job)) this.jobs.setScope("all");
    toast("created " + (job.id || "job"));
    this.refresh();
  }
  async start(){
    $("led").classList.toggle("on", !!this.api.token);
    if (!this.api.token){
      const t = await uiAsk({title: "Longrun API token",
        hint: "Stored in localStorage.", secret: true, placeholder: "token"});
      if (t){ this.api.token = t.trim(); localStorage.setItem("sf_token", t.trim()); $("led").classList.add("on"); }
    }
    // JAG-295: every top-level link must carry the token, or it lands on a 401.
    // The fragment (e.g. #artifacts) is preserved so the tab still deep-links.
    document.querySelectorAll('header a[href^="/"]').forEach(link => {
      if (!this.api.token) return;
      const frag = (link.getAttribute("href") || "").split("#")[1];
      link.setAttribute("href", "/?token=" + encodeURIComponent(this.api.token)
        + (frag ? "#" + frag : ""));
    });
    this.refresh().then(() => { this._ready = true; }).catch(() => { this._ready = true; });
    this.feed.connect();
    setInterval(() => this.refresh(), 5000);
    this._watchBuild();
  }
  /* 09c53a1285a2: long-lived shell (installed PWA, pinned tab) vs a redeployed server.
     The /api/build fingerprint (JAG-362) already covered both shells but NO
     client polled it, so a fixed phone app silently ran yesterday's UI. Poll
     it; on drift show the header chip instead of auto-reloading (an auto
     reload could eat an in-progress edit). */
  _watchBuild(){
    const chip = $("buildChip");
    if (chip) chip.onclick = () => location.reload();
    let seen = null;
    const check = async () => {
      try {
        const r = await this.api.get("/api/build");
        const b = r && r.build;
        if (!b) return;
        if (seen === null) seen = b;
        else if (seen !== b && chip){ chip.hidden = false; }
      } catch (_) {}
    };
    check();
    setInterval(check, 60000);
  }
}
/* JAG-2.2: resizable panels (mouse + touch). Column splitters drag the row widths;
   a bottom grip on every panel drags its height. Sizes persist locally; the
   "reset layout" button restores defaults. */
function initPanels(){
  const LS = "orbit_layout_v2";
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(LS) || "{}"); } catch (_) {}
  const persist = () => { try { localStorage.setItem(LS, JSON.stringify(saved)); } catch (_) {} };
  const refit = () => window.dispatchEvent(new Event("resize"));

  document.querySelectorAll(".grid2 .rz-cols").forEach(sp => {
    const g = sp.parentElement;
    const key = "w:" + ((g.className.match(/grid2\s+(\w+)/) || [])[1] || "?");
    const f = saved[key];
    if (f != null) { g.style.setProperty("--cA", (f * 2).toFixed(3) + "fr"); g.style.setProperty("--cB", ((1 - f) * 2).toFixed(3) + "fr"); }
    sp.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      e.preventDefault();
      try { sp.setPointerCapture(e.pointerId); } catch (_) {}
      const rect = g.getBoundingClientRect();
      const x0 = (e.clientX - rect.left) / (rect.width || 1);
      let moved = false;
      const move = (ev) => {
        // 2026-12-03 (operator: a pressed edge must stay put): the divider follows the
        // DISTANCE TRAVELLED from the press, never the cursor's absolute X (that snapped
        // the boundary under the pointer with no drag at all), and only after 4px.
        if (!moved) {
          if (Math.abs(ev.clientX - e.clientX) < 4) return;
          moved = true;
        }
        let x = x0 + (ev.clientX - e.clientX) / (rect.width || 1);
        x = Math.min(0.85, Math.max(0.15, x));
        g.style.setProperty("--cA", (x * 2).toFixed(3) + "fr");
        g.style.setProperty("--cB", ((1 - x) * 2).toFixed(3) + "fr");
        saved[key] = x;
      };
      const up = () => { sp.removeEventListener("pointermove", move); sp.removeEventListener("pointerup", up); persist(); refit(); };
      sp.addEventListener("pointermove", move); sp.addEventListener("pointerup", up);
    });
  });

  /* ONE horizontal bar per row: resizing moves the whole row (Agents + Job, …).
     bb6b46322604: rows live inside .deckBody since the 7fe5458e44a9 rail (main > nav + .deckBody),
     so the old `main.wrap > .grid2` selector matched NOTHING and no grip was
     built — the stacked board silently lost its row resizing. */
  const rows = [...document.querySelectorAll("main .deckBody > .grid2, main.wrap > .grid2")];
  rows.forEach((row, i) => {
    const key = "row:" + i;
    if (saved[key]) row.style.height = saved[key] + "px";
    const bar = document.createElement("div");
    bar.className = "rz-row"; bar.title = "drag to resize this row's height";
    row.appendChild(bar);
    bar.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      try { bar.setPointerCapture(e.pointerId); } catch (_) {}
      const y0 = e.clientY, h0 = row.getBoundingClientRect().height;
      const move = (ev) => { const h = Math.max(140, h0 + (ev.clientY - y0)); row.style.height = h + "px"; saved[key] = Math.round(h); };
      const up = () => { bar.removeEventListener("pointermove", move); bar.removeEventListener("pointerup", up); persist(); refit(); };
      bar.addEventListener("pointermove", move); bar.addEventListener("pointerup", up);
    });
  });

  const rst = $("rzReset");
  if (rst) rst.onclick = () => {
    /* 2026-11-28 (operator: "nothing happens when I click reset"): on a default layout
       this was a silent no-op. Say whether anything was actually restored. */
    const had = Object.keys(saved).length > 0;
    saved = {}; persist();
    document.querySelectorAll(".grid2").forEach(g => { g.style.removeProperty("--cA"); g.style.removeProperty("--cB"); g.style.height = ""; });
    // 09c53a1285a2: view-column widths live on the panels + vcol:* keys — clear them too.
    // 9492d704b44e: ratio + row-height keys share the same storage.
    try {
      const s = JSON.parse(localStorage.getItem(LS) || "{}");
      Object.keys(s).forEach(k => {
        if (k.indexOf("vcol:") === 0 || k.indexOf("vrat:") === 0 || k.indexOf("vrowh:") === 0) delete s[k];
      });
      localStorage.setItem(LS, JSON.stringify(s));
    } catch (_) {}
    document.querySelectorAll("section.panel[data-panel]").forEach(p => { p.style.flex = ""; p.style.flexBasis = ""; });
    refit();
    toast(had ? "panel sizes reset to default" : "panel sizes are already at default");
  };
}
/* JAG-424: the Sessions view asks the deck to CIRCLE a task in the constellation
   (right-click a todo in the RH panel → "Show in constellation"). */
function focusConstellationNode(id, tries, sid){
  tries = tries || 0;
  if (id == null && !sid) return;
  // 9022704efa18: the RH panel sends the ACTIVE CHAT session id with the node. Pin that
  // session's constellation (it need not be a designated org agent) and focus it —
  // the id alone is ambiguous because every session numbers its nodes n1..nN.
  if (sid && window.__orbitApp && window.__orbitApp.tac) {
    try {
      window.__orbitApp.tac.ensureSession(sid).then(a => {
        /* 2026-12-12: the host always sends the active session with a node focus.
           That must SEED the agent view, never override a later choice: the await
           used to resolve ~2s after the operator picked "ALL" and yank the map back
           to one agent. Respect the explicit ALL scope. */
        if (a && window.__orbitApp.tac.mode !== "all") window.__orbitApp.tac.open(a, "agent");
      });
    } catch (_) {}
  }
  if (id == null) return;
  const key = String(id);
  const cssEsc = (window.CSS && CSS.escape) ? CSS.escape(key) : key;
  const sidEsc = sid ? ((window.CSS && CSS.escape) ? CSS.escape(String(sid)) : String(sid)) : "";
  // v657: the deck's SELECTED view may not show the Constellation panel at all —
  // then the postMessage was a no-op. Follow the jobs bridge (single shared
  // procedure): if the panel is hidden, add it to the selected view (when the
  // view has room), else switch to the single-panel const view.
  if (window.__orbitApp && !window.__orbitApp.isPanelVisible("const")) {
    try {
      const v = window.__orbitApp.activeView();
      if (v && v.panels.length < 6 && !v.panels.includes("const")) {
        window.__orbitApp.viewAddPanel("const");       // v657: "if not loaded, add it"
      } else {
        window.__orbitApp.applyView("const");
      }
    } catch (_) {}
  }
  let g = sidEsc ? document.querySelector('.cnode[data-id="' + cssEsc + '"][data-sid="' + sidEsc + '"]')
                 : document.querySelector('.cnode[data-id="' + cssEsc + '"]');
  if (!g){
    // the drawn label is "<agentId>.n<num>" — match by the id or its numeric tail
    // (same session only: a tail match across agents rings the wrong cluster).
    const tail = key.replace(/[^0-9]+/g, "");
    g = [...document.querySelectorAll(".cnode")].find(el => {
      if (sidEsc && el.getAttribute("data-sid") !== String(sid)) return false;
      const t = (el.textContent || "").trim();
      return t === key || (!!tail && t.endsWith(".n" + tail));
    });
  }
  if (!g && tries < 6){
    // the node may live in another agent's cluster — switch to the ALL view, retry.
    // 9022704efa18: never do that when the session is known (it would show the team board).
    if (tries === 0 && !sid){ const s = document.getElementById("constMode");
      if (s){ s.value = "all"; s.dispatchEvent(new Event("change")); } }
    setTimeout(() => focusConstellationNode(key, tries + 1, sid), 500);
    return;
  }
  if (!g) return;
  document.querySelectorAll(".cnode.focusring").forEach(el => el.classList.remove("focusring"));
  // v657: the relations TRAVEL with the node — its dep edges are drawn as sibling
  // <line class="clink"> at the same positions; ring every line that touches the
  // node's centre so the pattern+fallbacks are visible, not just the circle.
  document.querySelectorAll(".clink.focusring").forEach(el => el.classList.remove("focusring"));
  const cx = g.querySelector("circle"), r = cx ? cx.getAttribute("r") : 0;
  const nodeX = cx ? +cx.getAttribute("cx") : null, nodeY = cx ? +cx.getAttribute("cy") : null;
  document.querySelectorAll("#constSvg line.clink").forEach(ln => {
    if (nodeX == null) return;
    const x1 = +ln.getAttribute("x1"), y1 = +ln.getAttribute("y1");
    const x2 = +ln.getAttribute("x2"), y2 = +ln.getAttribute("y2");
    const near = (x, y) => Math.hypot(x - nodeX, y - nodeY) <= (Number(r) + 4);
    if (near(x1, y1) || near(x2, y2)) ln.classList.add("focusring");
  });
  clearTimeout(window.__relT);
  window.__relT = setTimeout(() =>
    document.querySelectorAll("#constSvg .clink.focusring").forEach(el => el.classList.remove("focusring")), 3200);
  void g.getBoundingClientRect();   // restart the animation even if already focused
  g.classList.add("focusring");
  try { g.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" }); } catch (_) {}
  clearTimeout(window.__focusT);
  window.__focusT = setTimeout(() => g.classList.remove("focusring"), 3200);
}
window.addEventListener("message", (e) => {
  const d = e.data || {};
  const app = window.__orbitApp;
  // 2026-11-16: the Sessions page hosts ONE panel in a reusable window. The host
  // owns the tabs and the active chat; this frame only renders the deck's own panel.
  if (d && d.type === "longrun-show-panel" && app) {
    try {
      const key = String(d.panel || "");
      if (app.PANELS.includes(key)) {
        try { closePopover(); } catch (_) {}   // a menu cannot outlive its panel
        app.applyView(key);
      }
    } catch (_) {}
    return;
  }
  if (d && d.type === "longrun-scope-session" && app) {
    try {
      app.scopeSession = String(d.session || "");
      app.requestRefresh();
    } catch (_) {}
    return;
  }
  if (d && d.type === "longrun-team-action" && app) {
    try {
      const tid = String(d.team || "");
      const x = Math.max(8, Math.min(Number(d.x) || 40, Math.max(8, window.innerWidth - 360)));
      const y = Math.max(8, Math.min(Number(d.y) || 48, Math.max(8, window.innerHeight - 240)));
      const ev = {clientX: x, clientY: y};
      app.applyView("agents");
      setTimeout(() => {
        try {
          if (d.action === "assign") app.agents.openAssignPicker(ev, tid);
          else app.agents.openTeamEdit(ev, tid);
        } catch (_) {}
      }, 80);
    } catch (_) {}
    return;
  }
  if (d && d.type === "longrun-agent-editor" && app) {
    try {
      const sid = String(d.session || "");
      const kind = String(d.kind || "name");
      const x = Math.max(8, Math.min(Number(d.x) || 40, Math.max(8, window.innerWidth - 360)));
      const y = Math.max(8, Math.min(Number(d.y) || 48, Math.max(8, window.innerHeight - 240)));
      const ev = {clientX: x, clientY: y};
      app.applyView("agents");
      app.focusAgentSession(sid);
      setTimeout(() => {
        try {
          const a = (app.lastAgents || []).find(x2 => x2.session === sid) ||
            ((app.agents.pool || []).find(x2 => x2.session === sid)) ||
            ((app.agents.roster || []).find(x2 => x2.session === sid)) ||
            {session: sid, id: null, name: "", role: "", model: "", reports_to: null,
             teams: [], prompt_chars: null};
          if (kind === "teams") app.agents.openTeamPicker(ev, a);
          else if (kind === "prompt") app.agents.openPrompt(a);
          else app.agents.openAgentEditor(ev, a, kind);
        } catch (_) {}
      }, 90);
    } catch (_) {}
    return;
  }
  if (d && d.type === "longrun-agents-action" && app) {
    try {
      const _act = String(d.action || "");
      // "new-job" lives in the Jobs panel; every other action lives in Agents.
      app.applyView(_act === "new-job" ? "jobs" : "agents");
      setTimeout(() => {
        try {
          const action = _act;
          if (action === "new-job") {
            if ($("jobGoal")) $("jobGoal").focus();
          } else if (action === "new-agent") {
            if ($("agAddBar") && $("agAddBar").hidden) $("agNewBtn").click();
            if ($("agNewName")) $("agNewName").focus();
          } else if (action === "new-team") {
            if ($("tmAddBar") && $("tmAddBar").hidden) $("tmNewBtn").click();
            if ($("tmNewName")) $("tmNewName").focus();
          } else if (action === "architect") {
            if ($("lraAutoBar") && $("lraAutoBar").hidden) $("lraAutoBtn").click();
            if ($("lraAutoInp")) $("lraAutoInp").focus();
          } else if (action === "policy" && $("agPolicy")) {
            $("agPolicy").click();
          }
        } catch (_) {}
      }, 80);
    } catch (_) {}
    return;
  }
  /* 2026-11-16 (operator): the Sessions funnel drives this deck while it is hosted
     there — "they are all synchronized in orbit … no duplications". The state lands
     in this app's own FilterSort, and `refresh()` scopes agents, jobs, routines, the
     org chart and the constellation by `this.team` + `fs.get()`, exactly as the
     Control tab does. No second filter object is created. */
  if (d && d.type === "longrun-scope-filter" && app) {
    try {
      const st = d.state || {};
      if (app.fs) app.fs.setSilent(st);
      if (typeof st.team === "string") app.team = st.team;
      if (app.agents) {
        if (st.sort) app.agents.sort = st.sort;
        if (st.dir) app.agents.dir = st.dir;
      }
      app.requestRefresh();
    } catch (_) {}
    return;
  }
  if (d && d.type === "longrun-focus-node") focusConstellationNode(d.id, 0, d.session);
  /* b45a709c376e: the Sessions Plan panel hands us a job id — expand + ring that job
     in the Jobs panel (single shared bridge, no second truth). */
  if (d && d.type === "longrun-focus-job" && window.__orbitApp && window.__orbitApp.jobs) {
    try {
      /* single-panel view or custom view hiding Jobs: switch to it so the job
         is visible; a view already showing Jobs never steals the layout. */
      if (window.__orbitApp && !window.__orbitApp.isPanelVisible("jobs")) {
        window.__orbitApp.applyView("jobs");
      }
      window.__orbitApp.jobs.focusJob(d.id);
    } catch (_) {}
  }
  // JAG-2.9: the Sessions rail's "Show in organigram" hands us a session id —
  // select that agent in the AGENTS table AND in the org chart, and keep it.
  // 2026-12-02: the HOST also sends this on every tab switch, with the CHAT session;
  // it must only SEED an empty selection, or it would override the row the operator
  // clicked in the Agents panel (the "doesn't align to that agent" report). An
  // explicit "show in organigram" carries `force:true`.
  // 2026-12-04 (operator: *"selecting sessions doesn't select automatically the agent
  // box in organigram"*): a session CHANGE in the host carries `silent:true` — follow it
  // ALWAYS, but without moving the camera (highlight + AGENTS row, 5bbfde468f54).
  if (d && d.type === "longrun-focus-agent" && window.__orbitApp) {
    try {
      const app = window.__orbitApp;
      if (d.silent) app.selectAgentSession(d.session);
      else if (d.force || !(app.agents && app.agents.focusSid)) app.focusAgentSession(d.session);
    } catch (_) {}
  }
});
window.addEventListener("DOMContentLoaded", () => {
  window.__orbitApp = new OrbitApp(); window.__orbitApp.start(); initPanels();
});

// M4: module exports
export { OrbitApp, initPanels, focusConstellationNode };
