/* JAG-157: switch the active session and adapt ALL session-scoped state
   (workspace/editor, todo/plan, model). Used by the rail and the palette. */

// M3: cross-module imports
import { $, _inspVisible, curAns, curJob, curThink, sessionId, R, setSessionId, setCurJob, setCurAns, setCurThink, iconHTML, uiIcon} from './01-core.js';
import { scroll } from './03-pwa.js';
import { _draftSwap, _forgetChatScrollState, _pruneChatScrollState, _pruneDraftState, _pruneTodoOpenState, _saveChatScrollState } from './04-toolcards.js';
import { _attachSwap, _resetChatTree, _syncAttachmentBusyUI, flushQueue, renderQueue } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api, loadSlashCatalog } from './08-slash-send.js';
import { loadHistory, newSession, newSessionIn, openRewindDlg, resetChat } from './10-session-actions.js';
import { ctxNa, loadCosts, loadCtx, loadRole } from './11-context-costs.js';
import { compactNow } from './12-settings.js';
import { _docBarForget, goalForget, _goalVerdictOpen, _showAgentInOrganigram, curRunId, graph, loadDocBar, loadGoal, loadPlan, setCurRunId, setGraph, _setGoalVerdictOpen} from './13-plan-goal.js';
import { _ensureAvailableModel, _sessList, _sessModel, _sessPath, _sessTitle, modelLabel, _setSessList} from './14-models-approvals.js';
import { _actSeed, _namingBtn, _namingEpoch, _namingSeen, _runningEpoch, _runningSeen, _saveUnread, attachIfRunning, clearDone, closeAside, compactBarClear, doneSessions, namingSessions, refreshSendBtn, renderRuns, runningSessions, setRunning, turnSSE, updateDoneTitle } from './15-feed.js';
import { confirmDelete, loadRules, uiAsk, uiConfirm } from './16-tools-panels.js';
import { SPARK_SVG, openSettings, scheduleDiagnosticsRefresh } from './17-settings-window.js';
import { _loadBgJobs, cbStatus } from './18-inspector.js';
import { _kbSyncCurrent, _placeMenu, _pv, _pvCopy, _uiZoom, esc, openSessionNotebook } from './19-knowledge-docs.js';
import { _gitForget, _gitOpen, loadEdits, loadGit } from './20-git.js';
import { _DP, _activeTitle, _dpPaint, _dpPostAgent, _dpPostAgentsAction, _dpPostTeam, _dpSend, _ensureDeckPanel, _paintRailToggle, _sessFs, renderChatHead, updateSessBadge, _setActiveTitle} from './23-layout-boot.js';

/* Perf (2026-12-08): a session switch used to fire ~31 requests up front. The transcript,
   the rail and the composer meter are what the operator waits for; the side panels (role,
   rules, plan, costs, goal, bg strip, slash catalog) can fill ONE idle tick later without
   changing any outcome. Coalesced + sid-guarded: a newer switch cancels a stale fill.
   The plan/spec bar is NOT deferred — see selectSession (its reset must be synchronous).

   Measured 2026-12-08 (live trace on a 131-session store): the panel fan-out saturates the
   single-GIL server — `/api/approvals` 1.7 s, `/api/slash` 0.8 s, the graph 0.7 s when they
   run together, against 40 ms for the transcript's own fetch when idle. So the fill now
   starts AFTER the transcript's loadHistory() has painted (not on a bare timer) and runs in
   two waves, which keeps the transcript's request first in line. */
let _sessPanelsT = null, _sessPanelsT2 = null;
function _loadSessionPanels(sid) {
  if (_sessPanelsT) { clearTimeout(_sessPanelsT); _sessPanelsT = null; }
  if (_sessPanelsT2) { clearTimeout(_sessPanelsT2); _sessPanelsT2 = null; }
  const safe = fn => { try { fn(); } catch (e) {} };
  _sessPanelsT = setTimeout(() => {
    _sessPanelsT = null;
    if (sid !== sessionId) return;   // superseded by a newer switch
    // 2026-12-13 (operator: *"still problems"*): feed ONLY what is on screen. The
    // transcript's own chrome (plan strip, active-goal bar) always follows the
    // session; the inspector sections load when they are OPEN and ON SCREEN — the
    // open handler already calls each one's loader (_loadInspector), so a switch no
    // longer pays role/costs/codebase for a shut panel. Measured on the phone: the
    // inspector is off-screen with `git:open` still set, so this wave used to fetch
    // /api/rules, /api/costs, /api/codebase/status, /api/git/* for nobody.
    safe(loadPlan); safe(loadGoal);
    if (_inspVisible()) { safe(loadRole); safe(loadCosts); safe(cbStatus); }
    _sessPanelsT2 = setTimeout(() => {
      _sessPanelsT2 = null;
      if (sid !== sessionId) return;
      // Wave 2 — the rest, only when its OWN surface is showing.
      const csb = document.getElementById("csBody");
      if (csb && !csb.hidden) safe(_loadBgJobs);          // the bg strip is open
      const ws = document.getElementById("wsPath");
      if (ws && ws.getBoundingClientRect().width > 0) safe(loadRules);   // settings window open
      const sm = document.getElementById("slashMenu");
      if (sm && !sm.hidden) safe(loadSlashCatalog);       // a menu already on screen
    }, 250);
  }, 30);
}
function selectSession(s) {
  if (!s || !s.id) return;
  // 2026-12-10: the palette can fire this from a sub-view where the chat column is
  // not laid out — a missing #log used to throw on .scrollTop and abort the whole
  // switch, which read as "click does nothing". Guard it; the switch must survive.
  try { const _log = $("log"); if (_log) _saveChatScrollState(sessionId, _log.scrollTop); } catch (e) {}
  const _fromSid = sessionId;   // 2026-11-10: the unsent text moves with its session
  const _changedSession = sessionId !== s.id;
  setSessionId(s.id); localStorage.setItem("sf_session", sessionId);
  // 2026-12-16 (operator, mobile): "the chat name at the top left does not update when
  // I change chat". #chatHead and the collapsed-panel badge were repainted only by
  // the rail reload, which this switch no longer does (5c53829f): the transcript moved
  // and the PREVIOUS session's name stayed above it. Both are local paints over the
  // title from the switch argument, else the cache from the last /api/sessions payload —
  // no refetch; an untitled chat stays empty so renderChatHead shows its own placeholder.
  _setActiveTitle(s.title || _sessTitle[s.id] || "");
  renderChatHead();
  updateSessBadge();
  if (_changedSession) ctxNa("loading");
  _syncAttachmentBusyUI();
  _forceExpandActive = true;   // JAG-415: reveal this session's team group in the rail
  clearDone(s.id);   // JAG-218: opening a session clears its "finished" bell
  compactBarClear();  // 2026-11-08: another session's compaction row must not carry over
  setCurJob(_agentNum(s) || null);   // EV-30: the agent id IS the session's number
  _sessModel[s.id] = s.model || _sessModel[s.id] || "";
  $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
  renderQueue();   // JAG-174: show THIS session's queued messages, not the last one's
  _draftSwap(_fromSid, s.id);   // 2026-11-10: each session keeps its own unsent text
  _attachSwap(_fromSid, s.id);  // 2026-12-16: attachments belong to their session, like drafts
  // JAG-167: never carry another session's run graph into this one.
  setCurRunId(null); localStorage.removeItem("sf_run"); setGraph(null);
  if (window.SparkEditor && SparkEditor.onSessionChange) SparkEditor.onSessionChange();
  // 2026-12-12 (operator: "WebUI very sluggish … changing chat sessions"): switching
  // must not refetch the list. The previous full rail reload cost /api/sessions +
  // /api/agents (measured 0.3–0.7 s each on this 173-session rail) and a full 155 KB
  // innerHTML rebuild — for one class move. The rail is painted from the same data
  // already on screen; the active row and the JAG-415 reveal are a LOCAL paint. Any
  // real change (rename/delete/new session) still refreshes through its own event.
  _sessMarkActive(s.id);
  loadCtx();
  // Perf (2026-12-08): the side panels start only AFTER the transcript has painted, so the
  // ~20-request fan-out can no longer queue ahead of the history fetch/build (the whole
  // point of the waves above). A superseded switch is dropped by the sid guard.
  loadHistory().then(() => {
    if (sessionId === s.id) _loadSessionPanels(s.id);
  }).catch(() => {});
  // 2026-11-28: the panel reads THIS session's repo. 2026-11-29: the in-memory reading is
  // forgotten first — another session's workspace must never keep the panel on its repo.
  _gitForget();
  if (_gitOpen()) loadGit();
  _kbSyncCurrent();   // JAG-526: move the `* current` mark to this session's notebook
  modelLabel(); closeAside();
  _actSeed();   // 2027-01-01: the activity line reads this session's registry entry (or clears)
  attachIfRunning(sessionId);   // JAG-181: resume following a still-running turn
  // JAG-127: the open panel must follow the session switch — its folder
  // changed, so a stale workspace/tree would be shown otherwise. 2026-12-13: only
  // when that section is OPEN **and the inspector is on screen**.
  const filesSec = document.querySelector('#inspector section[data-insp="files"]');
  if (filesSec && filesSec.classList.contains("insp-open") && _inspVisible()) { loadEdits(); }
  refreshSendBtn();   // JAG-424: the button mirrors THIS session's running state
  _setGoalVerdictOpen(false);   // JAG-2: another session's open detail must not carry over
  /* a81b48468504: the plan/spec bar follows the session. Its reset is SYNCHRONOUS — a
     previous session's bar (with ITS approve/reject) must not survive even one frame —
     and the re-read is one request, so it stays in the switch's critical set instead of
     the deferred panel fill. */
  _docBarForget();
  goalForget();       // 46f8c2b9c0e8: never answer goalVisible() for the previous session
  loadDocBar();       // a81b48468504: the plan/spec bar follows the session
  // (the rest of the side-panel fill is chained after loadHistory() — see _loadSessionPanels)
  // 2026-11-11: a message left in this session's queue while it was busy is
  // delivered as soon as the operator is back on an IDLE session — it used to
  // wait for some future turn to end, which looked like the queue had swallowed
  // it. `flushQueue` is the one door: it re-checks the session + the live stream.
  if (!turnSSE[s.id]) flushQueue(s.id);
  // 2026-11-16: the reusable panel window is session-scoped — follow the switch.
  // 2026-12-04 (operator: *"selecting sessions doesn't select automatically the agent
  // box in organigram"*): a session CHANGE also moves the deck's SELECTION. It goes
  // SILENT — the box and the AGENTS row light up, the camera never moves (5bbfde468f54) — and
  // it is the one path allowed to override a selection the deck already held.
  const _pv = $("panelView");
  if (_pv && !_pv.hidden && _DP.panel) {
    _DP.sid = sessionId; _dpPaint(_DP.panel); _dpSend(_DP.panel, { silent: true });
  }
}
let _agents = {};   // JAG-287: session id -> org-agent record (empty if none)
let _sessMeta = {};  // 2026-11-16: /api/orbit/sessions row truth (prompt_chars/model/running)
let _teamsById = {};   // JAG-339: team id -> team record (symbol/name/colour)
let _sidebarOrder = { revision: 0, teams: [], sessions: {} };
let _teamOrderBase = [];
let _sessionOrderBase = {};
// sessions-project-view: the project view's own order bases (browser store).
let _projOrderBase = [];
let _projSessionOrderBase = {};
let _sidebarOrderSaving = false;
async function loadSidebarOrder() {
  try {
    const d = await api("GET", "/api/sidebar/order");
    if (d && !d.error && Number.isInteger(d.revision)
        && Array.isArray(d.teams) && d.sessions && typeof d.sessions === "object"
        && d.revision >= _sidebarOrder.revision) {
      _sidebarOrder = { revision: d.revision, teams: d.teams, sessions: d.sessions };
    }
  } catch (e) {}
  return _sidebarOrder;
}
function _sidebarOrdered(items, ids, getId, fallback, systemFirst) {
  // the rank-then-fallback rule lives in the shared drag engine (identical in
  // Control); the system-session pin is this page's own rule on top of it.
  return DragSort.orderByIds(items, ids, getId, fallback,
    systemFirst ? _isSystemSess : null);
}
function _announceSidebarOrder(text) {
  let live = $("sidebarOrderLive");
  if (!live) {
    live = document.createElement("div");
    live.id = "sidebarOrderLive";
    live.className = "sr";
    live.setAttribute("aria-live", "polite");
    document.body.appendChild(live);
  }
  live.textContent = text;
}
async function _persistSidebarOrder(kind, group, ids) {
  if (_sidebarOrderSaving) return false;
  _sidebarOrderSaving = true;
  const body = { kind, ids, revision: _sidebarOrder.revision };
  if (kind === "session") body.group = group;
  try {
    const d = await api("PATCH", "/api/sidebar/order", body);
    if (d && d.order) {
      _sidebarOrder = d.order;
      await loadSessions();
      _announceSidebarOrder("Sidebar order changed on another device; latest order restored.");
      return false;
    }
    if (!d || d.error) {
      _announceSidebarOrder("Could not save sidebar order.");
      toast("Could not save sidebar order: " + ((d && d.error) || "unknown error"), "error");
      return false;
    }
    _sidebarOrder = { revision: d.revision, teams: d.teams, sessions: d.sessions };
    await loadSessions();
    _announceSidebarOrder("Sidebar order saved and synchronized.");
    return true;
  } catch (e) {
    await loadSidebarOrder();
    await loadSessions();
    _announceSidebarOrder("Sidebar order could not be saved; showing server order.");
    toast("Could not save sidebar order.", "error");
    return false;
  } finally {
    _sidebarOrderSaving = false;
  }
}
/* sessions-project-view (operator): the rail groups EITHER by team (the agentic
   view) OR by project (= workspace, TRAE parity). One persisted switch,
   `lr.sessGroupBy`, read by the render, the filter options and the drag stores —
   never a second rail. A project key is the session's workspace path (`p:<path>`,
   `__noproj__` when the session has none); its NAME is the folder title (the last
   path segment), never the full path. Project header order and the per-project
   session order live in THIS browser's localStorage (`lr.projOrder`,
   `lr.projSessOrder`): the server order store only knows team/session groups, and
   teaching it project keys would widen the API for a view preference. */
const _SESS_GROUPBY_KEY = "lr.sessGroupBy";
function _sessGroupBy() {
  try { return localStorage.getItem(_SESS_GROUPBY_KEY) === "projects" ? "projects" : "teams"; }
  catch (e) { return "teams"; }
}
function _setSessGroupBy(v) {
  try { localStorage.setItem(_SESS_GROUPBY_KEY, v === "projects" ? "projects" : "teams"); } catch (e) {}
}
function _projKeyOf(s) {
  const w = String((s && s.workspace) || "").trim();
  return w ? "p:" + w : "__noproj__";
}
/* 2026-12-08 (operator: agent scratch folders read as fake projects): every session
   whose workspace lives under `~/.longrun/workspaces/<slug>` is a per-agent SCRATCH
   folder, not a project. Recognised by the path SUFFIX `/.longrun/workspaces/` —
   never by hardcoding a user name — so the check travels with any machine. */
function _isScratchWs(w) {
  return String(w || "").indexOf("/.longrun/workspaces/") >= 0;
}
function _projNameOf(key) {
  if (key === "__noproj__") return "No project";
  const raw = String(key || "").startsWith("p:") ? String(key).slice(2) : String(key || "");
  return String(raw).split(/[\\/]+/).filter(Boolean).pop() || raw || "No project";
}
/* Two checkouts can share a folder title (measured: MyRepos/jevarium +
   Repositories/jevarium). The name stays the folder title, but on a collision it
   is qualified with its parent (`MyRepos/jevarium`), so two buckets never read
   as one. `keys` is the full key list for the collision test. */
function _projDisplay(key, keys) {
  if (key === "__noproj__") return "No project";
  const base = _projNameOf(key);
  const clash = (keys || []).filter(k => k !== key && _projNameOf(k) === base).length > 0;
  if (!clash) return base;
  const raw = String(key).startsWith("p:") ? String(key).slice(2) : String(key);
  const parts = String(raw).split(/[\\/]+/).filter(Boolean);
  const parent = parts.length > 1 ? parts[parts.length - 2] : "";
  return parent ? parent + "/" + base : base;
}
function _projOrderLoad() {
  try { const v = JSON.parse(localStorage.getItem("lr.projOrder") || "[]");
    return Array.isArray(v) ? v.filter(x => typeof x === "string") : []; }
  catch (e) { return []; }
}
function _projOrderSave(list) {
  try { localStorage.setItem("lr.projOrder", JSON.stringify(list)); } catch (e) {}
}
function _projSessOrderLoad() {
  try { const v = JSON.parse(localStorage.getItem("lr.projSessOrder") || "{}");
    return (v && typeof v === "object") ? v : {}; }
  catch (e) { return {}; }
}
function _projSessOrderSave(o) {
  try { localStorage.setItem("lr.projSessOrder", JSON.stringify(o || {})); } catch (e) {}
}
/* The switch paints itself — the render calls this on every pass so the pressed
   state can never disagree with the grouping on screen. */
function _paintSessView() {
  const v = _sessGroupBy();
  const t = $("railViewTeams"), p = $("railViewProjects");
  if (t) t.setAttribute("aria-pressed", v === "teams" ? "true" : "false");
  if (p) p.setAttribute("aria-pressed", v === "projects" ? "true" : "false");
}
/* Sidebar drag-and-drop runs on the shared DragSort engine
 * (webui/assets/dragsort.js — the same engine drives the Control agents
 * table). The drop-shape adapters below are this page's own: team headers
 * measure on .sgroup-h, sessions group by data-group-key. */
function _bindSidebarDrag(label, kind, id, group, container) {
  // sessions-project-view: project headers drag exactly like team headers — same
  // engine, same measure — but their order is THIS browser's (`lr.projOrder`).
  if (kind === "project") {
    const source = label.closest(".sgroup[data-proj-order-id]");
    if (!source) return;
    DragSort.bind(label, {
      container, source, id, group,
      itemSel: ".sgroup[data-proj-order-id]",
      idKey: "projOrderId",
      regionSel: ".sgroup",
      measureSel: ".sgroup-h",
      scrollEl: $("sessions"),
      isSaving: () => _sidebarOrderSaving,
      onCommit: ({ id: cid, targetId, after }) => {
        const next = DragSort.moveItem(_projOrderBase, cid, targetId, after);
        if (next.some((x, i) => x !== _projOrderBase[i])) {
          if (_sessFs && _sessFs.get().sort !== "manual") _sessFs.setSilent({ sort: "manual" });
          // projmenu-groupsort: a dragged PROJECT header is an upper-level order
          // choice — the shared group sort switches to manual with it.
          if (_sessFs && _sessFs.get().gsort !== "manual") _sessFs.setSilent({ gsort: "manual" });
          _projOrderSave(next);
          _announceSidebarOrder("Project order saved in this browser.");
          loadSessions();
        }
      }
    });
    return;
  }
  // sessions-project-view: a session dragged inside PROJECT view keeps its place
  // in the browser store (`lr.projSessOrder`), for the same reason headers do —
  // the server store rejects non-team group keys.
  if (kind === "session" && _sessGroupBy() === "projects") {
    const source = label.closest(".sess[data-session-order-id]");
    if (!source) return;
    DragSort.bind(label, {
      container, source, id, group,
      itemSel: ".sess[data-session-order-id]",
      idKey: "sessionOrderId",
      grpKey: "groupKey",
      regionSel: ".sgroup-b",
      regionKey: "groupKey",
      scrollEl: $("sessions"),
      isSaving: () => _sidebarOrderSaving,
      onCommit: ({ id: cid, targetId, after }) => {
        const base = _projSessionOrderBase[group] || [];
        const next = DragSort.moveItem(base, cid, targetId, after);
        if (next.some((x, i) => x !== base[i])) {
          if (_sessFs && _sessFs.get().sort !== "manual") _sessFs.setSilent({ sort: "manual" });
          const all = _projSessOrderLoad(); all[group] = next; _projSessOrderSave(all);
          _announceSidebarOrder("Session order saved in this browser.");
          loadSessions();
        }
      }
    });
    return;
  }
  const source = kind === "team"
    ? label.closest(".sgroup[data-team-order-id]")
    : label.closest(".sess[data-session-order-id]");
  if (!source) return;
  DragSort.bind(label, {
    container, source, id, group,
    itemSel: kind === "team"
      ? ".sgroup[data-team-order-id]" : ".sess[data-session-order-id]",
    idKey: kind === "team" ? "teamOrderId" : "sessionOrderId",
    // team sections carry no group; sessions group by data-group-key,
    // with flat (ungrouped) lists under the container's flat group.
    grpKey: kind === "team" ? undefined : "groupKey",
    regionSel: kind === "team" ? ".sgroup" : ".sgroup-b",
    regionKey: kind === "team" ? undefined : "groupKey",
    flatKey: kind === "team" ? undefined : "flatOrderGroup",
    measureSel: kind === "team" ? ".sgroup-h" : undefined,
    scrollEl: $("sessions"),
    isSaving: () => _sidebarOrderSaving,
    onCommit: ({ id: cid, targetId, after }) => {
      const base = kind === "team"
        ? _teamOrderBase : (_sessionOrderBase[group] || []);
      const next = DragSort.moveItem(base, cid, targetId, after);
      if (next.some((x, i) => x !== base[i])) {
        // f853eef9ef04: dropping a row IS an order choice — switch the shared sort to
        // "manual (drag order)" first, or the active sort would re-place the row on
        // the next render and the drag would look ignored.
        if (_sessFs && _sessFs.get().sort !== "manual") _sessFs.setSilent({ sort: "manual" });
        // projmenu-groupsort: a dragged TEAM header is an upper-level order choice —
        // the shared group sort switches to manual with it.
        if (kind === "team" && _sessFs && _sessFs.get().gsort !== "manual") _sessFs.setSilent({ gsort: "manual" });
        _persistSidebarOrder(kind, group, next);
      }
    }
  });
}
/* 0d040769599f/EV-30: the badge and the todo prefix show the AGENT id (e.g. A3).
   Every session IS an agent now, so the id always comes from the registry —
   there is no session sequence number any more (it was the old J<n>). */
function _agentNum(s) {
  const a = _agents[s && s.id];
  return a ? (a.n || String(a.id || "").replace(/\D+/g, "")) : null;
}
async function loadAgents() {
  try {
    // JAG-339: agents carry their `teams`; fetch the team records for the symbols.
    // 2026-11-16: the same roster the AGENTS table reads carries the row truth the
    // rail lacked — EMPTY ROLE.md (`prompt_chars`) and the effective model.
    const [d, t, m] = await Promise.all([
      api("GET", "/api/agents"),
      api("GET", "/api/teams").catch(() => ({ teams: [] })),
      api("GET", "/api/orbit/sessions").catch(() => ({ sessions: [] }))
    ]);
    _agents = {};
    (d.agents || []).forEach(a => { _agents[a.session] = a; });
    _teamsById = {};
    (t.teams || []).forEach(x => { _teamsById[x.id] = x; });
    _sessMeta = {};
    (m.sessions || []).forEach(x => { _sessMeta[x.id] = x; });
  } catch (e) { _agents = {}; _sessMeta = {}; }
}
function _isSystemSess(s) { return !!(s && (s.system || s.undeletable || s.id === "architect")); }
function _systemPinnedIds(list) {
  return ((list || _sessList || []).filter(_isSystemSess)).map(s => s.id);
}
function _pinned(list) {
  let stored = [];
  try { const p = JSON.parse(localStorage.getItem("sf_pinned") || "[]"); stored = Array.isArray(p) ? p : []; } catch (e) { stored = []; }
  // JAG-535: the permanent system session (architect) is ALWAYS pinned ABOVE
  // everything and can never be unpinned. The pin is derived from the SERVER flag
  // (`system`/`undeletable`), not from localStorage, so clearing browser storage or
  // hand-editing `sf_pinned` can neither depin it nor duplicate it.
  const sys = _systemPinnedIds(list);
  return sys.concat(stored.filter(id => !sys.includes(id)));
}
function _togglePin(sid) {
  if (_systemPinnedIds().includes(sid)) {
    if (typeof toast === "function") toast("Architect is a permanent system session — it stays pinned", "warn");
    return;
  }
  let p = _pinned(); p = p.includes(sid) ? p.filter(x => x !== sid) : [sid].concat(p);
  // Never let a user pin/unpin shuffle the permanent system pins.
  const sys = _systemPinnedIds();
  localStorage.setItem("sf_pinned", JSON.stringify(p.filter(x => !sys.includes(x))));
  loadSessions();
}
let _sessMenuFor = null;   // the row/header that owns the open menu (toggle + outside-close)
function closeSessMenu() { document.querySelectorAll(".sess-menu").forEach(m => m.remove()); document.querySelectorAll(".sess.menu-open").forEach(d => d.classList.remove("menu-open")); _sessMenuFor = null; }
/* 2026-11-16 (operator): "click the ⋮ menu, close it, click again — it does not start
   anymore". Each open armed a ONE-SHOT document listener; it was still pending when
   the ⋮ was clicked again, so it closed the menu that click had just opened. ONE
   persistent listener owns the outside-click close (the pattern the runs popover
   already uses): a click inside the menu closes it after its action ran, and the ⋮
   that opens it is never treated as "outside". */
function _wireSessMenuClose() {
  document.addEventListener("click", e => {
    if (!document.querySelector(".sess-menu")) return;
    const t = e.target;
    if (t && t.closest && (t.closest(".menu-btn") || t.closest(".gkebab"))) return;
    closeSessMenu();
  });
}
async function openSessMenu(row, s, ag, ev) {
  // 2026-11-16 (operator): the ⋮ is a TOGGLE — a second click on the row that owns the
  // open menu closes it (rebuilding the same menu read as "it does not close").
  if (_sessMenuFor === row && document.querySelector(".sess-menu")) { closeSessMenu(); return; }
  closeSessMenu();
  row.classList.add("menu-open");
  _sessMenuFor = row;
  const m = document.createElement("div");
  m.className = "sess-menu";
  const pinned = _pinned().includes(s.id);
  const isSys = _isSystemSess(s);
  const hasLra = !!(s.allow_architect || isSys);
  const lraBtn = isSys ? "" : `<button data-a="lra">${hasLra ? "✓ Revoke Teamorg / Architect" : "⚡ Grant Teamorg / Architect"}</button>`;
  const delBtn = isSys ? "" : `<button data-a="del" class="danger">Delete session</button>`;
  // JAG-535: a system session cannot be unpinned — show the state, not a toggle.
  const pinBtn = isSys
    ? `<button data-a="pin-sys" disabled title="permanent system session — always pinned above the list">${uiIcon("pin")} Pinned (permanent)</button>`
    : `<button data-a="pin">${pinned ? "Unpin session" : "Pin session"}</button>`;
  // The AGENTS panel's row actions, pointed at the deck's own editors (no second
  // Teams/Model/Reports-to form in this file).
  const relBtn = (ag && ag.kind !== "session")
    ? '<button data-a="release">Release agent</button>' : "";
  m.innerHTML = `${pinBtn}<button data-a="rename">Rename</button>`
    + '<button data-a="prompt">Edit prompt (ROLE.md)</button>'
    + (isSys ? '<button data-a="role-restore">\u21ba Restore default prompt (ROLE.md)</button>' : '')
    // 2026-12-18 (operator): the session's own notebook is one door away — the ⋮
    // points to THIS row's session notebook (not the live one) and redirects to it.
    + '<button data-a="knowledge">Knowledge</button>'
    + '<button data-a="teams">Teams…</button>'
    + '<button data-a="reports_to">Reports to…</button>'
    + '<button data-a="model">Model…</button>'
    + '<button data-a="org">⬢ Show in organigram</button>'
    + `${relBtn}${lraBtn}<button data-a="rewind">⏪ Rewind…</button>`
    + '<button data-a="clear">Clear chat + tasks</button>' + delBtn;
  // 2026-11-16 (operator): a body-level fixed popover, placed from the ⋮ — the same
  // door the preview menu uses. Inside the row it was clipped by the scrolling rail
  // and painted under the rows below it, so most of it never showed.
  document.body.appendChild(m);
  const _mb = row.querySelector(".menu-btn");
  const _mr = (_mb || row).getBoundingClientRect();
  // 2026-11-16 (operator): right-click is the same menu as the ⋮, opened at the
  // pointer. Left-click still anchors to the kebab so it never jumps around.
  if (ev && typeof ev.clientX === "number") _placeMenu(m, ev.clientX, ev.clientY, false);
  else _placeMenu(m, _mr.right, _mr.bottom + 4, true);
  m.onclick = async (e) => {
    const a = e.target.dataset && e.target.dataset.a;
    if (!a) return;
    if (a === "pin") { _togglePin(s.id); }
    if (a === "org") { closeSessMenu(); _showAgentInOrganigram(s.id); return; }
    if (a === "prompt") { closeSessMenu(); _ensureDeckPanel("agents"); _dpPostAgent(s.id, "prompt"); return; }
    if (a === "role-restore") { closeSessMenu(); restoreRoleDefault(s.id); return; }
    if (a === "knowledge") { closeSessMenu(); openSessionNotebook(s.id); return; }
    if (a === "teams") { closeSessMenu(); _ensureDeckPanel("agents"); _dpPostAgent(s.id, "teams"); return; }
    if (a === "reports_to") { closeSessMenu(); _ensureDeckPanel("agents"); _dpPostAgent(s.id, "reports_to"); return; }
    if (a === "model") { closeSessMenu(); _ensureDeckPanel("agents"); _dpPostAgent(s.id, "model"); return; }
    if (a === "release") {
      closeSessMenu();
      const rep = (ag && ag.reports && ag.reports.length) ? (" It manages " + ag.reports.join(", ") + ".") : "";
      if (!(await uiConfirm("Release " + ((ag && (ag.name || ag.id)) || s.id) + "?",
          "The session stays but loses the agent badge." + rep, { okLabel: "release" }))) return;
      const rel = await api("DELETE", "/api/agents/" + encodeURIComponent(s.id));
      if (!rel || rel.ok === false) { toast("Cannot release this agent: " + ((rel && rel.error) || "blocked") + " — reassign its reports first.", "err"); return; }
      loadSessions();
      return;
    }
    if (a === "lra") {
      closeSessMenu();
      await api("POST", "/api/architect/access", { session: s.id, allow_architect: !hasLra });
      toast((!hasLra ? "granted" : "revoked") + " Teamorg / Architect access for " + (s.title || s.id));
      loadSessions();
      return;
    }
    if (a === "rename") { const v = await uiAsk({ title: "Rename session", value: s.title || s.id, okLabel: "rename" }); if (v && String(v).trim()) { await api("POST", "/api/sessions/" + s.id + "/rename", { title: String(v).trim() }); loadSessions(); } }
    if (a === "rewind") { closeSessMenu(); openRewindDlg(s.id); return; }
    if (a === "clear") { if (await confirmDelete("clear this session?")) { await api("POST", "/api/sessions/" + s.id + "/clear", {}); _forgetChatScrollState(s.id); if (s.id === sessionId) { $("log").innerHTML = ""; loadHistory(); loadPlan(); } loadSessions(); } }
    if (a === "del") {
      // EV-30: every session has an agent record, but only a TEAM agent (one with
      // reports / a role, kind != "session") is guarded — a plain chat deletes as before.
      if (ag && ag.kind !== "session") { const rep = (ag.reports && ag.reports.length) ? (" It manages " + ag.reports.join(", ") + ".") : ""; if (!(await confirmDelete("\u26A0 " + (ag.name || ag.id) + " is an ORG AGENT." + rep + " Delete it for real?"))) return; const rel = await api("DELETE", "/api/agents/" + s.id); if (rel && rel.ok === false) { toast("Cannot remove this agent: " + (rel.error || "blocked") + " \u2014 reassign its reports first.", "err"); return; } }
      else if (!(await confirmDelete("delete session " + (s.title || s.id) + "?"))) return;
      await api("DELETE", "/api/sessions/" + s.id);
      // JAG-462: drop EVERY browser-side per-session cache for the deleted id. Only
      // the todo/scroll maps were pruned; `_sessModel`/`doneSessions` kept the key
      // forever — unbounded growth, and a stale `doneSessions` key leaves a
      // permanent "bell (1)" in the title.
      delete _sessModel[s.id];
      clearDone(s.id);
      if (sessionId === s.id) { setSessionId(null); $("log").innerHTML = ""; }
      loadSessions();
    }
    closeSessMenu();
  };
}
/* The team menu's organigram entry reuses the ONE agent door
   (`_showAgentInOrganigram`, the session ⋮'s "Show in organigram"): it opens
   the Control deck's org panel and focuses a session there. A team has no
   session of its own, so the focus lands on the team's lead (the member with
   direct reports), else its first member — same route, no second organigram. */
function _showTeamInOrganigram(g) {
  const lead = (g.sessions || []).find(s => {
    const ag = _agents[s.id];
    return ag && ag.reports && ag.reports.length;
  }) || (g.sessions || [])[0];
  if (!lead) { toast("This team has no sessions to show in the organigram yet.", "err"); return; }
  _showAgentInOrganigram(lead.id);
}
/* The ONE rail team menu: the No-team bucket and every real team (8b6ff15dc187 + the
   AGENTS-panel parity). Real teams add edit/policy/delete; the four bulk actions
   and their copy are the SAME strings the Control deck uses, and the server walks
   the cascade — no per-session loop here. */
function openTeamMenu(head, g, ev) {
  // 2026-11-16: the kebab is a TOGGLE too (same gesture as the session ⋮).
  if (_sessMenuFor === head && document.querySelector(".sess-menu")) { closeSessMenu(); return; }
  closeSessMenu();
  _sessMenuFor = head;
  const none = g.key === "__none__" || !g.id;
  const tid = none ? "__none__" : g.id;
  const n = (g.sessions || []).length;
  const name = none ? "the No-team bucket" : (g.name || tid);
  const m = document.createElement("div");
  m.className = "sess-menu";
  // The team kebab is the ONE team control. Assign agents and new-agent live here
  // (operator: no separate ⊕ icon), with the + at the left like every create item.
  m.innerHTML = (none ? "" : '<button data-a="org">⬢ Show organigram</button>'
                      + '<button data-a="assign">＋ Assign agents…</button>'
                      + '<button data-a="newagent">＋ New agent…</button>')
    + '<button data-a="newjob">＋ New job…</button>'
    + (none ? "" : '<button data-a="architect">' + SPARK_SVG + ' Automate with Architect…</button>')
    + (none ? "" : '<button data-a="edit">✎ Edit team…</button>')
    + '<button data-a="reset">↺ Reset all sessions…</button>'
    + '<button data-a="compact">≡ Compact all sessions…</button>'
    + '<button data-a="dropold">✕ Drop OLD plans…</button>'
    // The Control AGENTS team kebab also owns the model policy and the team itself.
    + (none ? "" : '<button data-a="policy">⚙ Apply model policy</button>')
    + (none ? "" : '<button data-a="copy">⧉ Copy team id</button>')
    + (none ? "" : '<button data-a="del" class="danger">✖ Delete team…</button>')
    + '<button data-a="delall" class="danger">✖ Delete ALL sessions…</button>';
  // 2026-11-16: a BODY-level fixed popover, like the session ⋮ — the rail scrolls
  // and clips, so an in-header menu hid behind the rows below it. Placed from the
  // kebab with the one zoom-aware helper the other menus use.
  document.body.appendChild(m);
  const _kb = head.querySelector(".gkebab") || head;
  const _kr = _kb.getBoundingClientRect();
  if (ev && typeof ev.clientX === "number") _placeMenu(m, ev.clientX, ev.clientY, false);
  else _placeMenu(m, _kr.right, _kr.bottom + 4, true);
  m.onclick = async (e) => {
    const a = e.target.dataset && e.target.dataset.a;
    if (!a) return;
    closeSessMenu();
    // The deck owns the two AGENTS-panel forms: open its Agents panel and hand it
    // the team action. No second team editor/picker in this file.
    if (a === "org") { _showTeamInOrganigram(g); return; }
    if (a === "assign") { _ensureDeckPanel("agents"); _dpPostTeam(tid, "assign"); return; }
    if (a === "newagent") { _ensureDeckPanel("agents"); _dpPostAgentsAction("new-agent"); return; }
    if (a === "newjob") { _ensureDeckPanel("jobs"); _dpPostAgentsAction("new-job"); return; }
    if (a === "architect") { _ensureDeckPanel("agents"); _dpPostAgentsAction("architect"); return; }
    if (a === "edit") { _ensureDeckPanel("agents"); _dpPostTeam(tid, "edit"); return; }
    if (a === "copy") { _pvCopy(tid); return; }
    if (a === "policy") {
      const r = await api("POST", "/api/teams/" + encodeURIComponent(tid) + "/models", {});
      if (!r || r.ok === false) { toast((r && r.error) || "model policy failed", "err"); return; }
      toast("model policy · " + (r.assigned || 0) + " set · lead " + (r.lead_model || "?")
        + " · member " + (r.member_model || "?"), "ok");
      loadSessions();
      return;
    }
    // cff4ad764cb2 I6: every dialog in the app is the app's OWN (`uiConfirm`), never the
    // browser's — the 8b6ff15dc187 bucket menu shipped with `confirm`/`alert` and the a11y
    // gate caught it. Same copy, same four items, same one engine.
    if (a === "reset") {
      if (await uiConfirm(none ? ("Reset all " + n + " no-team session(s)?")
            : ("Reset all " + n + " session(s) of " + name + "?"),
          "Their chat history and task list are wiped — the agents, their names and their ROLE.md stay. Nothing is deleted."))
        await (none ? _noTeamBulk("reset") : _teamBulk(tid, "reset"));
    }
    if (a === "compact") {
      if (await uiConfirm(none ? ("Compact all " + n + " no-team session(s)?")
            : ("Compact all " + n + " session(s) of " + name + "?"),
          "The older half of each transcript is summarised so the context shrinks."))
        await (none ? _noTeamBulk("compact") : _teamBulk(tid, "compact"));
    }
    if (a === "dropold") {
      if (await uiConfirm(none ? ("Drop ALL old plans in every session of the No-team bucket (" + n + " session(s))?")
            : ("Drop ALL old plans in every session of " + name + " (" + n + " session(s))?"),
          "Only plans below each session's current one are deleted — current work, chats and agents stay."))
        await (none ? _noTeamBulk("drop-old-plans") : _teamBulk(tid, "drop-old-plans"));
    }
    if (a === "del") {
      if (!(await uiConfirm('Delete team "' + name + '"?',
          (n ? n + " agent(s) stay — only the team link disappears.\n" : "")
          + "This cannot be undone.", { okLabel: "delete", danger: true }))) return;
      const r = await api("DELETE", "/api/teams/" + encodeURIComponent(tid));
      if (!r || r.ok === false) { toast((r && r.error) || "delete failed", "err"); return; }
      loadSessions();
      return;
    }
    if (a === "delall") {
      if (!(await confirmDelete("⚠ Delete ALL " + n + " " + (none ? "no-team session(s)" : ("session(s) of " + name))
          + " and their agents?\n\nThe REAL delete: every chat, task list and agent record in scope goes. Jobs and routines that name them are scrubbed; an agent with reports re-points them to nobody. This cannot be undone."))) return;
      await (none ? _noTeamBulk("delete-sessions") : _teamBulk(tid, "delete-sessions"));
    }
  };
}
/* The project rail menu: the SAME body-level popover shape as the team ⋮, with
   project actions only. "New session agent" opens the ONE new-session dialog —
   no second dialog — with the folder preset AND locked to this project's
   workspace (newSessionIn); the No-project bucket opens it unlocked. */
function openProjMenu(head, g, ev) {
  // Same toggle gesture as the team kebab and the session ⋮.
  if (_sessMenuFor === head && document.querySelector(".sess-menu")) { closeSessMenu(); return; }
  closeSessMenu();
  _sessMenuFor = head;
  const ws = (g.proj && g.proj.startsWith("p:")) ? g.proj.slice(2) : "";
  const m = document.createElement("div");
  m.className = "sess-menu";
  m.innerHTML = '<button data-a="newsess">＋ New session agent…</button>'
    + (ws ? '<button data-a="copy">⧉ Copy workspace path</button>' : "");
  document.body.appendChild(m);
  const _kb = head.querySelector(".gkebab") || head;
  const _kr = _kb.getBoundingClientRect();
  if (ev && typeof ev.clientX === "number") _placeMenu(m, ev.clientX, ev.clientY, false);
  else _placeMenu(m, _kr.right, _kr.bottom + 4, true);
  m.onclick = async (e) => {
    const a = e.target.dataset && e.target.dataset.a;
    if (!a) return;
    closeSessMenu();
    if (a === "newsess") { if (ws) newSessionIn(ws); else newSession(); return; }
    if (a === "copy" && ws) { _pvCopy(ws); return; }
  };
}
async function _teamBulk(tid, action) {
  const r = await api("POST", "/api/teams/" + encodeURIComponent(tid) + "/" + action, {});
  return _bulkResult(r, action);
}
async function _bulkResult(r, action) {
  if (!r || r.ok === false) { toast((r && r.error) || (action + " failed"), "err"); return; }
  const bad = (r.results || []).filter(x => x.error || (x.result && x.result.error));
  if (bad.length)
    await uiConfirm(bad.length + " of " + r.count + " session(s) failed",
      bad.slice(0, 12).map(x => x.session + " — " + (x.error || (x.result && x.result.error))).join("\n")
      + (bad.length > 12 ? "\n… and " + (bad.length - 12) + " more" : ""));
  toast((action === "delete-sessions" ? "deleted " + (r.deleted || 0) : action.replace(/-/g, " "))
    + " · " + (r.count || 0) + " session(s)");
  loadSessions();
}
/* 8b6ff15dc187 contract: the No-team bucket keeps its own literal route (the same engine). */
async function _noTeamBulk(action) {
  const r = await api("POST", "/api/teams/__none__/" + action, {});
  return _bulkResult(r, action);
}
/* JAG-414: the session rail groups rows by TEAM (collapsible). 76f64a41f747: a session
   belongs to ONE row — the first group that claims it (Pinned → No team → team),
   because the same object listed twice reads as duplicate data. A session in
   several teams is still the same single object; only its group cell names one. */
/* JAG-424e: the rail's group state is an EXPLICIT "open" list — any group NOT in it is
   collapsed. So the first run (and any brand-new team) opens COLLAPSED, and only the
   active session's own group is auto-opened. */
function _openGroups() {
  try { const v = localStorage.getItem("sf_open_groups");
    return v === null ? null : (JSON.parse(v) || []); }
  catch (e) { return null; }
}
function _setOpenGroups(list) {
  try { localStorage.setItem("sf_open_groups", JSON.stringify(list)); } catch (e) {}
}
/* 2026-12-12 (operator: "WebUI very sluggish … collapsing/expanding sessions in the
   left panel"): a fold is PURE UI state. `_toggleGroup` used to call `loadSessions()`,
   i.e. a /api/sessions + /api/agents round trip AND a full rebuild of every group
   (155 KB of innerHTML for 173 rows, measured on the operator's rail) to turn
   `display:none` on one section whose rows are ALREADY in the DOM. Paint the one
   section and persist the open list — no request, no rebuild. */
function _paintGroupOpen(sec, willOpen) {
  if (!sec) return;
  sec.classList.toggle("collapsed", !willOpen);
  // rail-open-state-sync: paint is the ONE writer of open-state. Every path
  // that changes a group (header toggle, expand/collapse-all, reveal-on-
  // select) goes through here, so persist + repaint the aggregate button
  // here too — storage and the button can never drift from what is painted,
  // which is what made sort/filter/drag re-renders resurrect stale state.
  _rememberGroupOpen(sec.dataset.groupKey, willOpen);
  _paintRailToggle();
  const head = sec.querySelector(".sgroup-h");
  if (!head) return;
  const chev = head.querySelector(".chev");
  if (chev) chev.textContent = willOpen ? "▾" : "▸";
  if (head.title) {
    head.title = head.title.replace(/^(Expand|Collapse) /,
      willOpen ? "Collapse " : "Expand ");
  }
}
function _rememberGroupOpen(key, willOpen) {
  if (key == null) return;
  const open = _openGroups() || [];
  const has = open.indexOf(key) >= 0;
  if (has === willOpen) return;
  _setOpenGroups(willOpen ? open.concat([key]) : open.filter(x => x !== key));
}
/* JAG-415: on a SELECTION the active session's own group is revealed. This is the
   in-place twin of the `_forceExpandActive` branch in the full render — same rule,
   no rebuild. The next full render still honours `_forceExpandActive`. */
function _sessMarkActive(sid) {
  document.querySelectorAll("#sessions .sess.active")
    .forEach(el => el.classList.remove("active"));
  const rows = document.querySelectorAll(
    '#sessions .sess[data-sid="' + CSS.escape(sid || "") + '"]');
  rows.forEach(el => {
    el.classList.add("active");
    const sec = el.closest(".sgroup");
    if (sec && sec.classList.contains("collapsed")) {
      _rememberGroupOpen(sec.dataset.groupKey, true);
      _paintGroupOpen(sec, true);
    }
  });
}
function _toggleGroup(key) {
  // The painted DOM is the truth, not localStorage: if the stored open-list
  // drifted from what is on screen (a stale/foreign write, a group revealed
  // in place), trusting it made the first click a no-op — the arrow looked
  // stuck. Flip what the operator SEEKS, then persist that same state.
  const secs = [...document.querySelectorAll(
    '#sessions .sgroup[data-group-key="' + CSS.escape(key) + '"]')];
  const open = _openGroups() || [];
  const willOpen = secs.length ? secs[0].classList.contains("collapsed")
                               : open.indexOf(key) < 0;
  _rememberGroupOpen(key, willOpen);
  secs.forEach(sec => _paintGroupOpen(sec, willOpen));
}
let _lastGroupKeys = [];   // JAG-2.1: the group keys the current rail render produced
// 2026-11-22: the team scope of the previous render, so a SCOPE CHANGE opens its one
// group without re-expanding it on every later render (a collapse must survive).
let _lastTeamScope = null;
/* JAG-2.1: collapse / expand EVERY group at once (all group keys). Local paint,
   same reason as `_toggleGroup` (2026-12-12): no refetch, no rebuild. */
function _setAllGroups(collapse) {
  _setOpenGroups(collapse ? [] : (_lastGroupKeys || []).slice());
  document.querySelectorAll("#sessions .sgroup")
    .forEach(sec => _paintGroupOpen(sec, !collapse));
}
/* Stepped level collapse (operator, 2026-12-26): the header collector walks the
   rail hierarchy ONE level per click — 0 all rows · 1 leaf sessions hidden
   (bosses + team headers) · 2 boss rows hidden too (team headers only) · 3 team
   headers hidden — then expands back step by step (ping-pong). ONE level variable;
   the existing rendering honours it through container classes on #sessions
   (app.css `rail-lvl*`), so per-team/per-boss folds keep working untouched. */
let _railLevel = 0;
let _railLevelDir = 1;   // +1 collapsing toward 3, -1 expanding back toward 0
function _applyRailLevel() {
  const box = $("sessions"); if (!box) return;
  box.classList.toggle("rail-lvl1", _railLevel >= 1);
  box.classList.toggle("rail-lvl2", _railLevel >= 2);
  box.classList.toggle("rail-lvl3", _railLevel >= 3);
}
/* review (ai:2:0): ONE owner for "no active session -> show the rail". Both render
   branches (projects + teams) need it, and `open` is a LOCAL array the paint reads with
   `open.indexOf(g.key)`, so it must be widened here too — storing the keys alone left the
   rows built collapsed. Dependency-free on purpose: it runs while the module is loading,
   before the helpers below exist. */
function _openAllGroupsFirstRun(open, groups) {
  const keys = (groups || []).map(g => g.key).filter(Boolean);
  keys.forEach(k => _rememberGroupOpen(k, true));
  return [...new Set((open || []).concat(keys))];
}
function _railLevelReset() {
  // 2026-12-27 (operator: "the collapse of the sessions panel can cause the list
  // of sessions to totally disappear"): the folded rail is a state of the PANEL's
  // content, not of the panel's visibility — hiding and showing the panel must not
  // bring back a rail whose every row is display:none.
  _railLevel = 0; _railLevelDir = 1;
  _applyRailLevel();
  // _paintRailToggle lives in 23-layout-boot.js, which imports THIS module: the two
  // are a cycle, so an early reset can run while that binding is still in its TDZ
  // (`typeof` on a TDZ import THROWS, it does not answer "undefined"). Hence the
  // try/catch: a repaint that is not available yet must never break a reset.
  try { _paintRailToggle(); } catch (e) {
    // Only the cycle's TDZ binding is tolerated; a REAL repaint failure must
    // still leave a trace instead of a silently stale toggle label.
    if (!e || e.name !== "ReferenceError") console.error("rail toggle repaint failed", e);
  }
}
function _railLevelStep() {
  _railLevel += _railLevelDir;
  if (_railLevel >= 3) { _railLevel = 3; _railLevelDir = -1; }
  else if (_railLevel <= 0) { _railLevel = 0; _railLevelDir = 1; }
  _applyRailLevel();
  _paintRailToggle();
  return _railLevel;
}
function _railLevelNextLabel() {
  if (_railLevelDir > 0) return ["collapse sessions \u2014 keep bosses and teams",
    "collapse bosses \u2014 keep only team headers",
    "collapse everything \u2014 hide team headers too"][_railLevel];
  return ["", "expand sessions \u2014 show every row",
    "expand bosses", "expand teams"][_railLevel];
}
/* JAG-415: rank every org agent by a DEPTH-FIRST walk of the reports_to tree, so
   the rail lists orchestrators first, in ORG order — never "last used". Agents not
   wired into the tree fall back to their id order; non-agents keep server order.
   EV-30: every session carries an agent record, but only a TEAM agent takes part in
   the org order — a plain chat must keep the server's last-used order. */
function _orgRankMap() {
  const agents = Object.values(_agents).filter(a => a && a.session && a.kind !== "session");
  const byId = {}; agents.forEach(a => { byId[a.id] = a; });
  const by = {};   // reports_to id ("" = root) -> [agent]
  agents.forEach(a => { const p = a.reports_to || ""; (by[p] = by[p] || []).push(a); });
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
/* org-rail-hierarchy (operator, 2026-12-26 phone screenshots): the rail listed a
   team's agents FLAT, so who reports to whom was invisible. The org tree already
   exists (`reports_to` + `children`/`reports` on every agent record, and
   `_orgRankMap` above already orders depth-first) — the rows just never USED it.
   `_orgInfo()` derives, per session: depth (indentation), the boss session, the
   direct-report sessions, and the ancestor chain (what a fold hides). A fold is
   pure UI state in localStorage, like `_openGroups` — no refetch, no rebuild. */
function _orgById() {
  const byId = {};
  Object.values(_agents).forEach(a => { if (a && a.id) byId[a.id] = a; });
  return byId;
}
function _orgChildren(byId) {
  const kids = {};   // agent id -> [child agent]
  Object.values(byId).forEach(a => {
    const p = a.reports_to || "";
    if (p && byId[p]) (kids[p] = kids[p] || []).push(a);
  });
  return kids;
}
function _orgInfo(ag) {
  const none = { depth: 0, boss: null, bossName: "", kids: [], ancestors: [] };
  if (!ag || !ag.id) return none;
  const byId = _orgById();
  const kids = _orgChildren(byId);
  const childList = kids[ag.id] || [];
  // `reports` (ids) rides on the record too; union both spellings, never double-count.
  const kidIds = new Set(childList.map(a => a.id));
  ((ag.reports && ag.reports.length) ? ag.reports : []).forEach(id => {
    if (byId[id] && !kidIds.has(id)) { childList.push(byId[id]); kidIds.add(id); }
  });
  const ancestors = [];   // boss sessions, nearest first
  let cur = ag, guard = 0;
  while (cur && cur.reports_to && byId[cur.reports_to] && guard++ < 16) {
    cur = byId[cur.reports_to];
    ancestors.push(cur.session || cur.id);
  }
  const bossAg = ancestors.length ? byId[ag.reports_to] : null;
  return {
    depth: ancestors.length,
    boss: bossAg ? (bossAg.session || bossAg.id) : null,
    bossName: bossAg ? (bossAg.name || bossAg.id || "") : "",
    kids: childList.map(a => a.session || a.id).filter(Boolean),
    ancestors,
  };
}
/* J30.1: fold state is scoped PER RAIL GROUP ("groupKey|bossSession").
   A fold made in Pinned must never hide rows in a team group: the old
   global boss-session set hid every T6 member when A1/A25 was folded
   in Pinned, and the undo arrow was not in T6. Legacy bare boss ids
   (no "|") are ignored on read and dropped on write - self-healing. */
function _orgFoldKey(groupKey, bossSession) {
  return (groupKey || "__none__") + "|" + bossSession;
}
function _orgCollapsed(groupKey) {
  try {
    const raw = JSON.parse(localStorage.getItem("sf_org_collapsed_bosses") || "[]");
    const all = new Set(Array.isArray(raw) ? raw : []);
    const prefix = (groupKey || "__none__") + "|";
    const out = new Set();
    all.forEach(k => { if (typeof k === "string" && k.startsWith(prefix)) out.add(k.slice(prefix.length)); });
    return out;
  } catch (e) { return new Set(); }
}
function _orgSetCollapsed(set, groupKey) {
  try {
    const prefix = (groupKey || "__none__") + "|";
    let kept = [];
    try { const raw = JSON.parse(localStorage.getItem("sf_org_collapsed_bosses") || "[]"); kept = (Array.isArray(raw) ? raw : []).filter(k => typeof k === "string" && k.includes("|") && !k.startsWith(prefix)); } catch (e) {}
    set.forEach(boss => kept.push(_orgFoldKey(groupKey, boss)));
    localStorage.setItem("sf_org_collapsed_bosses", JSON.stringify(kept));
  } catch (e) {}
}
/* Fold/unfold one boss: hide or show every row in the SAME group whose ancestor
   chain contains it. Local paint only — the rows are already in the DOM. */
function _toggleOrgBoss(rowEl, bossSession) {
  const sec0 = rowEl.closest ? rowEl.closest(".sgroup") : null;
  const groupKey = rowEl.dataset.groupKey || (sec0 && sec0.dataset.groupKey) || "__none__";
  const set = _orgCollapsed(groupKey);
  const fold = !set.has(bossSession);
  if (fold) set.add(bossSession); else set.delete(bossSession);
  _orgSetCollapsed(set, groupKey);
  const sec = sec0;
  const scope = sec || document;
  scope.querySelectorAll(".sess[data-org-ancestors]").forEach(r => {
    if ((r.dataset.groupKey || "__none__") !== groupKey) return;
    const anc = (r.dataset.orgAncestors || "").split(",").filter(Boolean);
    const hidden = anc.some(a => set.has(a));
    r.classList.toggle("orghidden", hidden);
    if (hidden) r.style.display = "none"; else r.style.display = "";
  });
  const btn = rowEl.querySelector(".orgfold");
  if (btn) {
    btn.textContent = fold ? "▸" : "▾";
    btn.setAttribute("aria-expanded", fold ? "false" : "true");
    btn.title = (fold ? "Expand reports of " : "Collapse reports of ") + (rowEl.dataset.orgName || "boss");
  }
  return fold;
}
/* Every rail row uses its own `/api/sessions` snapshot. The selected chat has a
   separate live meter in the composer; mixing that value into the active rail row
   made the same row jump between the live estimate and its last-turn snapshot as
   focus changed. Rows without a measurement render nothing, never a fake 0%.
   2026-12-05 (operator: *"nell'estpanel il context è diverso da quello che vedo
   nella barra circolare del context saturation della message box"*): the ACTIVE row
   is the exception — it is the SAME chat the composer meters, so it carries the
   composer's LIVE number (`_ctxPct` from /api/context) instead of the row's
   snapshot. One chat, one number, everywhere. */
let _ctxPct = null;        // the composer's live saturation ...
let _ctxPctSid = null;     // ... and WHICH session it describes (never borrowed on a switch)
/* 2026-12-08 (operator: *"non è lo stesso codice allineato con il cerchio della message
   box"*): ONE saturation band for EVERY context ring — the composer's `#cmpCtx` and the
   rail row's `.sess-ctx` colour by these SAME thresholds. Before, a rail ring below 70%
   was the ACCENT colour, so one chat was green in the message box and amber in the left
   panel at the SAME percentage. */
function _ctxLvl(pct) { return pct >= 70 ? "hot" : (pct >= 50 ? "warn" : "ok"); }
/* ONE ring geometry for every saturation circle in the app (the rail row's pill and the
   composer's `#cmpCtx`): a track + a fill whose dash offset is the UNUSED fraction.
   `attr` is the optional id attribute of the fill, so a live repaint can address it. */
function _ringCircles(attr, pct) {
  const off = 100 - Math.max(0, Math.min(100, pct == null ? 0 : pct));
  return '<circle class="mtrk" cx="18" cy="18" r="15.9155"></circle>'
    + '<circle class="mfill"' + (attr || "") + ' cx="18" cy="18" r="15.9155" style="stroke-dashoffset:' + off + '"></circle>';
}
function _ctxRingHtml(s) {
  // 2026-12-05: the ACTIVE row is the chat the composer meters — it shows the SAME
  // live number (`_ctxPct`, /api/context) the composer ring shows, so the left panel
  // and the message box can never disagree about the selected chat. Every OTHER row
  // keeps its own /api/sessions snapshot (a stale live value from a row the operator
  // merely hovered was the JAG-431 defect this comment replaced).
  // 2026-12-08: the live number is used ONLY for the session it was measured on
  // (`_ctxPctSid`): adopting a fresh chat's id (`/api/chat/stream` names a new session)
  // used to paint the NEW row with the PREVIOUS chat's saturation until its own
  // /api/context answered.
  if (s.id === sessionId && _ctxPctSid === s.id && _ctxPct != null
      && isFinite(Number(_ctxPct))) {
    s = { ...s, ctx_pct: _ctxPct };
  }
  const _n = Number(s.ctx_pct);
  const pct = (s.ctx_pct == null || !isFinite(_n)) ? null : _n;
  if (pct == null) {
    // 2026-12-10 (operator: the rings still do not line up): a row WITHOUT a
    // ring used to render NO slot, so its age jumped left and the rings above
    // and below it lost their column. The placeholder is the SAME geometry
    // (ring + 3ch number) but hidden, so every row holds the same column.
    return '<span class="sess-ctx empty" aria-hidden="true"><span class="pill meter ok">'
      + '<svg class="mring" viewBox="0 0 36 36" aria-hidden="true">' + _ringCircles("", 0) + '</svg>'
      + '<b>' + "\u00a0\u00a0" + "%</b></span></span>";
  }
  const tip = "context: " + pct + "% of the budget (" + (s.ctx_tokens || "?") + " / "
    + (s.ctx_budget || "?") + " tokens)";
  // 2026-11-29 (operator, round 2 on the rail density): the class attribute was never
  // CLOSED before ` title=` — `<span class="pill meter title="context: …">` — so the
  // browser parsed every word of the tooltip as an attribute, the row grew to 32px and
  // the ring had no tooltip at all. Measured with CDP: `.sess` 32px, `.sess-ctx` 28px.
  // 2026-12-08: the band class is the composer's band (`_ctxLvl`), so both rings of the
  // same chat are the same colour at the same percentage.
  // 2026-12-10 (operator: too much air between ring and number): the number
  // is LEFT-aligned in its fixed 4ch box and hugs the ring — no NBSP pad,
  // a leading space would only push the digits away again. The BOX (not the
  // pad) is what holds the ring column: every value 0-99% fits in 4ch.
  return '<span class="sess-ctx"><span class="pill meter ' + _ctxLvl(pct)
    + '" title="' + esc(tip) + '">'
    + '<svg class="mring" viewBox="0 0 36 36" aria-hidden="true">' + _ringCircles("", pct) + '</svg>'
    + '<b>' + String(Math.round(pct)) + "%</b></span></span>";
}
/* The composer's numberless ring beside the model name.

   2026-12-05 (operator: "gli indicatori di context non si aggiornano nella webui, devo
   fare reload"). The guard here used to compare the COLOUR BAND (`_cmpRing === lvl`),
   so once the ring had painted "lvl-ok" it RETURNED before touching the DOM until the
   number crossed 50% or 70%. Below half the window the ring was frozen at whatever
   the last rail render drew, and the tooltip kept the old percentage too, because
   `el.title` sits after the guard. Measured: at 37% the ring stayed at 31% forever.

   The guard now compares the ROUNDED PERCENTAGE (and the band, which drives the colour
   class). A 1-point move repaints one SVG; unchanged values still short-circuit, so a
   poll every few seconds cannot thrash the DOM. */
let _cmpRing = null;          // the rounded % last painted (null = never painted)
let _cmpRingLvl = null;       // the colour band last painted
function _setCmpRing(pct) {
  const el = $("cmpCtx");
  if (!el) return;
  const p = Number(pct);
  if (pct == null || !isFinite(p)) {
    if (_cmpRing !== null) { el.hidden = true; el.innerHTML = ""; _cmpRing = null; _cmpRingLvl = null; }
    return;
  }
  // 2026-12-08: the SAME band rule as the rail row's ring (`_ctxLvl`), so the composer
  // and the left panel can never colour one chat differently.
  const lvl = "lvl-" + _ctxLvl(p);
  const shown = Math.round(p);
  if (_cmpRing === shown && _cmpRingLvl === lvl) return;   // nothing visible changed
  _cmpRing = shown;
  _cmpRingLvl = lvl;
  el.hidden = false;
  el.className = "cmp-ctx " + lvl;
  el.title = "context details · " + Math.round(p) + "% of this model's window";
  el.setAttribute("aria-label", "context details: " + Math.round(p) + "% of this model's window");
  el.innerHTML = '<svg class="mring" viewBox="0 0 36 36" aria-hidden="true">'
    + _ringCircles(' id="cmpCtxRing"', p) + '</svg>';
}
function _repaintCtx() {
  // The LH rail is a per-session snapshot; only the composer's ring follows this
  // focused chat's live `/api/context` value.
  // 2026-12-05: EXCEPT the active row — it is the same chat, so it shows the same
  // live number. `_ctxRingHtml` paints the row ONCE per rail render; the live poll
  // runs every ~5 s, so the active row's ring is repainted here, in place, without
  // rebuilding the whole rail (a full loadSessions() per poll would thrash it).
  _setCmpRing(_ctxPct);
  // 2027-01-01: the active session can have MORE THAN ONE rail copy (the
  // grouped rail and the flat list both render it); `querySelector` repainted
  // only the first in document order, so the other copy kept the snapshot
  // number and the two circular icons disagreed until a full rail render.
  // Repaint EVERY copy, like `setRunning` does for the busy marker.
  const _rows = document.querySelectorAll('.sess[data-sid="' + CSS.escape(sessionId || "") + '"]');
  if (_rows.length && _ctxPct != null && isFinite(Number(_ctxPct))) {
    const _d = _ctxDisplay || {};
    const _html = _ctxRingHtml({ id: sessionId, ctx_pct: _ctxPct,
                                 ctx_tokens: _d.tokens,
                                 ctx_budget: _d.budget });
    _rows.forEach(_row => {
      const _pill = _row.querySelector(".sess-ctx");
      if (_pill) _pill.outerHTML = _html;
    });
  }
}
/* 2026-11-20 (operator): click the composer context ring → a MINIMAL popover (the numbers
   the meter already carries) + the `compact` action. Reuses `compactNow()` (the ONE
   compaction door) — no second mechanism.
   2026-11-21 (operator): *"clicking on compact in msg box doesn't open the wanted menu
   with more context details … similar to the RH panel"* — the popover is now the SAME card
   the inspector's Context section renders (percentage + meter + state, then messages /
   tokens / budget, then `compact` + `settings`), fed by the SAME `/api/context` read
   (`_ctxDisplay`): one anatomy, one vocabulary, no second endpoint. */
let _ctxDisplay = null, _ctxPopEl = null;
function _closeCtxPop() { if (_ctxPopEl) { _ctxPopEl.remove(); _ctxPopEl = null; } }
/* 2026-11-22 (operator): *"the context command … don't duplicate code"*. ONE builder for
   the context CARD — ring + state, messages/tokens/budget, the two actions — rendered by
   the composer popover AND by the `/context` window. The inspector keeps its id-driven
   copy of the SAME anatomy (its nodes are populated by the loaders), so the vocabulary
   and the copy live once, not per surface. */
function _ctxCardHTML(d) {
  d = d || {};
  const state = d.state || "na";
  const label = state === "over" ? "above threshold"
    : (state === "near" ? "near threshold" : (state === "na" ? "n/d" : "normal"));
  const pct = (d.pct != null ? d.pct : null);
  const bar = Math.max(0, Math.min(100, (d.bar_pct != null ? d.bar_pct : (pct || 0))));
  return '<div class="ctxhead">' +
      '<span class="ctxpct">' + (pct != null ? pct : "–") + '%</span>' +
      '<div class="meter"><i class="' + (d.bar_hot ? "hot" : (state === "near" ? "near" : "")) +
        '" style="width:' + bar + '%;min-width:' + (bar > 0 ? 6 : 0) + 'px"></i></div>' +
      '<span class="ctxstate ' + esc(state) + '">' + esc(label) + '</span>' +
    '</div>' +
    '<div class="ctxrow"><span>' + esc(d.messages || "n/d") + '</span>' +
      '<span>' + esc(d.tokens || "n/d") + '</span>' +
      '<span>' + esc(d.budget || "n/d") + '</span></div>' +
    '<div class="ctxacts">' +
      '<button class="cp-compact lnk" type="button" ' +
        'title="summarize this session\'s transcript now to free up context">compact</button>' +
      '<button class="cp-settings lnk" type="button" ' +
        'title="open the shared automatic and manual compaction policy">settings</button>' +
      '<button class="cp-reset lnk" type="button" ' +
        'title="reset this session: wipe its transcript and plan — the chat stays, and what you are typing is kept">reset</button>' +
    '</div>';
}
function _ctxPopover(anchor) {
  // 2026-11-22: a stale element reference made the toggle a no-op (it thought the popover
  // was open and "closed" a node no longer in the document). Trust the DOM, not the flag.
  if (_ctxPopEl && !document.body.contains(_ctxPopEl)) _ctxPopEl = null;
  if (_ctxPopEl) { _closeCtxPop(); return; }
  const d = _ctxDisplay || {};
  const pop = document.createElement("div");
  pop.className = "ctxpop";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", "context details");
  pop.innerHTML = _ctxCardHTML(d);
  document.body.appendChild(pop);
  // 2026-11-22 ROUND 172: anchor to the ring that was CLICKED (never to "the first node
  // with this id", which a transcript could own) — the menu opens where the operator's
  // finger is, or it does not open at all.
  // 2026-11-22 ROUND 176 (operator: *"the context circle down in msg doesn't open the UI"*):
  // the card was placed with the ring's VISUAL rect inside the app's CSS root zoom
  // (`_uiZoom`, JAG-359). At 125% it landed at visual y=1364 on a 1279px window — below
  // the viewport, so the click really looked dead (measured with the zoom persisted in
  // `sf_zoom`). Divide the rect by the zoom and clamp in LAYOUT px, like `_placeMenu`.
  const z = _uiZoom();
  const vw = window.innerWidth / z, vh = window.innerHeight / z;
  const pw = pop.offsetWidth, ph = pop.offsetHeight;
  const r = (anchor || $("cmpCtx") || pop).getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(r.left / z, vw - pw - 8)) + "px";
  pop.style.top = Math.max(8, Math.min(r.top / z - ph - 8, vh - ph - 8)) + "px";
  pop.querySelector(".cp-compact").onclick = () => { _closeCtxPop(); compactNow(); };
  pop.querySelector(".cp-settings").onclick = () => { _closeCtxPop(); openSettings("compaction"); };
  pop.querySelector(".cp-reset").onclick = () => { _closeCtxPop(); resetChat(); };
  _ctxPopEl = pop;
}
document.addEventListener("click", e => {
  if (_ctxPopEl && !_ctxPopEl.contains(e.target)
      && !(e.target.closest && e.target.closest("#cmpCtx"))) _closeCtxPop();
});
/* 2026-11-22 (operator): the ring opens the card on a DELEGATED click, so a re-rendered
   composer can never leave the control without a handler. */
document.addEventListener("click", e => {
  const onRing = e.target && e.target.closest && e.target.closest("#cmpCtx");
  if (!onRing) return;
  e.preventDefault();
  _ctxPopover(onRing);
});
/* 2026-11-16 (operator): the message COUNT is gone from the rail — it cost the width
   the ctx ring needs beside the A-id. Only the compact last-use age remains ("46m",
   "4h", "2d"); the full sentence ("215 messages · last used 46 min") stays in the
   row's tooltip, so nothing is lost. */
function _sessAgeText(s) {
  // 2026-12-10 (operator: justify the rail): a 2-char age ("4h","1d") must take the
  // SAME width as a 3-char one ("20h","46m") so the ctx ring starts at the same
  // column on every row. CSS gives .n a 3ch right-aligned box; the NBSP pad keeps
  // the column even where the CSS is overridden. "now" stays unpadded (a word).
  const raw = String(s.age || "").trim().toLowerCase()
    .replace(/\s+/g, "").replace(/min$/, "m");
  if (/^[0-9][hdm]$/.test(raw)) return "\u00a0" + raw;
  return raw;
}
/* One rail row for a session. Called once PER GROUP the session belongs to. */
function _sessRowEl(s, pinnedIds, ag, groupKey, orderContainer) {
  const d = document.createElement("div");
  // org-rail-hierarchy: depth/boss/kids from reports_to (see _orgInfo) — computed
  // BEFORE className/dataset below use it. A boss (has direct reports) is tinted;
  // a report is indented by its depth; the fold arrow sits on the RIGHT,
  // immediately before the context ring, always visible.
  const _org = _orgInfo(ag);
  const _isBoss = _org.kids.length > 0;
  const _groupKey = groupKey || "__none__";
  const _collapsedSet = _orgCollapsed(_groupKey);
  const _orgHidden = _org.ancestors.some(a => _collapsedSet.has(a));
  // orgfold-left-bigger (operator, 2026-12-26): the right-side arrow was tiny
  // and the row tap (open chat) swallowed it. The fold now sits LEFT of the
  // agent name, as a big touch target with its OWN click handler (bound below,
  // stopPropagation) — a leaf row renders an empty slot of the same width so
  // names stay aligned at every depth.
  const _orgFold = _isBoss
    ? `<button type="button" class="orgfold" aria-expanded="${_collapsedSet.has(s.id) ? "false" : "true"}" aria-label="${_collapsedSet.has(s.id) ? "Expand" : "Collapse"} reports of ${esc(s.title || s.id)}" title="${_collapsedSet.has(s.id) ? "Expand" : "Collapse"} reports of ${esc(s.title || s.id)}">${_collapsedSet.has(s.id) ? "▸" : "▾"}</button>`
    : `<span class="orgfold-slot" aria-hidden="true"></span>`;
  d.className = "sess" + (pinnedIds.includes(s.id) ? " pinned" : "") + (s.id === sessionId ? " active" : "") + (runningSessions[s.id] ? " running" : "") + (namingSessions[s.id] ? " naming" : "") + (doneSessions[s.id] && s.id !== sessionId ? " done" : "") + (_isBoss ? " boss" : "") + (_orgHidden ? " orghidden" : "");
  d.dataset.sid = s.id;   // JAG-168: lets setRunning() toggle the busy marker (ALL copies)
  d.dataset.sessionOrderId = s.id;
  d.dataset.groupKey = groupKey || "__none__";
  d.dataset.orgDepth = String(_org.depth);
  d.dataset.orgAncestors = _org.ancestors.join(",");
  d.dataset.orgName = s.title || s.id;
  if (_orgHidden) d.style.display = "none";
  const fol = s.workspace ? `<span class="ws" title="workspace: ${esc(s.workspace)}">📁</span>` : "";
  const _anum = _agentNum(s);
  const _meta = _sessMeta[s.id] || {};
  const _model = _meta.model || s.model || "";
  // Metaharness paperclip (2026-12-26): a session whose MODEL is an EXTERNAL
  // harness provider (Claude Code, Codex) runs its turns on that binary instead
  // of the in-process model. The summary row carries the harness's display NAME
  // (`harness`), derived from the model — show it as a `HARNESS:<name>` chip,
  // never confused with the LLM `model` label. "" = an ordinary LLM session.
  const _hx = String(_meta.harness || s.harness || "").trim();
  // EV-30: every session IS an agent, so the chip is always its A<n>. Before the
  // roster arrives there is no id to show — never fabricate one (UP-1).
  const jid = (ag && _anum)
    ? `<span class="jid" role="button" tabindex="0" title="agent id ${esc(ag.id)} — click to see it in the org chart">A${_anum}</span>` : "";
  // 2026-11-16 (operator): the ⬢ org mark and the per-row team symbols are GONE — the
  // A-id already says "agent" and the sticky group header says which team. Team names
  // and the role stay in the row tooltip (one name per row: the title).
  const teamTip = ag ? (ag.teams || []).map(id => (_teamsById[id] || {}).name || id).join(", ") : "";
  const roleTip = (ag && ag.role) ? ("role: " + ag.role) : "";
  // The AGENTS table's VOID prompt mark: this agent runs on the bare system prompt.
  const voidMark = (_meta.prompt_chars === 0)
    ? '<span class="req" title="EMPTY ROLE.md - this agent runs on the bare system prompt">*</span>' : "";
  const pin = pinnedIds.includes(s.id) ? '<span class="pin" title="pinned session">' + uiIcon("pin") + '</span>' : "";
  d.title = [(s.messages != null ? (s.messages + " messages") : ""),
             // ROUND 175: the A-id chip is revealed only on hover, so the tooltip carries
             // it too — a hidden control must not hide its own value.
             (ag && _anum ? ("agent A" + _anum) : ""),
             (s.age ? ("last used " + s.age) : ""), roleTip,
             (teamTip ? ("team: " + teamTip) : ""),
             _model ? ("model: " + _model) : "",
             _hx ? ("external harness: " + _hx) : "",
             (_meta.prompt_chars != null ? ("ROLE.md: " + _meta.prompt_chars + " chars") : ""),
             (_org.bossName ? ("reports to " + _org.bossName) : ""),
             (_isBoss ? ("boss of " + _org.kids.length + " direct report(s)") : ""),
             (ag && ag.reports && ag.reports.length ? ("manages " + ag.reports.join(", ")) : "")]
            .filter(Boolean).join(" · ");
  // 2026-11-16 (operator): the NAME is line 1 and the code/icons line 2 — squeezing the
  // rail shrinks the name (ellipsis) and keeps the A-id below, never the opposite. The
  // ctx ring sits IMMEDIATELY after the A-id (no count between them); the age is pushed
  // right, so line 2 is one row: A-id · ring · age · ⋮.
  d.innerHTML = `${_orgFold}<span class="t">${pin}${voidMark}${esc(s.title || s.id)}</span>${jid}${_ctxRingHtml(s)}<span class="n">${_sessAgeText(s)}</span>${_hx ? `<span class="hx" title="external harness: ${esc(_hx)} — this session's turns run on this CLI, not the in-process model">HARNESS:${esc(_hx)}</span>` : ""}<span class="menu-btn" title="session actions">⋮</span>`;
  if (!_isSystemSess(s)) {
    _bindSidebarDrag(d.querySelector(".t"), "session", s.id,
      d.dataset.groupKey, orderContainer || d.parentElement);
  }
  // The fold owns its tap: bound on the button itself and stopped BEFORE the
  // row handler can treat it as "open this chat" (operator: the arrow was
  // overwhelmed by the row link on desktop and mobile). The row-level check
  // stays as a belt-and-braces guard.
  const _foldEl = d.querySelector(".orgfold");
  if (_foldEl) {
    _foldEl.onclick = e => { e.stopPropagation(); e.preventDefault(); _toggleOrgBoss(d, s.id); };
    _foldEl.onkeydown = e => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); _toggleOrgBoss(d, s.id); }
    };
  }
  d.onclick = e => {
    if (DragSort.consumeClick(e)) return;
    if (e.target.closest && e.target.closest(".orgfold")) { e.stopPropagation(); _toggleOrgBoss(d, s.id); return; }
    if (e.target.classList.contains("menu-btn")) { openSessMenu(d, s, ag); return; }
    if (e.target.closest && e.target.closest(".jid")) { e.stopPropagation(); _showAgentInOrganigram(s.id); return; }
    if (e.target.closest && e.target.closest(".sess-menu")) return;
    selectSession(s);
  };
  // JAG-395 + 2026-11-16 (operator): right-click on an agent/session opens THIS
  // row's ⋮ menu, at the pointer. It used to be assigned twice (the second handler
  // silently replaced the pointer placement) — one handler owns the gesture.
  d.oncontextmenu = e => {
    // Touch long-press arms DragSort (dragsort.js suppresses it in capture);
    // a touch-originated contextmenu here would steal the drag. Mouse
    // right-click (no touch pointerType) still opens this menu.
    if (e.pointerType === "touch") { e.preventDefault(); return false; }
    if (e.target.closest && e.target.closest("input, textarea, [contenteditable], a, .sess-menu")) return;
    e.preventDefault(); e.stopPropagation();
    openSessMenu(d, s, ag, e);
  };
  const jidEl = d.querySelector(".jid");
  if (jidEl) jidEl.onkeydown = (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); _showAgentInOrganigram(s.id); }
  };
  return d;
}
let _forceExpandActive = false;   // JAG-415: set on a redirect/selection, consumed once
/* JAG-499: API failures are not an empty session list. Keep server text out of
 * innerHTML so an error response cannot inject markup into the sidebar. */
function sessionErrorCard(error) {
  const box = $("sessions");
  if (!box) return;
  const unauthorized = /unauthorized|401|forbidden/i.test(String(error || ""));
  const card = document.createElement("div");
  card.className = "card";
  const heading = document.createElement("div");
  heading.className = "remaining";
  const strong = document.createElement("strong");
  strong.textContent = unauthorized ? "Browser is not authenticated" : "Sessions unavailable";
  heading.appendChild(strong);
  const detail = document.createElement("div");
  detail.className = "remaining u-mt6";
  detail.textContent = unauthorized
    ? "Longrun rejected this browser token, so no sessions can be listed. Update the token in Settings → Keys."
    : "Could not load sessions: " + String(error || "unknown error");
  const button = document.createElement("button");
  button.className = "ghost u-mt8";
  button.type = "button";
  if (unauthorized) {
    button.dataset.call = "openSettings";
    button.dataset.args = '["keys"]';
    button.textContent = "open Settings → Keys";
  } else {
    button.dataset.call = "loadSessions";
    button.textContent = "retry";
  }
  card.append(heading, detail, button);
  box.replaceChildren(card);
}
/* 2026-12-26 (freeze incident): a failed sessions load RETRIES ON ITS OWN with
 * backoff until the service answers. The error card alone left recovery to a
 * human pressing "retry" — after a service restart every open page sat on the
 * card (or on a blank rail) indefinitely, which read as lost data while the
 * data sat intact on disk. Recovery is the client's job: keep trying, stop on
 * the first success. An auth rejection is the one failure retry cannot fix —
 * the card already routes that to Settings → Keys, so it never schedules. */
let _sessRetryN = 0;
let _sessRetryTimer = null;
function _sessionsLoadingCard() {
  const box = $("sessions");
  if (!box) return;
  const card = document.createElement("div");
  card.className = "card";
  const line = document.createElement("div");
  line.className = "remaining";
  line.textContent = "Loading sessions\u2026";
  card.appendChild(line);
  box.replaceChildren(card);
}
function _sessionsLoadFailed(error) {
  sessionErrorCard(error);
  if (/unauthorized|401|forbidden/i.test(String(error || ""))) return;
  _sessRetryN += 1;
  if (_sessRetryTimer) return;
  const delay = Math.min(3000 * Math.pow(2, _sessRetryN - 1), 30000);
  _sessRetryTimer = setTimeout(() => {
    _sessRetryTimer = null;
    loadSessions();
  }, delay);
}
function _sessionsLoadRecovered() {
  _sessRetryN = 0;
  if (_sessRetryTimer) { clearTimeout(_sessRetryTimer); _sessRetryTimer = null; }
}
let _sessionsRefreshInFlight = null;
let _sessionsRefreshAgain = false;
function loadSessions() {
  if (_sessionsRefreshInFlight) {
    _sessionsRefreshAgain = true;
    return _sessionsRefreshInFlight;
  }
  _sessionsRefreshInFlight = Promise.resolve().then(async () => {
    try {
      do {
        _sessionsRefreshAgain = false;
        await _loadSessionsOnce();
      } while (_sessionsRefreshAgain);
    } finally {
      _sessionsRefreshInFlight = null;
    }
  });
  return _sessionsRefreshInFlight;
}
async function _loadSessionsOnce() {
  let out;
  // 4a1c5cc7f47e: naming IS backend state, so a render reconciles it. The epoch is
  // read BEFORE the request: a list that left the server before a just-arrived
  // start must not erase the marker the event just painted.
  const _namingReqEpoch = _namingEpoch;
  // 2026-12-05: the SAME rule for `running` (the marker a foreign turn's
  // `chat.run` just painted must survive this list's older `running:false`).
  const _runningReqEpoch = _runningEpoch;
  // 2026-12-26: an empty rail while a load is in flight reads as "everything is
  // gone" — paint the loading state, so a blank rail always means loading or
  // error, never a silent void.
  const _boxPre = $("sessions");
  if (_boxPre && !_boxPre.children.length) _sessionsLoadingCard();
  try {
    [out] = await Promise.all([
      api("GET", "/api/sessions"),
      loadAgents().catch(() => {}),
      loadSidebarOrder()
    ]);
  } catch (e) {
    _sessionsLoadFailed(e);
    return;
  }
  // JAG-499: API errors and malformed payloads are not valid empty lists.
  if (out && out.error) {
    _sessionsLoadFailed(out.error);
    return;
  }
  if (!out || !Array.isArray(out.sessions)) {
    _sessionsLoadFailed("Longrun returned an invalid sessions response.");
    return;
  }
  _sessionsLoadRecovered();
  if (out && Array.isArray(out.sessions)) {
    _pruneTodoOpenState(out.sessions);
    _pruneChatScrollState(out.sessions);
    _pruneDraftState(out.sessions);
  }
  const box = $("sessions");
  // rail-open-state-sync: capture the PAINTED open-state before clearing.
  // A sort/filter/drag re-render rebuilds every group from the stored list;
  // seeding that list from what is on screen keeps the operator's collapsed
  // groups collapsed instead of resurrecting whatever storage last held.
  const _paintedSecs = [...box.querySelectorAll(".sgroup")];
  const _paintedOpen = _paintedSecs
    .filter(s => !s.classList.contains("collapsed"))
    .map(s => s.dataset.groupKey).filter(Boolean);
  const _hasPainted = _paintedSecs.length > 0;
  box.innerHTML = "";
  // f853eef9ef04: ONE filter+sort state for the rail, the same spec the Control AGENTS
  // table mounts (webui/assets/filtersort.js). refreshTeams() clamps a stored
  // team id that no longer exists against the team list this render just loaded.
  if (_sessFs) _sessFs.refreshTeams();
  const fs = window.FilterSort ? FilterSort.get("sessions")
    : {sort: "updated", dir: "desc", team: "ALL", hideEmpty: false, running: false};
  const q = ($("session-search") ? $("session-search").value : "").toLowerCase();
  const hideEmpty = $("hide-empty") ? $("hide-empty").checked : false;
  (out.sessions || []).forEach(s => { if (s.id === sessionId) _setActiveTitle(s.title || s.id); });
  const _all = out.sessions || [];
  _setSessList(_all);   // JAG-479: the runs panel reads titles/ages from the REAL payload
  let pinnedIds = [];
  try { pinnedIds = _pinned(_all); } catch (e) {}   // JAG-535: passes the live list so
                                                    // the permanent system pin is included
  const _IDs = new Set(_all.map(s => s.id));
  _all.forEach(s => {
    _sessModel[s.id] = s.model || "";   // JAG-157: cache each session's model
    _sessTitle[s.id] = s.title || s.id; // JAG-479: so the panel names every row
    _sessPath[s.id] = s.path || "";     // JAG-933: its transcript file on THIS host
    // JAG-323: seed the busy marker from the authoritative server flag, so a page
    // load / refresh shows a HEADLESS run (job/routine turn) that no in-page event
    // announced. Never clobber a turn this browser is itself streaming — nor a
    // marker a running EVENT painted AFTER this list was requested (2026-12-05:
    // the stale-list race that left a foreign turn — telegram, a job — looking
    // idle for its whole duration).
    if ((_runningSeen[s.id] || 0) <= _runningReqEpoch) {
      if (s.running) runningSessions[s.id] = true;
      else if (!turnSSE[s.id]) delete runningSessions[s.id];
    }
    // 4a1c5cc7f47e: the 🏷 marker follows the SERVER flag (`/api/sessions` → `naming`),
    // exactly like `running` — reconciled only when no naming event arrived
    // after this list was requested. Before, the marker existed only as an
    // event pair, so a lost `threads.named` (hidden tab, SSE gap, a restart
    // that killed the job) left the row busy until a reload, and every
    // re-render dropped it while the run was still going.
    if ((_namingSeen[s.id] || 0) <= _namingReqEpoch) {
      if (s.naming) namingSessions[s.id] = true; else delete namingSessions[s.id];
    }
  });
  // 4a1c5cc7f47e: a deleted session must not keep a naming marker (or its epoch) forever.
  Object.keys(namingSessions).forEach(id => { if (!_IDs.has(id)) delete namingSessions[id]; });
  Object.keys(_namingSeen).forEach(id => { if (!_IDs.has(id)) delete _namingSeen[id]; });
  Object.keys(_runningSeen).forEach(id => { if (!_IDs.has(id)) delete _runningSeen[id]; });
  // JAG-479: a session that no longer EXISTS must not leave a ghost "unread" row —
  // nor a permanent "(1) bell" in the tab title.
  if (Object.keys(doneSessions).some(id => !_IDs.has(id))) {
    Object.keys(doneSessions).forEach(id => { if (!_IDs.has(id)) delete doneSessions[id]; });
    _saveUnread();
    updateDoneTitle();
  }
  const groupBy = _sessGroupBy();   // sessions-project-view: teams | projects
  const teamsOf = s => { const ag = _agents[s.id]; return ag ? (ag.teams || []).filter(t => _teamsById[t]) : []; };
  // f853eef9ef04: team scope and running-only are the SHARED filters, applied here only.
  // sessions-project-view: in PROJECT view the SAME `team` slot carries a PROJECT
  // key (ALL, __none__/__noproj__ = no workspace, or `p:<path>`), so the ONE
  // funnel scopes and sorts both views — never a second filter truth.
  const teamScope = fs.team || "ALL";
  const _scopeIsNoProj = teamScope === "__none__" || teamScope === "__noproj__";
  const inScope = groupBy === "projects"
    ? (s => teamScope === "ALL"
      || (_scopeIsNoProj ? _projKeyOf(s) === "__noproj__" : _projKeyOf(s) === teamScope))
    : (s => teamScope === "ALL"
      || (teamScope === "__none__" ? !teamsOf(s).length : teamsOf(s).includes(teamScope)));
  const visible = (out.sessions || []).filter(s =>
    // JAG-535: the permanent system session is stateless, so it is ALWAYS empty —
    // "hide empty" must never make the VEO vanish from the rail.
    (_isSystemSess(s) || !hideEmpty || (s.messages || 0) > 0)
    && (!fs.running || !!runningSessions[s.id])
    && inScope(s)
    && ((s.title || s.id || "").toLowerCase().includes(q)));
  const isPinned = id => pinnedIds.includes(id);
  visible.sort((a, b) => (pinnedIds.includes(b.id) ? 1 : 0) - (pinnedIds.includes(a.id) ? 1 : 0));
  const visibleIds = new Set(visible.map(s => s.id));
  const onlyVisible = list => _bossFirstList(list.filter(s => visibleIds.has(s.id)));
  // JAG-415: within a group, orchestrators (org agents) come FIRST, in ORG-tree
  // order — a depth-first walk of reports_to, never "last used".
  const orgRank = _orgRankMap();
  // rail-boss-first (operator 2026-12-26, screenshot: "Codebase Update Lead"
  // rendered BELOW Evolve/UI/Debugger — its own reports): a boss must ALWAYS
  // precede its reports in the rail, whatever the sort key, filter, or stored
  // drag order says. Structural invariant of the org tree, not a sort
  // preference: emit each session only after every ancestor also in the list.
  // Stable otherwise — non-org rows and same-level order keep exactly the
  // order sort/filter/drag produced. Applied via onlyVisible (teams,
  // projects, flat) and on the pinned bucket below.
  const _bossFirstList = list => {
    // Every listed session is a potential ancestor — do NOT gate on orgRank:
    // _orgRankMap excludes kind:"session" agents, so a system-session boss
    // (e.g. Architect, Janitor's boss) was invisible here and its report
    // stayed above it in Pinned (operator 2026-12-26).
    const bySess = {};
    list.forEach(s => { bySess[s.id] = s; });
    const out = [], done = new Set(), busy = new Set();
    const emit = s => {
      if (!s || done.has(s.id) || busy.has(s.id)) return;
      busy.add(s.id);
      const ag = _agents[s.id];
      const info = ag ? _orgInfo(ag) : null;
      if (info) info.ancestors.slice().reverse().forEach(aid => emit(bySess[aid]));
      busy.delete(s.id);
      done.add(s.id);
      out.push(s);
    };
    list.forEach(emit);
    return out;
  };
  const _ord = (a, b) => {
    const ra = orgRank[a.id], rb = orgRank[b.id];
    const ha = ra === undefined ? 1 : 0, hb = rb === undefined ? 1 : 0;
    if (ha !== hb) return ha - hb;
    if (!ha && ra !== rb) return ra - rb;
    return 0;   // stable: keep the server's order for ties
  };
  // JAG-535: the permanent system session sorts ABOVE everything — before any other
  // pinned row, and in the flat (no-team) list too.
  const _sysFirst = (a, b) => (_isSystemSess(a) ? 0 : 1) - (_isSystemSess(b) ? 0 : 1) || _ord(a, b);
  // f853eef9ef04: the rail's sort IS the shared spec (webui/assets/filtersort.js), the same
  // keys the Control AGENTS table offers. It is the FALLBACK order: a row the
  // operator dragged keeps its place (DragSort + /api/sidebar/order) and the sort
  // only decides where the remaining rows land — never a second order truth.
  const _mul = fs.dir === "asc" ? 1 : -1;
  const _cmpTxt = (x, y) => String(x || "").localeCompare(String(y || ""));
  const _agOf = s => _agents[s.id] || {};
  const _firstTeam = s => { const t = teamsOf(s)[0]; return t && _teamsById[t] ? (_teamsById[t].name || "") : ""; };
  // sessions-project-view: the SAME "team" sort key orders by project folder title
  // in PROJECT view — one key, both views.
  const _firstProj = s => _projNameOf(_projKeyOf(s));
  const _SESS_SORT = {
    updated: (a, b) => ((a.updated || 0) - (b.updated || 0)) * _mul || _sysFirst(a, b),
    name: (a, b) => _cmpTxt(a.title || a.id, b.title || b.id) * _mul,
    role: (a, b) => _cmpTxt(_agOf(a).role, _agOf(b).role) * _mul,
    model: (a, b) => _cmpTxt(a.model, b.model) * _mul,
    team: (a, b) => (groupBy === "projects"
      ? _cmpTxt(_firstProj(a), _firstProj(b)) * _mul
      : _cmpTxt(_firstTeam(a), _firstTeam(b)) * _mul) || _sysFirst(a, b),
    id: (a, b) => ((_agOf(a).n || 1e9) - (_agOf(b).n || 1e9)) * _mul,
    // ascending = running rows first (the natural direction of "running first")
    running: (a, b) => ((runningSessions[a.id] ? 0 : 1) - (runningSessions[b.id] ? 0 : 1)) * _mul || _sysFirst(a, b),
    leader: _sysFirst,
    manual: _sysFirst
  };
  const _keySort = _SESS_SORT[fs.sort] || _sysFirst;
  // JAG-535 survives every sort mode: the permanent system session stays first.
  const _sessSort = (a, b) => ((_isSystemSess(a) ? 0 : 1) - (_isSystemSess(b) ? 0 : 1)) || _keySort(a, b);
  // f853eef9ef04: the stored drag order IS a sort mode, never a silent override. Under any
  // other key the rank list is empty, so the chosen sort reaches EVERY row — the bug
  // was a group dragged once kept that old order and looked untouched by the sort.
  const _manual = fs.sort === "manual";
  const _stored = (g) => (_manual ? (_sidebarOrder.sessions[g] || []) : []);
  // projmenu-groupsort: the upper level sorts through the SHARED group comparator
  // (FilterSort.groupCmp) — metrics over each header's sessions. Manual keeps the
  // stored drag order (today's behaviour); any other key reorders the headers while
  // the drag still wins the moment the operator grabs one.
  const _manualG = !window.FilterSort || (fs.gsort || "manual") === "manual";
  const _gcmp = window.FilterSort ? FilterSort.groupCmp(fs.gsort || "manual", fs.gdir || "asc") : null;
  const _teamMetric = {};
  Object.values(_teamsById).forEach(t => { _teamMetric[t.id] = { name: t.name || t.id, recent: 0, count: 0 }; });
  _all.forEach(s => { teamsOf(s).forEach(tid => { const m = _teamMetric[tid]; if (!m) return;
    m.count++; if ((s.updated || 0) > m.recent) m.recent = s.updated || 0; }); });
  const teams = _sidebarOrdered(
    Object.values(_teamsById).sort((a, b) => (a.n || 0) - (b.n || 0)),
    _manualG ? _sidebarOrder.teams : [],
    t => t.id,
    (_manualG || !_gcmp) ? undefined
      : ((a, b) => _gcmp(_teamMetric[a.id] || {}, _teamMetric[b.id] || {})));
  _teamOrderBase = teams.map(t => t.id);
  _sessionOrderBase = {};

  // sessions-project-view: PROJECTS first — the same .sgroup anatomy, the same
  // Pinned bucket, the same sort/filter/first-claim rules as teams, keyed by
  // workspace. Project headers drag like team headers (browser store).
  if (groupBy === "projects") {
    delete box.dataset.flatOrderGroup;
    const _pstored = _projSessOrderLoad();
    const _pstoredFor = (g) => (_manual ? (_pstored[g] || []) : []);
    let open = _hasPainted ? _paintedOpen.slice() : _openGroups();  // rail-open-state-sync: painted DOM wins over storage
    // 2026-12-30: true only when this render BIRTHED the open list with no active session.
    let _openFirstNoSess = false;
    if (open === null) {   // first run: everything collapsed except the active session's project
      const me0 = sessionId ? _all.find(s => s.id === sessionId) : null;
      open = sessionId ? [me0 ? (_isScratchWs(me0.workspace) ? "__scratch__" : _projKeyOf(me0)) : "__noproj__"] : [];
      _openFirstNoSess = !sessionId;
      _setOpenGroups(open);
    }
    // In PROJECT view the shared `team` slot carries a project key (TRAE parity:
    // ALL, __none__/__noproj__, or `p:<workspace>`), scoped exactly like a team.
    const scoped = teamScope !== "ALL";
    const _scopeKey = _scopeIsNoProj ? "__noproj__" : teamScope;
    if (teamScope !== _lastTeamScope) {
      _lastTeamScope = teamScope;
      if (scoped && open.indexOf(_scopeKey) < 0) { open = open.concat([_scopeKey]); _setOpenGroups(open); }
    }
    if (_forceExpandActive && sessionId) {
      const me = _all.find(s => s.id === sessionId);
      const actGroups = me ? [(_isScratchWs(me.workspace) ? "__scratch__" : _projKeyOf(me))] : ["__noproj__"];
      // 2026-12-13 (operator: *"the pinned sessions … don't auto-expand on selection"*): a
      // PINNED session is drawn under `__pinned__` (the first-claim rule), NOT under its
      // project — so a reveal that opened only the project left the row hidden. Open every
      // group that HOLDS it.
      if (!scoped && isPinned(sessionId)) actGroups.push("__pinned__");
      const missing = actGroups.filter(k => open.indexOf(k) < 0);
      if (missing.length) { open = open.concat(missing); _setOpenGroups(open); }
      _forceExpandActive = false;
    }
    const groups = [];
    _projSessionOrderBase.__pinned__ = _sidebarOrdered(
      _all.filter(s => isPinned(s.id)).sort(_sessSort),
      _pstoredFor("__pinned__"), s => s.id, _sessSort, true).map(s => s.id);
    // 76f64a41f747, same as teams: the first claim is the only one, so the rail
    // never lists the same object twice.
    const _drawn = new Set();
    const pinGroup = _sidebarOrdered(visible.filter(s => isPinned(s.id)).sort(_sessSort),
      _pstoredFor("__pinned__"), s => s.id, _sessSort, true);
    pinGroup.forEach(s => _drawn.add(s.id));
    if (!scoped && pinGroup.length) groups.push({ key: "__pinned__", symbol: uiIcon("pin"), name: "Pinned", col: "var(--warn)", sessions: _bossFirstList(pinGroup) });
    // One bucket per workspace; the NAME is the folder title, never the full path —
    // parent-qualified only when two workspaces share a title (_projDisplay).
    const _seenProj = new Map();
    _all.forEach(s => {
      // 2026-12-08 (operator): agent scratch workspaces are ONE collapsed bucket —
      // they never create a per-path project bucket and never fall into "No project"
      // (a scratch session HAS a workspace; only a workspace-less one goes there).
      const k = _isScratchWs(s.workspace) ? "__scratch__" : _projKeyOf(s);
      if (!_seenProj.has(k)) _seenProj.set(k, { key: k, name: _projNameOf(k), all: [] });
      _seenProj.get(k).all.push(s);
    });
    const _pkeys = [..._seenProj.keys()];
    const _pname = k => _projDisplay(k, _pkeys);
    _seenProj.forEach(p => { p.name = _pname(p.key); });
    // projmenu-groupsort: project headers take the same shared ordering — stored
    // drag order under manual, the group's metrics (folder title / latest member
    // update / member rows) under any other key.
    const _pmetric = {};
    _seenProj.forEach((p, k) => { let r = 0;
      (p.all || []).forEach(s => { if ((s.updated || 0) > r) r = s.updated || 0; });
      _pmetric[k] = { name: p.name, recent: r, count: (p.all || []).length }; });
    const _projKeys = _sidebarOrdered(
      _pkeys.map(k => ({ id: k, name: _pname(k) })),
      _manualG ? _projOrderLoad() : [], t => t.id,
      (_manualG || !_gcmp) ? ((a, b) => String(a.name || "").localeCompare(String(b.name || "")))
        : ((a, b) => _gcmp(_pmetric[a.id] || {}, _pmetric[b.id] || {}))).map(t => t.id);
    _projOrderBase = _projKeys.slice();
    _seenProj.forEach((p, k) => { p.all.sort(_sessSort);
      _projSessionOrderBase[k] = _sidebarOrdered(p.all, _pstoredFor(k),
        s => s.id, _sessSort, true).map(s => s.id); });
    // "No project" sits right BELOW Pinned, before the projects — mirroring teams.
    if ((!scoped || _scopeIsNoProj) && _seenProj.has("__noproj__")) {
      const p = _seenProj.get("__noproj__");
      const ss = onlyVisible(p.all.filter(s => !_drawn.has(s.id)).sort(_sessSort));
      ss.forEach(s => _drawn.add(s.id));
      if (ss.length || _scopeIsNoProj) groups.push({ key: "__noproj__", symbol: "◇", name: "No project", col: "var(--dim)", sessions: ss });
    }
    _projKeys.forEach(k => {
      if (k === "__noproj__") return;   // placed above, below Pinned
      if (k === "__scratch__") return; // 2026-12-10: the dedicated bucket below
      if (scoped && k !== _scopeKey) return;   // one scope = one group
      const p = _seenProj.get(k); if (!p) return;
      const ss = onlyVisible(p.all.filter(s => !_drawn.has(s.id)).sort(_sessSort));
      ss.forEach(s => _drawn.add(s.id));
      if (ss.length || k === _scopeKey) groups.push({ key: k, symbol: "📁", name: p.name, proj: k, col: "var(--acc)", sessions: ss });
    });
    // 2026-12-08 (operator): the scratch bucket rides AFTER the real projects —
    // it is the rail's overflow drawer, not a workspace. Collapsed by default:
    // `__scratch__` is never in `open`, so the group is born collapsed. The name,
    // the ◧ symbol and the dim column say "scratch", never a fake project.
    if (_seenProj.has("__scratch__")) {
      // 2026-12-10: like every group, the bucket hides under a foreign scope and
      // opens when it IS the scope (the funnel offers it as one row).
      if (scoped && _scopeKey !== "__scratch__") { /* hidden under this scope */ }
      else {
        const p = _seenProj.get("__scratch__");
        const ss = onlyVisible(p.all.filter(s => !_drawn.has(s.id)).sort(_sessSort));
        ss.forEach(s => _drawn.add(s.id));
        if (ss.length || _scopeKey === "__scratch__") groups.push({ key: "__scratch__", symbol: "◧", name: "Agent scratch", col: "var(--dim)", sessions: ss });
      }
    }
    // 2026-12-30 (operator: on mobile the 'sessions' bottom tab shows NO sessions when you
    // are not inside a chat thread — after "Reset all chats", where `sessions.reset_all`
    // leaves `sessionId` null): the FIRST-RUN open list is seeded from the ACTIVE session's
    // group, so with no session it came out EMPTY and every group rendered COLLAPSED — the
    // drawer read as an empty rail. Open them all in that one case. Gated on `_openFirstNoSess`
    // (set only when the list was born this render), never on the stored list, so the
    // operator's own collapse-all is not fought on the next paint.
    if (_openFirstNoSess) open = _openAllGroupsFirstRun(open, groups);
    _lastGroupKeys = groups.map(g => g.key);
    groups.forEach(g => {
      const isCol = open.indexOf(g.key) < 0;
      const sec = document.createElement("div");
      sec.className = "sgroup" + (isCol ? " collapsed" : "");
      sec.dataset.groupKey = g.key;
      if (g.proj) sec.dataset.projOrderId = g.proj;
      if (g.col) sec.style.setProperty("--tcol", g.col);
      const head = document.createElement("div");
      head.className = "sgroup-h";
      // The full workspace path rides in the tooltip, so a parent-qualified name
      // can always be traced back to its checkout.
      head.title = (isCol ? "Expand " : "Collapse ") + g.name
        + (g.proj && g.proj.startsWith("p:") ? " — " + g.proj.slice(2) : "");
      // The header markup is the team header's — chev, symbol, name, count — so a
      // project reads as a team does. The ⋮ is the project's own menu (new session
      // agent locked to this workspace, copy path) — team bulk actions live on teams.
      head.innerHTML = `<span class="chev">${isCol ? "▸" : "▾"}</span>`
        + `<span class="gsym">${iconHTML(g.symbol)}</span>`
        + `<span class="gname">${esc(g.name)}</span>`
        + `<span class="gcount">${g.sessions.length}</span>`
        + (g.key === "__noproj__"
          ? '<button class="gkebab" aria-label="no-project actions" aria-haspopup="menu" title="no-project actions — new session">⋮</button>'
          : (g.proj ? '<button class="gkebab" aria-label="project actions" aria-haspopup="menu" title="project actions — new session agent, copy path">⋮</button>' : ""));
      head.onclick = e => {
        if (DragSort.consumeClick(e)) return;
        // The header kebab owns its click — it must not toggle the group.
        if (e.target.closest && e.target.closest(".gkebab")) { openProjMenu(head, g); return; }
        _toggleGroup(g.key);
      };
      // Right-click on the project header opens the SAME ⋮ menu.
      head.oncontextmenu = e => {
        if (e.pointerType === "touch") { e.preventDefault(); return false; }
        if (e.target.closest && e.target.closest("input, textarea, [contenteditable], a")) return;
        e.preventDefault();
        openProjMenu(head, g, e);
        return false;
      };
      sec.appendChild(head);
      // Bind AFTER the header is attached (same rule as teams).
      if (g.proj) {
        _bindSidebarDrag(head.querySelector(".gname"), "project", g.proj, null, box);
      }
      const bodyEl = document.createElement("div");
      bodyEl.className = "sgroup-b";
      bodyEl.dataset.groupKey = g.key;
      g.sessions.forEach(s =>
        bodyEl.appendChild(_sessRowEl(s, pinnedIds, _agents[s.id], g.key, bodyEl)));
      sec.appendChild(bodyEl);
      box.appendChild(sec);
    });
  // No teams configured -> keep the flat, header-less list (backward compatible).
  } else if (!teams.length) {
    _lastGroupKeys = [];
    box.dataset.flatOrderGroup = "__none__";
    const defaultFlat = _all.slice().sort((a, b) =>
      (isPinned(b.id) ? 1 : 0) - (isPinned(a.id) ? 1 : 0) || _sessSort(a, b));
    const flatAll = _sidebarOrdered(defaultFlat, _stored("__none__"),
      s => s.id, _sessSort, true);
    _sessionOrderBase.__none__ = flatAll.map(s => s.id);
    const flat = _sidebarOrdered(visible.slice().sort(_sessSort),
      _stored("__none__"),
      s => s.id, _sessSort, true);
    onlyVisible(flat).forEach(s =>
      box.appendChild(_sessRowEl(s, pinnedIds, _agents[s.id], "__none__", box)));
  } else {
    delete box.dataset.flatOrderGroup;
    // JAG-415: expand the active session's own team group ONLY on a redirect or a
    // selection (never on a plain re-render — else the user could not collapse the
    // group of their own active session).
    let open = _hasPainted ? _paintedOpen.slice() : _openGroups();  // rail-open-state-sync: painted DOM wins over storage
    // 2026-12-30: true only when this render BIRTHED the open list with no active session.
    let _openFirstNoSess = false;
    if (open === null) {   // first run: everything collapsed except the active session's group
      const at = sessionId ? teamsOf({ id: sessionId }) : [];   // team IDS this session is in
      open = sessionId ? (at.length ? at : ["__none__"]) : [];
      _openFirstNoSess = !sessionId;
      _setOpenGroups(open);
    }
    // 2026-11-22 (operator): *"if I filter a team I want only that team"*. A member can
    // belong to SEVERAL teams (that membership is maintained), and a session is drawn
    // once under the FIRST group that claims it — so scoping to T3 still showed the T1
    // header and its multi-team rows. A scope now renders exactly ONE group, and the
    // scope change opens it once (a collapse by the operator is not fought afterwards).
    const scoped = teamScope !== "ALL";
    if (teamScope !== _lastTeamScope) {
      _lastTeamScope = teamScope;
      if (scoped && open.indexOf(teamScope) < 0) { open = open.concat([teamScope]); _setOpenGroups(open); }
    }
    // A team the rail has never drawn (just created via the deck / Architect)
    // opens once so the hotload is visible without hunting for a collapsed
    // header. Tracked against the previous render's keys.
    try {
      const _prevKeys = _lastGroupKeys || [];
      const _fresh = teams.filter(t => _prevKeys.indexOf(t.id) < 0 && _prevKeys.length);
      if (_fresh.length) { open = open.concat(_fresh.map(t => t.id)); _setOpenGroups(open); }
    } catch (e) {}
    if (_forceExpandActive && sessionId) {
      const actTeams = teamsOf({ id: sessionId });   // team IDS this session belongs to
      const actGroups = actTeams.length ? actTeams : ["__none__"];
      // 2026-12-13 (operator: *"the pinned sessions … don't auto-expand on selection"*): a
      // PINNED session is drawn under `__pinned__` (the first-claim rule), NOT under its team
      // — so a reveal that opened only the team left the row hidden. Open every group that
      // HOLDS it.
      if (!scoped && isPinned(sessionId)) actGroups.push("__pinned__");
      const missing = actGroups.filter(k => open.indexOf(k) < 0);
      if (missing.length) { open = open.concat(missing); _setOpenGroups(open); }
      _forceExpandActive = false;
    }
    const groups = [];
    _sessionOrderBase.__pinned__ = _sidebarOrdered(
      _all.filter(s => isPinned(s.id)).sort(_sessSort),
      _stored("__pinned__"), s => s.id, _sessSort, true).map(s => s.id);
    // 76f64a41f747: one session id may be claimed by several groups (pinned + team, or
    // two teams). `_drawn` makes the first claim the only one, so the rail never
    // lists the same object twice.
    const _drawn = new Set();
    const pinGroup = _sidebarOrdered(visible.filter(s => isPinned(s.id)).sort(_sessSort),
      _stored("__pinned__"), s => s.id, _sessSort, true);
    pinGroup.forEach(s => _drawn.add(s.id));
    // A scoped team owns its rows, pinned or not: the cross-team Pinned bucket is not a
    // team and would show rows the operator asked to exclude (2026-11-22).
    if (!scoped && pinGroup.length) groups.push({ key: "__pinned__", symbol: uiIcon("pin"), name: "Pinned", col: "var(--warn)", sessions: _bossFirstList(pinGroup) });
    // JAG-415: "No team" sits right BELOW Pinned, before the teams.
    const adhocAll = _sidebarOrdered(_all.filter(s => teamsOf(s).length === 0 && !_drawn.has(s.id)).sort(_sessSort),
      _stored("__none__"), s => s.id, _sessSort);
    _sessionOrderBase.__none__ = adhocAll.map(s => s.id);
    const adhoc = onlyVisible(adhocAll);
    adhoc.forEach(s => _drawn.add(s.id));
    if ((!scoped || teamScope === "__none__") && adhoc.length) groups.push({ key: "__none__", symbol: "◇", name: "No team", col: "var(--dim)", sessions: adhoc });
    teams.forEach(t => {
      const allMembers = _sidebarOrdered(_all.filter(s => teamsOf(s).includes(t.id) && !_drawn.has(s.id)).sort(_sessSort),
        _stored(t.id), s => s.id, _sessSort);
      _sessionOrderBase[t.id] = allMembers.map(s => s.id);
      if (scoped && t.id !== teamScope) return;   // one scope = one group (2026-11-22)
      const ss = onlyVisible(allMembers);
      ss.forEach(s => _drawn.add(s.id));
      // f853eef9ef04: a scoped team stays visible even when the filters emptied it, so the
      // operator can see "this team has nothing that matches" instead of silence.
      // A brand-new team has 0 members and must still render its header —
      // otherwise "add team" creates it in the backend (recreating says
      // "already exists") while the rail shows nothing. Hotload comes from
      // the teams.updated feed handler (loadSessions + loadAgents); this
      // makes the fresh team actually visible on that reload.
      groups.push({ key: t.id, symbol: t.symbol || "•", name: t.name || t.id, id: t.id, col: t.color || "var(--acc)", sessions: ss });
    });
    // 2026-12-30 (operator: on mobile the 'sessions' bottom tab shows NO sessions when you
    // are not inside a chat thread — after "Reset all chats", where `sessions.reset_all`
    // leaves `sessionId` null): the FIRST-RUN open list is seeded from the ACTIVE session's
    // group, so with no session it came out EMPTY and every group rendered COLLAPSED — the
    // drawer read as an empty rail. Open them all in that one case. Gated on `_openFirstNoSess`
    // (set only when the list was born this render), never on the stored list, so the
    // operator's own collapse-all is not fought on the next paint.
    if (_openFirstNoSess) open = _openAllGroupsFirstRun(open, groups);
    _lastGroupKeys = groups.map(g => g.key);
    groups.forEach(g => {
      const isCol = open.indexOf(g.key) < 0;
      const sec = document.createElement("div");
      sec.className = "sgroup" + (isCol ? " collapsed" : "");
      sec.dataset.groupKey = g.key;
      if (g.id) sec.dataset.teamOrderId = g.id;
      if (g.col) sec.style.setProperty("--tcol", g.col);
      const head = document.createElement("div");
      head.className = "sgroup-h";
      head.title = (isCol ? "Expand " : "Collapse ") + g.name;
      head.innerHTML = `<span class="chev">${isCol ? "▸" : "▾"}</span>`
        + `<span class="gsym">${iconHTML(g.symbol)}</span>`
        + `<span class="gname">${esc(g.name)}${g.id ? ` <span class="gid">${esc(g.id)}</span>` : ""}</span>`
        + `<span class="gcount">${g.sessions.length}</span>`
        // 8b6ff15dc187: the No-team bucket carries the SAME bulk menu as the Control
        // deck's team headers — one route (/api/teams/__none__/…), no second engine.
        // The team ⋮ is the ONE team control: assign and new-agent live inside it.
        + (g.key === "__none__" ? '<button class="gkebab" aria-label="no-team actions" aria-haspopup="menu" title="no-team actions — every session without a team">⋮</button>'
          : (g.id ? `<button class="gkebab" aria-label="team actions" aria-haspopup="menu" title="team actions — assign, new agent, edit, bulk, delete">⋮</button>` : ""));
      head.onclick = e => {
        if (DragSort.consumeClick(e)) return;
        // The header kebab owns its click — it must not toggle the group.
        if (e.target.closest && e.target.closest(".gkebab")) { openTeamMenu(head, g); return; }
        _toggleGroup(g.key);
      };
      // 2026-11-16 (operator): right-click on the team header opens the SAME ⋮ menu.
      head.oncontextmenu = e => {
        if (e.pointerType === "touch") { e.preventDefault(); return false; }
        if (e.target.closest && e.target.closest("input, textarea, [contenteditable], a")) return;
        e.preventDefault();
        openTeamMenu(head, g, e);
        return false;
      };
      sec.appendChild(head);
      // Bind AFTER the header is attached: `_bindSidebarDrag` resolves its source
      // with closest(.sgroup[data-team-order-id]), which is null on a detached head.
      if (g.id) {
        _bindSidebarDrag(head.querySelector(".gname"), "team", g.id, null, box);
      }
      const bodyEl = document.createElement("div");
      bodyEl.className = "sgroup-b";
      bodyEl.dataset.groupKey = g.key;
      g.sessions.forEach(s =>
        bodyEl.appendChild(_sessRowEl(s, pinnedIds, _agents[s.id], g.key, bodyEl)));
      sec.appendChild(bodyEl);
      box.appendChild(sec);
    });
  }
  if (!visible.length) {
    // f853eef9ef04: distinguish "nothing exists" from "the filter hides everything".
    const filtered = teamScope !== "ALL" || hideEmpty || fs.running || !!q;
    // 2026-11-22: a team scope names itself in the empty state, so "nothing here" is
    // never mistaken for "the rail is broken".
    // sessions-project-view: in PROJECT view the scope names its folder title.
    const _scopeName = groupBy === "projects"
      ? (_scopeIsNoProj ? "No project" : _projNameOf(teamScope))
      : ((teamScope === "__none__") ? "No team"
        : ((_teamsById[teamScope] && (_teamsById[teamScope].name || _teamsById[teamScope].id)) || teamScope));
    box.innerHTML = '<div class="remaining">' +
      (filtered ? ("no sessions match this filter" + (teamScope !== "ALL" ? " in " + esc(_scopeName) : ""))
                : "no sessions yet") + '</div>';
  }
  updateSessBadge();   // JAG-357: keep the topbar badge in sync with the active session
  renderChatHead();   // JAG-480: the chat header names the session you are reading
  _paintSessView();   // sessions-project-view: the teams/projects switch follows the render
  _repaintCtx();   // JAG-424g: re-apply the context ring on the freshly rendered active row
  modelLabel();   // JAG-157: reflect the active session's model once the cache is filled
  _applyRailLevel();    // stepped level collapse survives a re-render (container classes)
  _paintRailToggle();   // d2e58ffba442: the rail's one fold control follows the real groups
  _ensureAvailableModel();   // a retired/removed model must not strand this chat
  renderRuns();   // JAG-479: the rail's count + panel rows follow the REAL payload
  _namingBtn(sessionId, !!namingSessions[sessionId]);   // 4a1c5cc7f47e: the icon follows the backend
}

// M3: module exports
export { selectSession, _railLevelReset, _agents, _sessMeta, _teamsById, _sidebarOrder, _teamOrderBase, _sessionOrderBase, _sidebarOrderSaving, loadSidebarOrder, _sidebarOrdered, _announceSidebarOrder, _persistSidebarOrder, _bindSidebarDrag, _agentNum, loadAgents, _isSystemSess, _systemPinnedIds, _pinned, _togglePin, _sessMenuFor, closeSessMenu, _wireSessMenuClose, openSessMenu, openTeamMenu, openProjMenu, _teamBulk, _bulkResult, _noTeamBulk, _openGroups, _setOpenGroups, _toggleGroup, _lastGroupKeys, _lastTeamScope, _setAllGroups, _railLevelStep, _applyRailLevel, _railLevelNextLabel, _orgRankMap, _ctxPct, _ringCircles, _ctxRingHtml, _cmpRing, _cmpRingLvl, _setCmpRing, _repaintCtx, _ctxDisplay, _ctxPopEl, _closeCtxPop, _ctxCardHTML, _ctxPopover, _sessAgeText, _sessRowEl, _forceExpandActive, sessionErrorCard, _sessionsRefreshInFlight, _sessionsRefreshAgain, loadSessions, _loadSessionsOnce, _setCtxDisplay, _setCtxPct, _setForceExpandActive, _sessGroupBy, _setSessGroupBy, _projKeyOf, _projNameOf, _projDisplay, _isScratchWs, _projOrderLoad, _projOrderSave, _projSessOrderLoad, _projSessOrderSave, _projOrderBase, _projSessionOrderBase, _paintSessView};

// M3: registry for 01-core (leaf module) — getter keeps the binding live.
Object.defineProperty(R, "_agents", { get: () => _agents });

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setCtxDisplay(v) { _ctxDisplay = v; return v; }
function _setCtxPct(v, sid) {
  _ctxPct = v;
  // 2026-12-08: the value carries its session, so a switch can never reuse it for another row.
  _ctxPctSid = (v == null ? null : (sid || sessionId));
  return v;
}
function _setForceExpandActive(v) { _forceExpandActive = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { loadSessions });
