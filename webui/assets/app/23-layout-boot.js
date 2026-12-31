/* JAG-157: live items — sessions (switch to it). Loaded when the palette opens
   so it always reflects new sessions. JAG-160: the per-MCP-server entries were
   removed; the generic "Settings ▸ MCP" item is the single MCP entry point.
   2026-11-01: no glyph on the session rows — the palette is a TEXT list, and a lone
   folder emoji on some rows (and none on the others) was the "horrible icon". */

// M3: cross-module imports
import { $, TOKEN, iconHTML, sessionId, skillGlyph, uiIcon, setTOKEN} from './01-core.js';
import { _activeNodeId, _updateTreeTools } from './02-chat-todos.js';
import { _nearBottom, _stick, ensureToken, scroll, setupPWA, updateJump, _setStick} from './03-pwa.js';
import { _draftFlush, _draftRestore, _draftSaveSoon, _historyReplaySession, _saveChatScrollState } from './04-toolcards.js';
import { _syncAttachmentBusyUI } from './05-transcript.js';
import { _slashPluginOnly, _slashPluginsOnly, _slashSkillsOnly, attachFiles, copyText, toast, _setSlashSkillsOnly, _setSlashPluginsOnly, _setSlashPluginOnly} from './06-composer.js';
import { micToggle, voiceUpgrade } from './07-voice.js';
import { SLASH_BY_ID, _slashEntry, api, loadSlashCatalog, send } from './08-slash-send.js';
import { _forceExpandActive, _lastGroupKeys, _openGroups, _repaintCtx, _setAllGroups, _railLevelStep, _railLevelNextLabel, _railLevelReset, _teamsById, _wireSessMenuClose, loadSessions, selectSession, _setForceExpandActive, _sessGroupBy, _setSessGroupBy, _projKeyOf, _projNameOf, _projDisplay, _isScratchWs, _paintSessView} from './09-sessions.js';
import { closeDirPicker, closeNewSess, createNewSession, loadHistory, newSession, reloadChat, rewindToTodo } from './10-session-actions.js';
import { loadCosts, loadCtx, loadRole } from './11-context-costs.js';
import { _syncConfigFileSaveState } from './12-settings.js';
import { _focusPlanNode, _lastPlanNode, goalMenuClose, graph, loadDocBar, loadGoal, loadGraph, loadPlan, planNodes, showConstellation } from './13-plan-goal.js';
import { _sessPath, _sessTitle, _sessList, loadApprovals, loadCompactionRef, loadImprovement, loadModels, loadStatus } from './14-models-approvals.js';
import { _closeDrawers, _setTabbarActive, _wireRunsPanel, attachIfRunning, composerBusy, connectFeed, loadRunning, reconcileRunning, refreshSendBtn, stopRun } from './15-feed.js';
import { _paintSlashHi, _placeSlashMenu, _restoreProviderDraft, _skillsCache, _slashHi, _slashItems, closeMcpJson, loadRules, loadSkills, openSkillInEditor, skillsAutocomplete, _setSlashHi} from './16-tools-panels.js';
import { closeSettings, dragify, loadDiagnostics, mountStaticSparkles, settingsWin, toggleSettings } from './17-settings-window.js';
import { _setAllInspector, _csReturn, cbStatus } from './18-inspector.js';
import { _pv, esc, loadArtifacts, loadIndexCfg } from './19-knowledge-docs.js';
import { _gitOpen, _gitTipHide, _wireObjectContextMenu, gitExpand, loadEdits, loadGit } from './20-git.js';
import { _chatSearchApply, _chatSearchMove, closeChatSearch, closeImage, toggleChatSearch } from './21-diff-markdown.js';
import { _palDyn, _palHi, _palList, paletteItems, _setPalDyn, _setPalList, _setPalHi} from './22-terminal-memory.js';

async function loadPaletteDynamic() {
  const dyn = [];
  try {
    const d = await api("GET", "/api/sessions");
    (d.sessions || []).slice(0, 40).forEach(s => dyn.push({
      label: "session \u25B8 " + (s.title || s.id),
      // 2026-12-10 (operator: "the search icon doesn't go to sessions when I click
      // sessions"): a bare selectSession(s) left the operator on the page the
      // palette was opened from (market/control) with no chat and no LH selection —
      // a click that "does nothing". A palette session pick is the SAME gesture as
      // a rail row click: back to the chat, switch the session, then reveal + flash
      // its LH row. Each step is guarded — a throw must never strand the operator.
      run: () => {
        try { _closeDrawers(); } catch (e) {}
        try { _setTabbarActive("chat"); } catch (e) {}
        selectSession(s);
        try { revealActiveSession(); } catch (e) {}
      },
    }));
  } catch (e) { /* best effort */ }
  _setPalDyn(dyn);
}
function renderPalette(q) {
  const query = (q || "").toLowerCase();
  _setPalList(paletteItems().concat(_palDyn).filter(i => i.label.toLowerCase().includes(query)));
  if (_palHi >= _palList.length) _setPalHi(Math.max(0, _palList.length - 1));
  const ul = $("palette-results");
  ul.innerHTML = _palList.map((i, n) => '<li class="pal-item' + (n === _palHi ? " hl" : "") + '" data-i="' + n + '" style="padding:8px 10px;border-radius:8px">' + esc(i.label) + '</li>').join("");
  ul.querySelectorAll(".pal-item").forEach((li, n) => { li.onclick = () => { closePalette(); _palList[n].run(); }; });
}
function paintPalHi() {
  const ul = $("palette-results"); if (!ul) return;
  const els = ul.querySelectorAll(".pal-item");
  els.forEach((el, i) => el.classList.toggle("hl", i === _palHi));
  const el = els[_palHi]; if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
}
function paletteKey(e) {
  if (e.key === "ArrowDown") { e.preventDefault(); _setPalHi(Math.min(_palHi + 1, _palList.length - 1)); paintPalHi(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); _setPalHi(Math.max(_palHi - 1, 0)); paintPalHi(); }
  else if (e.key === "Enter") { if (_palList[_palHi]) { e.preventDefault(); closePalette(); _palList[_palHi].run(); } }
}
function openPalette() {
  $("palette").hidden = false; $("palette-input").value = ""; _setPalHi(0);
  renderPalette(""); $("palette-input").focus();
  loadPaletteDynamic().then(() => renderPalette($("palette-input").value));
}
function closePalette() { $("palette").hidden = true; }
function revealToken() { const i = $("token-input"); i.type = i.type === "password" ? "text" : "password"; }
async function copyToken() {
  const v = $("token-input").value || "";
  try { await navigator.clipboard.writeText(v); }
  catch (e) { const i = $("token-input"); i.select(); document.execCommand("copy"); }
  const b = $("tokenEye");
  if (b) { const t = b.textContent; b.textContent = "✓"; setTimeout(() => { b.textContent = t; }, 900); }
}
function saveToken() {
  const v = $("token-input").value.trim();
  if (v) { localStorage.setItem("sf_token", v); } else { localStorage.removeItem("sf_token"); }
  setTOKEN(v || null);
  location.reload();
}

$("palette-open").onclick = openPalette;
/* JAG-416: the top-level tabs must carry the token in the URL, otherwise the target
   page prompts for it (or 401s) whenever its own localStorage lookup is unavailable.
   Kept as standalone functions so the tab handlers stay declarative. */
/* JAG-420: the Control deck is now an IN-PAGE sub-view (an embedded frame) so the top
   tabs swap sub-views of the SAME page and the banner never changes between tabs.
   A full-page fallback (goControlDetached) still exists. */
/* JAG-424: the topbar height to offset the Control view by. getBoundingClientRect()
   returns ZOOMED pixels, but `top:` is a CSS value that the html `zoom` scales AGAIN
   (JAG-283) — dividing by the live zoom keeps the deck flush with the banner. */
function _tabTop() {
  const h = document.getElementById("topbar");
  if (!h) return 52;
  // RH-23: this is "how much chrome sits ABOVE the app". In phone landscape the top
  // bar is a fixed LEFT RAIL that spans the full height, so its height (433 css px at
  // zoom .9) pushed the Control deck entirely BELOW the fold — the deck opened and
  // nothing appeared. A bar in the FLOW owns the top; a fixed rail owns the side.
  if (getComputedStyle(h).position === "fixed") return 0;
  const z = (typeof _zoom === "number" && _zoom > 0) ? _zoom : 1;
  return Math.round(h.getBoundingClientRect().height / z);
}
/* One tab name → its element. Adding a page means one row here, never a second
   hand-written pair of toggles that can drift out of step with the strip. */
const TAB_IDS = { sessions: "tabSessions", control: "tabControl", artifacts: "tabArtifacts",
                  market: "tabMarket" };
function _setTabs(which) {
  Object.keys(TAB_IDS).forEach(name => {
    const el = document.getElementById(TAB_IDS[name]);
    if (!el) return;
    const on = name === which;
    el.classList.toggle("active", on);
    if (on) el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current");
  });
}
/* 92f9d2fcb3fc: while the Control deck is up, #app is `inert` — and inert is INHERITED, so
   a floating editor window (a fixed box that draws above the deck) was visible but
   could not be dragged or closed (operator: "l'editor è staccato alla sua finestra
   non la riesco più a spostare o chiudere"). A DETACHED window is not part of the
   app: it leaves #app while Control is on and comes back exactly where it was. */
function _dockControlSettle() {
  const dk = document.getElementById("editorDock");
  if (!dk) return;
  const on = document.body.classList.contains("control-on");
  const floating = dk.classList.contains("ed-float") || dk.classList.contains("ed-full");
  if (dk._home && (!on || !floating)) {           // back into the row (docked, or control off)
    dk._home.insertBefore(dk, dk._homeNext || null);
    dk._home = null; dk._homeNext = null;
  } else if (on && floating && dk.parentNode && dk.parentNode.id === "app") {
    dk._home = dk.parentNode; dk._homeNext = dk.nextSibling;
    document.body.appendChild(dk);
  }
}
window._dockControlSettle = _dockControlSettle;
function _ctlShellUrl(v){
  return "/orbit?embed=1&theme=" + encodeURIComponent(localStorage.getItem("sf_theme") || "indigo")
    + (v ? "&v=" + encodeURIComponent(v) : "");
}
/* I-8: the deck is an iframe and its src was set ONCE, so a changed
   `orbit.html` stayed invisible until the whole app was reloaded (the operator
   asked twice about a control that WAS there). The shell reports its own version
   (`GET /api/orbit/shell`, mtime.size of the served file — real backend state):
   re-navigate only when it really moved, so the deck is never stale and never
   reloads for nothing. */
let _ctlShellSeen = "";
async function _ctlShellWatch(f){
  if (!f) return;
  try {
    const r = await api("GET", "/api/orbit/shell");
    const v = r && r.ok ? String(r.version || "") : "";
    if (!v) return;
    if (!_ctlShellSeen) { _ctlShellSeen = v; return; }   // the load we just made is this version
    if (_ctlShellSeen !== v) {
      _ctlShellSeen = v;
      try { f.setAttribute("src", _ctlShellUrl(v)); } catch (_) {}
    }
  } catch (_) {}
}
/* 2026-11-16: ONE reusable Control window for the Sessions page. It hosts the
   deck's own panel (`/orbit?embed=1&panel=…`) and its own editors; the rail and
   Control therefore share one implementation. The full Control tab is untouched. */
const _DP_PANELS = { agents: "Agents", jobs: "Jobs", org: "Org chart", const: "Constellation" };
let _DP = { panel: null, sid: null, loadedSid: null, trigger: null };
function _deckPanelUrl(panel, sid) {
  const theme = encodeURIComponent(localStorage.getItem("sf_theme") || "indigo");
  return "/orbit?embed=1&panel=" + encodeURIComponent(panel) + "&theme=" + theme
    + (sid ? "&session=" + encodeURIComponent(sid) : "");
}
function _dpZoom() { return (typeof _zoom === "number" && _zoom > 0) ? _zoom : 1; }
/* 2026-11-16 (operator): the floating panel is moved and resized BY HAND, and both
   survive a reload and a server restart — one geometry, in localStorage, in layout
   px (the page is zoomed, so every rect is divided by the zoom). */
function _dpGeoGet() {
  try {
    const g = JSON.parse(localStorage.getItem("sf_panel_geo") || "null");
    return (g && typeof g === "object") ? g : null;
  } catch (e) { return null; }
}
function _dpGeoSave(left, top, width, height) {
  try {
    const g = { left: Math.round(left), top: Math.round(top),
                width: Math.round(width), height: Math.round(height) };
    localStorage.setItem("sf_panel_geo", JSON.stringify(g));
    localStorage.setItem("sf_panel_w", String(g.width));
    localStorage.setItem("sf_panel_h", String(g.height));
  } catch (e) {}
}
/* 2026-12-12: the same breakpoint as the stylesheet's `@media (max-width:900px)`
   full-width panel rule. A phone must not inherit a desktop PLACE. */
function _dpNarrow() {
  try { return window.matchMedia("(max-width: 900px)").matches; } catch (e) { return false; }
}
function _dpAnchor() {
  const el = $("panelView"); if (!el) return;
  const z = _dpZoom();
  const vw = Math.round(window.innerWidth / z), vh = Math.round(window.innerHeight / z);
  const defTop = _tabTop() + 8;
  /* 2026-12-12 (operator: the Jobs window was half off-screen on a phone, "UI objects
     not visible and interactable"): a saved desktop geometry (measured 1731×637 layout
     px) cannot be clamped into a 262px layout viewport — the 48px grab-strip clamp left
     a sliver at left=321 of 393. On a narrow viewport the window FILLS the free box and
     ignores the desktop place/size; the stylesheet already intends this, inline geometry
     just used to override it. */
  if (_dpNarrow()) {
    el.style.left = "8px";
    el.style.top = defTop + "px";
    el.style.width = Math.max(120, vw - 16) + "px";
    el.style.height = Math.max(180, vh - defTop - 8) + "px";
    return;
  }
  const aside = document.querySelector('[data-col="sessions"]');
  const hidden = !aside || getComputedStyle(aside).display === "none";
  const defLeft = hidden ? 8 : Math.max(8, Math.round(aside.getBoundingClientRect().right / z) + 1);
  const geo = _dpGeoGet();
  const savedW = Number(geo && geo.width) || Number(localStorage.getItem("sf_panel_w")) || 0;
  const savedH = Number(geo && geo.height) || Number(localStorage.getItem("sf_panel_h")) || 0;
  let w = savedW || Math.min(620, Math.max(320, vw - defLeft - 12));
  let h = savedH || Math.max(280, vh - defTop - 8);
  w = Math.max(360, Math.min(w, Math.max(320, vw - 12)));
  h = Math.max(240, Math.min(h, vh - 8));
  let left = (geo && typeof geo.left === "number") ? geo.left : defLeft;
  let top = (geo && typeof geo.top === "number") ? geo.top : defTop;
  // 2026-12-10 (operator: FULLY free): a tucked window is a placed window — a
  // reload must restore it where the operator put it, not yank it back. Same
  // grab-strip clamp as the drag, so the place always stays reachable.
  const _c = _dpFreeClamp(left, top, w, h, vw, vh);
  left = _c.left; top = _c.top;
  el.style.left = left + "px";
  el.style.top = top + "px";
  el.style.width = w + "px";
  el.style.height = h + "px";
}
/* 2026-12-10 (operator: the floating Jobs window is FULLY free): the shared
   grab-strip clamp — the window may sit anywhere, even mostly off screen, but
   a 48px strip always stays in view so it can never be lost. */
function _dpFreeClamp(left, top, w, h, vw, vh) {
  const GRAB = 48;
  return {
    left: Math.max(GRAB - w, Math.min(left, vw - GRAB)),
    top: Math.max(GRAB - h, Math.min(top, vh - GRAB)),
  };
}
function _dpRailState(panel) {
  [["railAgents", "agents"], ["railJobs", "jobs"], ["railOrg", "org"], ["railConst", "const"]]
    .forEach(([id, key]) => {
      const b = $(id); if (!b) return;
      b.setAttribute("aria-expanded", panel === key ? "true" : "false");
    });
}
function _dpPaint(panel) {
  const label = _DP_PANELS[panel] || "Agents";
  if ($("pvTitle")) $("pvTitle").textContent = label;
  document.querySelectorAll("#panelView .pv-tabs button").forEach(b => {
    const on = b.dataset.panel === panel;
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.setAttribute("aria-current", on ? "page" : "false");
    if (!on) b.removeAttribute("aria-current");
  });
  _dpRailState(panel);
  _dpScopeLabel();
}
function _dpScopeLabel() {
  const el = $("pvScope"); if (!el) return;
  const t = _DP.sid ? (_sessTitle && _sessTitle[_DP.sid] ? _sessTitle[_DP.sid] : _DP.sid) : "";
  el.textContent = _DP.sid ? ("session · " + String(t).slice(0, 42)) : "no session";
  el.title = _DP.sid ? ("scoped to the active session: " + t) : "no active session";
}
/* The task the constellation should ring — same target as showConstellation. */
function _dpTaskNode() {
  const nodes = (typeof planNodes === "function" ? planNodes(graph) : ((graph && graph.nodes) || []));
  const n = (_lastPlanNode && nodes.find(x => String(x.id) === String(_lastPlanNode))) ||
            (_activeNodeId && nodes.find(x => String(x.id) === String(_activeNodeId))) ||
            nodes.find(x => x.status === "doing") || null;
  return (n && n.id != null) ? String(n.id) : null;
}
function _dpPostReady(msgs) {
  const f = $("panelFrame"); if (!f) return;
  let n = 0;
  const iv = setInterval(() => {
    try {
      if (f.contentWindow && f.contentWindow.__orbitApp && f.contentWindow.__orbitApp._ready
          && f.contentDocument && f.contentDocument.readyState === "complete") {
        (msgs || []).forEach(m => { try { f.contentWindow.postMessage(m, location.origin); } catch (_) {} });
        clearInterval(iv);
        return;
      }
    } catch (_) {}
    if (++n >= 30) clearInterval(iv);
  }, 150);
}
/* 2026-11-16 (operator): the Sessions funnel is the ONE filter control for the
   hosted panels — in the Control deck that same state scopes agents, jobs, org and
   constellation together, and it must do so here too ("no duplications"). The state
   is the FilterSort object the rail already persists; the deck mirrors it. */
function _dpFilterState() {
  try {
    if (window.FilterSort) return Object.assign({}, FilterSort.get("sessions"));
  } catch (e) {}
  return null;
}
function _dpPushFilter() {
  const el = $("panelView");
  if (!el || el.hidden) return;
  const st = _dpFilterState();
  if (st) _dpPostReady([{ type: "longrun-scope-filter", state: st }]);
}
function _dpSend(panel, opts) {
  const sid = _DP.sid || "";
  const msgs = [{ type: "longrun-show-panel", panel: panel }];
  if (panel === "jobs") {
    msgs.push({ type: "longrun-scope-session", session: sid });
  } else if (panel === "const") {
    msgs.push({ type: "longrun-focus-node", id: _dpTaskNode(), session: sid });
  } else if (sid) {
    // `silent` = the HOST's active session changed: follow it (highlight only). Without
    // it this is the seed-only message an open/panel switch sends, which never overrides
    // a selection the operator made inside the deck.
    msgs.push({ type: "longrun-focus-agent", session: sid, silent: !!(opts && opts.silent) });
  }
  const fst = _dpFilterState();
  if (fst) msgs.push({ type: "longrun-scope-filter", state: fst });
  _dpPostReady(msgs);
}
/* Hand the deck's Agents panel a team action (edit/assign): the deck owns the
   form/picker, the rail only names the team. Sent ONCE the frame is ready — a
   repeated popover open would keep closing the form under the operator. */
function _dpPostTeam(tid, action) {
  if (!tid) return;
  _dpPostReady([{ type: "longrun-team-action", team: tid, action: action }]);
}
/* Hand the deck's Agents panel ONE row editor for a session (teams/model/…). */
function _dpPostAgent(sid, kind) {
  if (!sid) return;
  _dpPostReady([{ type: "longrun-agent-editor", session: sid, kind: kind }]);
}
/* Run one of the Agents panel's own create/automate controls (same code, no copy). */
function _dpPostAgentsAction(action) {
  if (!action) return;
  _dpPostReady([{ type: "longrun-agents-action", action: action }]);
}
function _openDeckPanel(panel) {
  const el = $("panelView"); if (!el) return;
  panel = _DP_PANELS[panel] ? panel : "agents";
  if (!el.hidden && _DP.panel === panel) { _closeDeckPanel(); return; }
  if (el.hidden) _DP.trigger = document.activeElement;
  _DP.panel = panel;
  _DP.sid = sessionId || null;
  /* 2026-12-14 (operator: "I resize the panel, switch tab, and it auto-resizes"):
     the window is only (re-)anchored when it is about to be SHOWN
     (hidden -> shown: first open, or re-open after a close). A tab switch
     while the window is already up must keep the operator's manual size —
     the live inline geometry, already mirrored into `sf_panel_geo` by the
     resize/drag handlers — never a recomputed, clamped or fitted box.
     `el.hidden` still reflects the pre-call state here (it is cleared below). */
  if (el.hidden) _dpAnchor();
  const f = $("panelFrame");
  const reload = !f.getAttribute("src") || _DP.loadedSid !== _DP.sid;
  if (reload) {
    f.setAttribute("src", _deckPanelUrl(panel, _DP.sid));
    _DP.loadedSid = _DP.sid;
  }
  el.hidden = false;
  el.setAttribute("aria-hidden", "false");
  _dpPaint(panel);
  _dpSend(panel);
  try { $("pvClose").focus(); } catch (_) {}
  /* 2026-12-12 (operator: "UI objects not clearly disposed and visible in mobile
     mode"): on a narrow window the head row can be wider than the panel, and
     focusing × scrolls the `overflow:hidden` box 44px sideways — the head lost
     its first tab AND the iframe lost its left edge. The open state is the top
     of the window: pin it, always. */
  el.scrollLeft = 0; el.scrollTop = 0;
}
/* Navigation (not a toggle): reveal this panel and re-focus the active session. */
function _ensureDeckPanel(panel) {
  const el = $("panelView");
  if (el && !el.hidden && _DP.panel === panel) { _dpSend(panel); return; }
  _openDeckPanel(panel);
}
function _closeDeckPanel(silent) {
  const el = $("panelView"); if (!el || el.hidden) return;
  el.hidden = true;
  el.setAttribute("aria-hidden", "true");
  const f = $("panelFrame");
  try { if (f) f.setAttribute("src", "about:blank"); } catch (_) {}
  _DP.panel = null; _DP.loadedSid = null;
  _dpRailState(null);
  if (!silent && _DP.trigger && typeof _DP.trigger.focus === "function") {
    try { _DP.trigger.focus(); } catch (_) {}
  }
  _DP.trigger = null;
}
document.querySelectorAll("#panelView .pv-tabs button").forEach(b => {
  b.onclick = () => _openDeckPanel(b.dataset.panel);
});
[["railAgents", "agents"], ["railJobs", "jobs"], ["railOrg", "org"], ["railConst", "const"]]
  .forEach(([id, panel]) => { const b = $(id); if (b) b.onclick = () => _openDeckPanel(panel); });
if ($("pvClose")) $("pvClose").onclick = () => _closeDeckPanel();
if ($("pvControl")) $("pvControl").onclick = () => { _closeDeckPanel(true); showControl(); };
(function _dpResize() {
  const grip = $("pvResize"), corner = $("pvGrip"), el = $("panelView");
  if (!el) return;
  // The right edge changes the width; the corner changes width AND height. Both
  // persist through `_dpGeoSave`, so the next open (and the next restart) keeps the
  // window where the operator put it.
  const bind = (handle, both) => {
    if (!handle) return;
    handle.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      try { handle.setPointerCapture(e.pointerId); } catch (_) {}
      const z = _dpZoom();
      const r = el.getBoundingClientRect();
      const x0 = e.clientX, y0 = e.clientY;
      const w0 = r.width / z, h0 = r.height / z;
      const left = r.left / z, top = r.top / z;
      const maxW = Math.max(360, Math.round(window.innerWidth / z) - left);
      const maxH = Math.max(240, Math.round(window.innerHeight / z) - top);
      const move = (ev) => {
        const w = Math.max(360, Math.min(maxW, w0 + (ev.clientX - x0) / z));
        const h = both ? Math.max(240, Math.min(maxH, h0 + (ev.clientY - y0) / z)) : h0;
        el.style.width = w + "px";
        if (both) el.style.height = h + "px";
        _dpGeoSave(left, top, w, h);
      };
      const up = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });
  };
  bind(grip, false);
  bind(corner, true);
})();
/* Drag the window by its head (2026-11-16): a press on the title/blank area moves
   it; a press on a tab, the Control button or × still clicks that control.
   evo/webui-panels: the Agents/Jobs window is a FLOATING window, never an anchored
   dock — it drags at every viewport width (no smallOff lock) and keeps the place
   the operator put it. The default spawn (no saved geometry) is still the rail
   anchor via _dpAnchor, so it appears in the correct location on first open. */
(function _dpDrag() {
  const el = $("panelView"), head = el && el.querySelector(".pv-head");
  if (!el || !head) return;
  // 2026-11-22: the deck is one of the spawning windows, so it uses the ONE mover
  // (`dragify`). It keeps its OWN geometry shape through `_dpGeoSave` (left/top/width/
  // height in layout px), which is why `save` is off here: a second shape in the same
  // localStorage key would be a second truth.
  dragify(head, el, "sf_panel_geo", {
    save: false,
    // 2026-12-10 (operator: FULLY free): the Jobs window drags anywhere — top
    // edge, corners, mostly off screen — with only a grab strip kept in view.
    free: true,
    onEnd: (b) => {
      // 2026-12-12: a phone box is not a desktop place — saving it here would
      // shrink the operator's desktop window the next time they open on a PC.
      if (_dpNarrow()) return;
      const z = _dpZoom();
      _dpGeoSave(parseFloat(b.style.left) || 0, parseFloat(b.style.top) || 0,
                 b.offsetWidth / z, b.offsetHeight / z);
    },
  });
})();
/* evo/webui-panels: a resize never re-anchors a dragged window — it only pulls the
   current box back into view. A never-moved window (no saved geometry) still gets
   the rail-anchored default spawn via _dpAnchor. 2026-12-10 (operator: FULLY
   free): the pull-back keeps only the grab strip (same _dpFreeClamp as the
   drag), so a deliberately tucked window survives a viewport resize. */
function _dpClampOnly() {
  const el = $("panelView");
  if (!el || el.hidden) return;
  /* 2026-12-12: crossing into the phone breakpoint is a RE-ANCHOR, not a clamp —
     the saved desktop box is unrepresentable there and must be replaced by the
     fitted box (left=8, full free width), never squeezed to a 48px strip. */
  if (_dpNarrow()) { _dpAnchor(); return; }
  const z = _dpZoom();
  const vw = window.innerWidth / z, vh = window.innerHeight / z;
  const w = Math.min(Math.max(320, el.offsetWidth / z), Math.max(320, vw - 8));
  const h = Math.min(Math.max(200, el.offsetHeight / z), Math.max(200, vh - 8));
  const curL = parseFloat(el.style.left), curT = parseFloat(el.style.top);
  if (!isFinite(curL) || !isFinite(curT)) { _dpAnchor(); return; }
  const _c = _dpFreeClamp(curL, curT, w, h, vw, vh);
  el.style.left = _c.left + "px";
  el.style.top = _c.top + "px";
  el.style.width = w + "px";
  el.style.height = h + "px";
}
window.addEventListener("resize", () => {
  const el = $("panelView");
  if (!el || el.hidden) return;
  const geo = _dpGeoGet();
  if (_dpNarrow()) _dpAnchor();
  else if (geo && isFinite(geo.left) && isFinite(geo.top)) _dpClampOnly();
  else _dpAnchor();
  _dpPaint(_DP.panel);
});
document.addEventListener("keydown", (e) => {
  const el = $("panelView");
  if (e.key === "Escape" && el && !el.hidden) { e.preventDefault(); _closeDeckPanel(); }
}, true);
/* 2026-12-12 (operator: "the goal and other menus on bar upper to msg box do not
   disappear changing the tab page completely — market, control"): the composer
   strip's dropup (#csBody, z70), the goal menu (z90), the slash menu (z80) and the
   commit card (z60) all paint ABOVE the Control overlay (z20). A top-level page
   switch must not leave the Sessions chrome floating over the new page: return the
   borrowed strip, close every Sessions popover, and drop the commit card. */
function _closeSessionsChrome() {
  try { _csReturn(); } catch (_) {}
  try { goalMenuClose(); } catch (_) {}
  try { _gitTipHide(); } catch (_) {}
  ["plusMenu", "slashMenu", "moreMenu", "modelMenu", "qmodeMenu"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.hidden = true;
  });
}
function showControl() {
  _closeDeckPanel(true);
  _closeSessionsChrome();
  const cv = document.getElementById("controlView"); if (!cv) return;
  cv.style.top = _tabTop() + "px";
  const f = document.getElementById("controlFrame");
  if (f && !f.getAttribute("src")) f.setAttribute("src", _ctlShellUrl());
  else { try { if (f && f.contentDocument) f.contentDocument.documentElement.dataset.theme = (localStorage.getItem("sf_theme") || "indigo"); } catch (_) {} }
  _ctlShellWatch(f);   // I-8: a changed shell must not stay invisible in the deck
  cv.classList.add("on"); cv.setAttribute("aria-hidden", "false"); document.body.classList.add("control-on"); _setTabs("control");
  document.body.classList.remove("artifacts-on");
  document.body.classList.remove("market-on");
  const mv = document.getElementById("marketView"); if (mv) mv.setAttribute("aria-hidden", "true");
  const av = document.getElementById("artifactsView"); if (av) av.setAttribute("aria-hidden", "true");
  // JAG-424g: while Control is up, the Sessions page must not receive mouse OR keyboard —
  // `inert` removes it from hit-testing, focus and the a11y tree in one shot.
  const app = document.getElementById("app"); if (app) app.setAttribute("inert", "");
  _dockControlSettle();   // 92f9d2fcb3fc: a floating editor window stays usable over the deck
  try { history.replaceState(null, "", location.pathname + location.search + "#control"); } catch (_) {}
}
/* MyArtifacts: the third top-level page. Same contract as the Control deck —
   it owns the row, #app stands down, the strip marks it, the hash deep-links it. */
function showArtifacts() {
  _closeDeckPanel(true);
  _closeSessionsChrome();
  const cv = document.getElementById("controlView");
  if (cv) { cv.classList.remove("on"); cv.setAttribute("aria-hidden", "true"); }
  document.body.classList.remove("control-on");
  document.body.classList.add("artifacts-on");
  document.body.classList.remove("market-on");
  const mv = document.getElementById("marketView"); if (mv) mv.setAttribute("aria-hidden", "true");
  const av = document.getElementById("artifactsView");
  if (av) av.setAttribute("aria-hidden", "false");
  const app = document.getElementById("app"); if (app) app.setAttribute("inert", "");
  _setTabs("artifacts");
  _dockControlSettle();
  try { history.replaceState(null, "", location.pathname + location.search + "#artifacts"); } catch (_) {}
  loadArtifacts();
}
/* Marketplace: the fourth top-level page. Same contract as My Artifacts — it owns
   the row, #app stands down, the strip marks it, the hash deep-links it, and the
   page asks the catalogue (real backend state) every time it opens. */
function showMarket() {
  _closeDeckPanel(true);
  _closeSessionsChrome();
  const cv = document.getElementById("controlView");
  if (cv) { cv.classList.remove("on"); cv.setAttribute("aria-hidden", "true"); }
  document.body.classList.remove("control-on");
  document.body.classList.remove("artifacts-on");
  document.body.classList.add("market-on");
  const av = document.getElementById("artifactsView"); if (av) av.setAttribute("aria-hidden", "true");
  const mv = document.getElementById("marketView"); if (mv) mv.setAttribute("aria-hidden", "false");
  const app = document.getElementById("app"); if (app) app.setAttribute("inert", "");
  _setTabs("market");
  _dockControlSettle();
  try { history.replaceState(null, "", location.pathname + location.search + "#market"); } catch (_) {}
  if (window.LRMkt) window.LRMkt.load();
}
/* 2026-11-15 (operator): "in MCP put a button that redirect to marketplace/mcps … the
   same in the skills settings panel … etcetera." The Marketplace owns the catalogue;
   one click from a Settings panel lands on the right KIND, not on "All". */
function openMarketKind(kind) {
  closeSettings();
  if (window.LRMkt) {
    window.LRMkt.state.manage = false;
    window.LRMkt.state.kind = String(kind || "all");
  }
  showMarket();   // loads with the kind we just set
}
function showSessions(keepPanel) {
  // 2026-11-29: a hosted ORG panel's single-click asks to KEEP that float panel on
  // screen while the session opens in the LH rail/chat — so the caller may opt out of
  // the panel teardown. Every other entry point still closes it (the default).
  if (!keepPanel) _closeDeckPanel(true);
  const cv = document.getElementById("controlView"); if (cv) { cv.classList.remove("on"); cv.setAttribute("aria-hidden", "true"); }
  document.body.classList.remove("control-on");
  document.body.classList.remove("artifacts-on");
  document.body.classList.remove("market-on");
  const mv = document.getElementById("marketView"); if (mv) mv.setAttribute("aria-hidden", "true");
  const av = document.getElementById("artifactsView"); if (av) av.setAttribute("aria-hidden", "true");
  const app = document.getElementById("app"); if (app) app.removeAttribute("inert");
  _dockControlSettle();   // 92f9d2fcb3fc: put the editor back in the row, where it was
  _setTabs("sessions");
  try { history.replaceState(null, "", location.pathname + location.search); } catch (_) {}
}
/* full-page fallback: open the deck detached (kept for direct linking). */
function goControlDetached() { location.href='/orbit' + (TOKEN ? ('?token=' + encodeURIComponent(TOKEN)) : ''); }
function goControl() { showControl(); }
function goSession() { showSessions(); }
function goArtifacts() { showArtifacts(); }
function goMarket() { showMarket(); }
/* JAG-431r10: the Control deck asks US to open a task — a double-click on a
   constellation task when the deck runs EMBEDDED in the Control tab (navigating the
   iframe would trap the main app inside the deck frame). We hop to the Sessions
   sheet, switch to that session, open the Plan panel and reveal the task row. */
window.addEventListener("message", (e) => {
  const d = e.data || {};
  if (!d) return;
  /* 2026-11-16 (operator): a hosted panel changed which panel it shows (org ▸
     Constellation, a job ▸ its agent …). The HOST owns the tab strip, so move it —
     without reloading the frame, which is already showing the right panel. */
  if (d.type === "longrun-panel-request") {
    const el = $("panelView"), panel = _DP_PANELS[d.panel] ? d.panel : null;
    if (el && !el.hidden && panel && panel !== _DP.panel) {
      _DP.panel = panel;
      _dpPaint(panel); _dpRailState(panel); _dpScopeLabel();
    }
    return;
  }
  if (d.type !== "longrun-open-task") return;
  const sid = d.session || null;
  // 2026-11-29 (operator): an ORG float-panel single click opens the session but KEEPS
  // the panel up (keepPanel); every other caller still closes it before showing the chat.
  const keepPanel = !!d.keepPanel;
  if (!keepPanel) {
    try {
      const f = $("panelFrame");
      if (f && e.source && e.source === f.contentWindow) _closeDeckPanel(true);
    } catch (_) {}
  }
  try { showSessions(keepPanel); } catch (_) {}
  const switched = !!(sid && sid !== sessionId);
  if (switched) {
    try { selectSession({ id: sid }); } catch (_) {}
    // 1ff7d486083f: the Jobs → session button (and a job double-click) must ALSO center
    // the LH sessions rail on that session — the SAME procedure as the 🎯
    // button (revealActiveSession → loadSessions → _centerActiveRow). No
    // second implementation: this IS the chat-sidebar procedure.
    setTimeout(() => { try { revealActiveSession(); } catch (err) {} }, 500);
  }
  setTimeout(() => { try { _focusPlanNode(d.node); } catch (err) {} }, switched ? 500 : 60);
});
window.addEventListener("DOMContentLoaded", () => {
  if (location.hash === "#control") showControl();
  else if (location.hash === "#artifacts") showArtifacts();
  else if (location.hash === "#market") showMarket();
  mountStaticSparkles();
});
// JAG-431r4: honour a hash CHANGE too (a deep link after load, back/forward, or a
// manual URL edit). Without this, navigating from #control to #sessions left the
// Control deck up — the two views never swapped.
window.addEventListener("hashchange", () => {
  if (location.hash === "#control") showControl();
  else if (location.hash === "#artifacts") showArtifacts();
  else if (location.hash === "#market") showMarket();
  else showSessions();
});
/* ---- v0.8.1 resizable columns + panel toggles ---- */
/* JAG-361: the centre column's floor, in CSS px. A side panel may never grow so
   far that the chat drops below this. */
const CHAT_MIN_W = 420;
function _panelRoom(col) {
  const z = _pageScale();
  const app = document.getElementById("app");
  const avail = ((app || document.body).getBoundingClientRect().width / z) - 10;  // 2 resizers
  const other = document.querySelector('[data-col="sessions"]') === col
    ? '[data-col="context"]' : '[data-col="sessions"]';
  const oe = document.querySelector(other);
  const ow = (oe && getComputedStyle(oe).display !== "none")
    ? oe.getBoundingClientRect().width / z : 0;
  return Math.max(150, Math.min(1200, avail - ow - CHAT_MIN_W - _dockRoomW(z) - _toolsRoomW(z)));
}
/* JAG-368: the editor dock, when it is a real layout COLUMN (not a fixed overlay),
   steals room from the row. The panel clamps must account for it, otherwise the chat
   floor is violated and _fitPanels() can never bring the row back inside the viewport. */
function _dockRoomW(z) {
  const d = document.getElementById("editorDock");
  if (!d || d.hidden) return 0;
  if (getComputedStyle(d).position === "fixed") return 0;   // overlay: takes no layout room
  const w = d.getBoundingClientRect().width;
  return w > 1 ? w / z : 0;
}
function _toolsRoomW(z) {
  const tools = document.getElementById("toolsBar");
  if (!tools || getComputedStyle(tools).display === "none"
      || getComputedStyle(tools).position === "fixed") return 0;
  return tools.getBoundingClientRect().width / z;
}
/* JAG-369: the editor dock is a `flex: 0 0 auto` column, so the flex algorithm never
   shrinks it. If it grows wider than the room the two side panels + the chat floor
   leave, the row overflows to the RIGHT and the inspector (#rail) is pushed off the
   viewport — clipped away, as if it vanished. That must not happen: only the collapse
   arrows may hide a panel. This is the mirror of _panelRoom(), from the dock's side. */
function _dockMaxW() {
  const z = _pageScale();
  const app = document.getElementById("app");
  const avail = ((app || document.body).getBoundingClientRect().width / z) - 10;  // 2 resizers
  const shown = el => !!el && getComputedStyle(el).display !== "none"
    && getComputedStyle(el).position !== "fixed";
  let side = 0;
  const sess = document.querySelector('[data-col="sessions"]');
  const ctx = document.querySelector('[data-col="context"]');
  if (shown(sess)) side += sess.getBoundingClientRect().width / z;
  if (shown(ctx)) side += ctx.getBoundingClientRect().width / z;
  return Math.max(320, avail - side - CHAT_MIN_W - _toolsRoomW(z));
}
window._dockMaxW = _dockMaxW;
/* Clamp BOTH panels so the chat keeps CHAT_MIN_W. Runs when a width is restored,
   the window resizes or the zoom changes — never while you drag (so the drag is
   exact), only when something else changed the available space. */
function _fitPanels() {
  const z = _pageScale();
  const sess = document.querySelector('[data-col="sessions"]');
  const ctx = document.querySelector('[data-col="context"]');
  const shown = el => !!el && getComputedStyle(el).display !== "none"
    && getComputedStyle(el).position !== "fixed";   // JAG-368: a fixed DRAWER is not a column
  const lv = shown(sess), rv = shown(ctx);
  // JAG-369: the dock (a `0 0 auto` column) can shove the inspector off the right edge.
  // Cap it here so ANY event that re-fits the row (window resize, zoom, dock open) heals it.
  const dk = document.getElementById("editorDock");
  if (dk && !dk.hidden && getComputedStyle(dk).position !== "fixed") {
    const cap = _dockMaxW();
    if (dk.getBoundingClientRect().width / z > cap + 0.5) dk.style.width = Math.round(cap) + "px";
  }
  if (!lv && !rv) return;
  const app = document.getElementById("app");
  const avail = ((app || document.body).getBoundingClientRect().width / z) - 10;
  let lw = lv ? sess.getBoundingClientRect().width / z : 0;
  let rw = rv ? ctx.getBoundingClientRect().width / z : 0;
  let over = (lw + rw) - (avail - CHAT_MIN_W - _dockRoomW(z) - _toolsRoomW(z));
  if (over <= 0) return;
  const order = (lv && rv)
    ? (lw >= rw ? [[sess, "l"], [ctx, "r"]] : [[ctx, "r"], [sess, "l"]])
    : (lv ? [[sess, "l"]] : [[ctx, "r"]]);
  for (const pair of order) {
    if (over <= 0) break;
    const el = pair[0], tag = pair[1];
    const cur = (tag === "l") ? lw : rw;
    const take = Math.min(over, Math.max(0, cur - 150));
    if (take <= 0) continue;
    const w = Math.round(cur - take);
    el.style.width = w + "px"; el.style.flex = "0 0 " + w + "px";
    if (tag === "l") lw = w; else rw = w;
    over -= take;
  }
  _paintPaneState();
}
/* JAG-368: a panel is either a real flex COLUMN (wide layouts) or a fixed DRAWER
   (narrow layouts). The same grip resizes whichever it currently is — and it now runs
   on POINTER events, so a MOUSE, a finger or a pen all work (before it was mouse-only,
   so on a phone the panels could not be resized at all). */
function _isDrawer(col) {
  return !!col && getComputedStyle(col).position === "fixed";
}
function _drawerVar(key) { return key === "sf_w_left" ? "--drawer-w-left" : "--drawer-w-right"; }
/* Place each grip on the INNER edge of its panel while that panel is an on-screen
   drawer (its flex position is meaningless then — it is position:fixed). */
function positionDrawerResizers() {
  // JAG-381: publish the bottom-chrome height so an open drawer (and its grip) ends
  // ABOVE the mobile tab bar instead of under it — the nav must stay reachable, not
  // hidden behind the drawer. On desktop the tab bar is display:none, so this is 0.
  const tb = document.getElementById("tabbar");
  // RH-21: "bottom chrome" means a bar IN THE FLOW at the bottom edge. In phone
  // landscape the same element is a fixed RIGHT rail, so its `offsetHeight` is the
  // whole viewport — publishing that would end every drawer 390 px above the bottom.
  // The discriminator is `position`, not the height: a rail owns the side, not the bottom.
  const tbs = tb ? getComputedStyle(tb) : null;
  const bh = (tbs && tbs.display !== "none" && tbs.position !== "fixed") ? tb.offsetHeight : 0;
  document.documentElement.style.setProperty("--sf-bottombar", bh + "px");
  const spec = [
    { el: $("resize-left"), sel: '[data-col="sessions"]', side: "left" },
    { el: $("resize-right"), sel: '[data-col="context"]', side: "right" },
  ];
  for (const s of spec) {
    if (!s.el) continue;
    const col = document.querySelector(s.sel);
    if (!_isDrawer(col) || !_panelShown(s.sel)) { s.el.style.left = ""; s.el.style.right = ""; continue; }
    const r = col.getBoundingClientRect();
    // JAG-381: centre the (now 16px, touch-sized) grip ON the border so half lies over
    // the drawer and half over the chat — an 8px sliver was too thin for a finger.
    // offsetWidth is 0 while hidden, so fall back to the CSS default.
    const half = Math.round((s.el.offsetWidth || 16) / 2);
    const edge = (s.side === "left") ? r.right : r.left;
    s.el.style.left = Math.round(edge - half) + "px";
    s.el.style.right = "";
  }
}
function bindResizer(handle, colSel, sign, key) {
  const col = document.querySelector(colSel);
  if (!handle || !col) return;
  const saved = parseInt(localStorage.getItem(key) || "", 10);
  // JAG-361: a FIXED width (0 0) so a drag moves the panel by exactly the pixels
  // you drag; _fitPanels() then clamps it against the centre column's floor.
  if (saved) { col.style.width = saved + "px"; col.style.flex = "0 0 " + saved + "px"; }
  const dSaved = parseInt(localStorage.getItem(key + "_d") || "", 10);
  if (dSaved) document.documentElement.style.setProperty(_drawerVar(key), dSaved + "px");
  _fitPanels();
  handle.addEventListener("pointerdown", e => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    // JAG-363: a CLICK on the border — or a press-and-hold — must NEVER move the
    // panel. The resize engages only once the pointer really travels (> 4px).
    e.preventDefault();
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    const z = _pageScale();
    const drawer = _isDrawer(col);
    const startX = e.clientX;
    const startW = drawer ? col.getBoundingClientRect().width
                          : col.getBoundingClientRect().width / z;
    const room = _panelRoom(col);
    let dragging = false;
    const move = ev => {
      const dx = ev.clientX - startX;
      if (!dragging) {
        if (Math.abs(dx) < 4) return;   // a click (1-3px wobble) is not a drag
        dragging = true; handle.classList.add("active");
      }
      if (drawer) {
        // a fixed drawer is bounded by the viewport, not by the chat floor
        const w = Math.max(180, Math.min(Math.round(_vw() - 40), startW + sign * dx));
        document.documentElement.style.setProperty(_drawerVar(key), w + "px");
        localStorage.setItem(key + "_d", String(Math.round(w)));
        positionDrawerResizers();
      } else {
        // JAG-361: bounded by the room the centre column leaves — so the panel stops
        // growing at the floor instead of being redistributed by the flex algorithm.
        const w = Math.max(150, Math.min(room, startW + sign * dx / z));
        col.style.width = w + "px"; col.style.flex = "0 0 " + w + "px";
        _paintPaneState();   // keep the pane toggles honest while the width moves
      }
    };
    const up = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", up);
      handle.classList.remove("active");
      if (!dragging) { try { handle.releasePointerCapture(e.pointerId); } catch (_) {} return; }
      if (!drawer) localStorage.setItem(key, String(Math.round(col.getBoundingClientRect().width / _pageScale())));
      positionDrawerResizers();
      _paintPaneState();
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", up);
    document.addEventListener("pointercancel", up);
  });
}
bindResizer($("resize-left"), '[data-col="sessions"]', 1, "sf_w_left");
bindResizer($("resize-right"), '[data-col="context"]', -1, "sf_w_right");
/* 2026-11-08: each pane has ONE topbar toggle that reports only its own pane. */
/* JAG-358: which side is an OVERLAY (a fixed drawer) vs a real layout column.
   The thresholds must match the CSS exactly — the sessions panel is a drawer at
   <=900, the inspector at <=1100 — otherwise the arrow toggles a class that has
   no CSS and the click looks dead. */
/* JAG-366: use the LAYOUT viewport (clientWidth) — the SAME width the CSS media
   queries use — so the JS thresholds can never disagree with the CSS overlays.
   `window.innerWidth` can be stale (device emulation / visual viewport / zoom). */
function _vw() { return document.documentElement.clientWidth || window.innerWidth; }
function _overlayLeft() { return _vw() <= 900; }
function _overlayRight() { return _vw() <= 1100; }
function _toggleMobileDrawer(side) {
  const body = document.body;
  const cls = side === "left" ? "show-left" : "show-right";
  const opening = !body.classList.contains(cls);
  _closeDrawers();
  if (opening) {
    // 2026-12-27: opening the drawer is showing the rail again, so a stepped fold
    // from earlier must not hide every row inside it.
    if (side === "left") _railLevelReset();
    body.classList.add(cls);
    const active = document.querySelector("#tabbar button.active");
    const activeName = active && active.dataset.tab;
    const tab = side === "left" ? "sessions"
      : (["tasks", "context", "git", "feed"].includes(activeName) ? activeName : "context");
    _setTabbarActive(tab);
    const backdrop = $("backdrop");
    if (backdrop) backdrop.classList.add("show");
  } else {
    _setTabbarActive("chat");
  }
  _settleHandles();
}
/* 2026-11-08: the collapsed panes are remembered — hiding the inspector is a working
   setup, not a per-session accident, so it must survive a reload. */
function _persistPanes() {
  try {
    localStorage.setItem("sf_panes", JSON.stringify({
      l: document.body.classList.contains("collapsed-left") ? 1 : 0,
      r: document.body.classList.contains("collapsed-right") ? 1 : 0 }));
  } catch (e) {}
}
function _restorePanes() {
  let v = null;
  try { v = JSON.parse(localStorage.getItem("sf_panes") || "null"); } catch (e) { v = null; }
  if (!v) return;
  // A DRAWER class is transient (a phone overlay) and is never stored: only the
  // desktop column state comes back, and only as far as the layout has a column.
  document.body.classList.toggle("collapsed-left", !!v.l);
  document.body.classList.toggle("collapsed-right", !!v.r);
}
function toggleLeftPanel() {
  // Read BEFORE the flip: the DESKTOP class HIDES the panel (`collapsed-left`), the
  // overlay one SHOWS it — so "was it on screen" is the only honest test of which
  // way this click goes (967cf40eaef4 pins the two lines below verbatim).
  const wasShown = _panelShown('[data-col="sessions"]');
  if (_vw() <= 900) return _toggleMobileDrawer("left");
  else document.body.classList.toggle(_overlayLeft() ? "show-left" : "collapsed-left");
  // 2026-12-27: only the SHOW direction clears the stepped fold — hiding the panel
  // must never cost the operator the fold they chose.
  if (!wasShown) _railLevelReset();
  _persistPanes();
  _settleHandles();
}
function toggleRightPanel() {
  if (_vw() <= 900) return _toggleMobileDrawer("right");
  else document.body.classList.toggle(_overlayRight() ? "show-right" : "collapsed-right");
  _persistPanes();
  _settleHandles();
}
/* JAG-358: a panel counts as shown only when it is really VISIBLE ON SCREEN — not
   display:none, not zero-sized, and overlapping the viewport. The narrow-layout
   drawer is parked off-screen with a transform; counting it as "shown" flung the
   handle past the edge, which is why the arrows looked detached and dead. */
function _panelShown(sel) {
  const el = document.querySelector(sel);
  if (!el) return false;
  const cs = getComputedStyle(el);
  if (cs.display === "none" || cs.visibility === "hidden") return false;
  const r = el.getBoundingClientRect();
  if (r.width <= 1 || r.height <= 1) return false;
  return r.right > 1 && r.left < _vw() - 1;
}
/* JAG-357: the topbar shows the active session's name whenever the sessions panel
   is not on screen, so hiding the panel never hides which session you are in. */
let _activeTitle = "";
function updateSessBadge() {
  const b = $("sessBadge");
  if (!b) return;
  const on = !_panelShown('[data-col="sessions"]') && !!_activeTitle;
  b.hidden = !on;
  // 2026-11-01: no glyph. The badge used to be "🗂 <title>" and, clipped to a sliver
  // in a narrow bar, it rendered as a lone folder emoji — the "horrible icon" the
  // operator saw. The title alone ellipsizes honestly.
  if (on) b.textContent = _activeTitle;
}
/* JAG-480: the chat's own header shows the ACTIVE session's exact name and id. The
   name is what the rail's search box matches, so keeping it visible (and copyable)
   at the top of the transcript lets you find the session again after collapsing its
   group or the whole panel. Real backend truth: the title comes from /api/sessions
   (`_sessTitle`), never a locally invented label. */
function renderChatHead() {
  const head = $("chatHead"); if (!head) return;
  const t = sessionId ? (_sessTitle[sessionId] || _activeTitle || "") : "";
  head.hidden = !sessionId;
  if (!sessionId) return;
  const tt = $("chatHeadTitle"), ii = $("chatHeadId");
  // ROUND 181: the accessible name must CONTAIN the visible text (WCAG 2.5.3); a fixed
  // "copy this session's name and id" labelled a button that reads otherwise (axe 4.14).
  if (tt) { const n = t || "(untitled)";
    tt.textContent = n; tt.title = "click to copy the session name and id";
    tt.setAttribute("aria-label", n + " — copy the session name and id"); }
  if (ii) ii.textContent = sessionId;
}
function _copySessionName() {
  const t = sessionId ? (_sessTitle[sessionId] || _activeTitle || "") : "";
  const payload = t ? (t + "\n" + sessionId) : sessionId;
  if (!payload) { toast("no session selected"); return; }
  Promise.resolve(copyText(payload)).then(ok =>
    toast(ok ? "session name copied" : "copy failed", ok ? "ok" : "err"));
}
/* JAG-933: the session's FILE, not its name — the absolute path of the transcript
   the server persists, so it can be handed to another agent ("read the chat stored
   in this path") or pasted into an editor/shell. The path is quoted from the server
   payload (`/api/sessions` → `row.path`): the data home is a machine setting, so a
   path rebuilt in the browser would be a guess. Nothing is copied when the server
   reported no path — an empty clipboard is worse than an honest failure. */
function _copySessionPath() {
  const p = sessionId ? (_sessPath[sessionId] || "") : "";
  if (!p) { toast("session file path unavailable"); return; }
  Promise.resolve(copyText(p)).then(ok =>
    toast(ok ? "session file path copied" : "copy failed", ok ? "ok" : "err"));
}
/* JAG-428: reveal the ACTIVE session in the left rail — from anywhere (typically the
   chat), even when its team group (or the whole panel) is collapsed. Opens the panel,
   expands every group that holds the session, scrolls its row to the CENTER and flashes
   it. Reuses the existing `_forceExpandActive` path so it stays consistent with
   selectSession / deep-link behaviour. */
function revealActiveSession() {
  if (!sessionId) { toast("no active session"); return; }
  if (!_panelShown('[data-col="sessions"]')) {           // (a) the panel itself
    if (_overlayLeft()) document.body.classList.add("show-left");
    else document.body.classList.remove("collapsed-left");
    _settleHandles();
  }
  // 2026-12-27: unfold ONLY when the reveal would land on a row the fold hides —
  // revealing an already-visible row leaves the operator's fold alone. After a panel
  // re-open the fold is already cleared (toggleLeftPanel), so this is the belt.
  {
    const ar = document.querySelector('#sessions .sess.active');
    // A row that is NOT THERE is not a folded row (a filtered list must not cost the
    // operator their fold), and a row measuring 0 inside a HIDDEN panel says nothing
    // about the fold either — only a SHOWN panel whose active row measures 0 proves
    // the fold is hiding it.
    if (ar && _panelShown('[data-col="sessions"]')
        && ar.getBoundingClientRect().height === 0) _railLevelReset();
  }
  _setForceExpandActive(true);                              // (b) expand its group(s) + re-render
  const sec = $("session-search"); if (sec && sec.value) sec.value = "";   // don't hide it behind a filter
  // 296680ba48ca: a cleared filter must not leave an empty search row open over the list.
  if (sec && sec.value === "") {
    const row = $("railSearchRow"); if (row) row.hidden = true;
    const btn = $("railSearch"); if (btn) btn.setAttribute("aria-expanded", "false");
  }
  Promise.resolve(loadSessions()).then(() =>
    requestAnimationFrame(() => setTimeout(_centerActiveRow, 60)));
}
function _centerActiveRow() {
  const el = document.querySelector('#sessions .sess.active');
  if (!el) { toast("session not visible — clear the search / hide-empty filter"); return; }
  try { el.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" }); }
  catch (e) { try { el.scrollIntoView(); } catch (e2) {} }
  el.classList.add("dotflash");
  setTimeout(() => el.classList.remove("dotflash"), 1300);
}
/* JAG-428: clicking the active-session badge (shown when the panel is collapsed) is the
   same gesture as 🎯 — reveal + center the session. */
function _bindSessBadgeReveal() {
  const b = $("sessBadge");
  if (b && !b._revealBound) { b._revealBound = true; b.style.cursor = "pointer";
    b.title = "click to reveal this session in the sessions panel";
    b.onclick = () => revealActiveSession(); }
}
/* JAG-358: the true ratio between a CSS `left` value and the pixels
   getBoundingClientRect() reports. The app scales the page with `zoom` on <html>
   (JAG-283); engines disagree on whether that zoom also multiplies a fixed
   element's `left`. A one-off probe measures the real factor, so the handles sit
   on the border everywhere instead of trusting getComputedStyle().zoom. */
function _pageScale() {
  let p = document.getElementById("_sfProbe");
  if (!p) {
    p = document.createElement("i");
    p.id = "_sfProbe";
    p.style.cssText =
      "position:fixed;left:100px;top:-9999px;width:1px;height:1px;pointer-events:none;visibility:hidden";
    (document.body || document.documentElement).appendChild(p);
  }
  const s = p.getBoundingClientRect().left / 100;
  return (s && isFinite(s) && s > 0) ? s : 1;
}
function _paintPaneState() {
  updateSessBadge();
  // ONE button per pane: it reports its own panel and nothing else, so the two states
  // can never fight (the edge arrows used to swap side + glyph).
  const L = $("paneLeftBtn"), R = $("paneRightBtn");
  if (L) L.setAttribute("aria-pressed", _panelShown('[data-col="sessions"]') ? "true" : "false");
  if (R) R.setAttribute("aria-pressed", _panelShown('[data-col="context"]') ? "true" : "false");
  positionDrawerResizers();   // JAG-368: keep a drawer's inner grip glued to its edge
  // 2026-11-16: the Control window rides the rail's inner edge (resize/toggle/drawer).
  const _pv = $("panelView");
  if (_pv && !_pv.hidden) _dpAnchor();
}
/* JAG-358: re-glue for a few frames after anything that can move a panel (a
   toggle, a load, a CSS transition) — one call can land before layout settles. */
function _settleHandles() {
  _fitPanels();   // JAG-361: the panels must fit before the handles are glued
  updateJump();   // 2026-11-01: the jump control is measured from the log's bottom edge
  // Two frames is enough to re-glue after a transition; the old 24-frame loop
  // re-measured the whole shell on every resize/zoom for no extra accuracy.
  let n = 0;
  const tick = () => { _paintPaneState(); if (++n < 2) requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
}
// 2026-11-08: ordinary buttons now — no shared border with the resize grip, no
// pointer-up dance needed. Ctrl/⌘ B mirrors the IDE shortcut for the sessions pane.
$("paneLeftBtn").onclick = () => toggleLeftPanel();
$("paneRightBtn").onclick = () => toggleRightPanel();
addEventListener("keydown", e => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  if (String(e.key || "").toLowerCase() !== "b") return;
  const t = e.target;
  if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
  e.preventDefault();
  toggleLeftPanel();
});
addEventListener("resize", _settleHandles);
addEventListener("load", _settleHandles);
// JAG-358: a drawer slides in with a transform transition — re-glue when it ends.
document.addEventListener("transitionend", _paintPaneState, true);
// JAG-357/JAG-358: re-glue the handles on ANY layout change of the shell (a
// programmatic width, a flex re-flow, a font swap), not only on a window resize.
if (window.ResizeObserver) {
  const _ro = new ResizeObserver(() => _paintPaneState());
  const _sl = document.querySelector('[data-col="sessions"]');
  const _sr = document.querySelector('[data-col="context"]');
  const _ap = document.getElementById("app");
  if (_sl) _ro.observe(_sl);
  if (_sr) _ro.observe(_sr);
  if (_ap) _ro.observe(_ap);
}
_restorePanes();
_settleHandles();
$("palette-input").addEventListener("input", e => { _setPalHi(0); renderPalette(e.target.value); });
$("palette-input").addEventListener("keydown", paletteKey);
$("palette").addEventListener("click", e => { if (e.target.id === "palette") closePalette(); });
$("mcpJsonWin").addEventListener("click", e => { if (e.target.id === "mcpJsonWin") closeMcpJson(); });
{ // debounce: rebuilding the whole rail on every keystroke janked the search box
  let _ssT = null;
  $("session-search").addEventListener("input", () => {
    clearTimeout(_ssT); _ssT = setTimeout(loadSessions, 150);
  });
}
{ const _cfgText = $("cfgFileText"); if (_cfgText) _cfgText.addEventListener("input", _syncConfigFileSaveState); }
document.addEventListener("DOMContentLoaded", _wireRunsPanel);   // M3: deferred (was a top-level call) — JAG-479: the running/unread popover reads real state and follows it
document.addEventListener("DOMContentLoaded", _wireSessMenuClose);   // M3: deferred (was a top-level call) — 2026-11-16: one listener closes the session ⋮ menu (reopens cleanly)
document.addEventListener("DOMContentLoaded", _wireObjectContextMenu);   // M3: deferred (was a top-level call) — 2026-11-16: right-click means something on every object
{ const _chc = $("chatHeadCopy"); if (_chc) _chc.onclick = _copySessionName; }   // JAG-480
/* ROUND 174 (operator): the NAME itself copies the session (name + id) and the id appears
   under it on hover/focus; the ⧉ button stays for touch and keyboard. Enter/Space work. */
{ const _cht = $("chatHeadTitle");
  if (_cht) {
    _cht.onclick = _copySessionName;
    _cht.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); _copySessionName(); } };
  } }
{ const _chp = $("chatHeadPath"); if (_chp) _chp.onclick = _copySessionPath; }   // JAG-933
$("chatSearchToggle").onclick = toggleChatSearch;
$("chatSearchClose").onclick = closeChatSearch;
$("chatSearchPrev").onclick = () => _chatSearchMove(-1);
$("chatSearchNext").onclick = () => _chatSearchMove(1);
$("chatSearchInput").addEventListener("input", () => _chatSearchApply(true));
$("chatSearchInput").addEventListener("keydown", e => {
  if (e.key === "Escape") { e.preventDefault(); closeChatSearch(); }
  else if (e.key === "Enter") { e.preventDefault(); _chatSearchMove(e.shiftKey ? -1 : 1); }
});
$("chatReloadBtn").onclick = () => reloadChat();
/* d2e58ffba442: one toggle per rail head — the click reads the DOM for the direction, the
   glyph carries the state, the name says what the click WILL do. */
function _railGroupsOpen() {
  // rail-open-state-sync: the painted DOM is the truth (see _paintGroupOpen).
  // Reading storage here let the button claim a state the page was not in
  // after any in-place fold. Fall back to storage only before first paint.
  const secs = [...document.querySelectorAll("#sessions .sgroup")];
  if (secs.length) return secs.some(s => !s.classList.contains("collapsed"));
  const open = _openGroups() || [];
  return (_lastGroupKeys || []).some(k => open.indexOf(k) >= 0);
}
function _paintRailToggle() {
  const b = $("railToggleAll"); if (!b) return;
  const isOpen = _railGroupsOpen();
  b.classList.toggle("is-open", isOpen);
  /* Stepped level collapse (2026-12-26): the name says the NEXT level step. */
  const l = _railLevelNextLabel();
  b.title = l; b.setAttribute("aria-label", l);
}
function _anyInspOpen() {
  return [...document.querySelectorAll("#inspector section[data-insp] .insp-body")]
    .some(x => !x.hidden);
}
function _paintInspToggle() {
  const b = $("inspToggleAll"); if (!b) return;
  const isOpen = _anyInspOpen();
  b.classList.toggle("is-open", isOpen);
  const l = isOpen ? "collapse all inspector sections" : "expand all inspector sections";
  b.title = l; b.setAttribute("aria-label", l);
}
$("railToggleAll").onclick = () => _railLevelStep();
$("inspToggleAll").onclick = () => _setAllInspector(!_anyInspOpen());
/* A manual open/close of ONE group or one CoT repaints the aggregate toggle, so the
   icon can never claim a state the page is not in (`toggle` does not bubble, hence
   the capture phase). */
if ($("log")) $("log").addEventListener("toggle", () => _updateTreeTools(), true);
/* 2026-11-07 (operator): the queue/steer mode is ONE icon button with a two-item
   popup — the native <select> spent ~60px of the composer row to say one word. The
   glyph IS the current mode (queue = a list that waits, steer = an aim), the popup is
   the choice, and `sf_qmode` stays the ONE stored value every send path reads. */
function _qmode() { return localStorage.getItem("sf_qmode") || "queue"; }
function _qmodePaint() {
  const m = _qmode(), b = $("qmodeBtn"); if (!b) return;
  const steer = m === "steer";
  b.setAttribute("aria-label", "delivery mode: " + m + " — click to choose queue or steer");
  b.title = steer
    ? "delivery mode: STEER — a message typed while a turn runs is injected at the next step (the running step is never interrupted)"
    : "delivery mode: QUEUE — a message typed while a turn runs waits and becomes the next turn";
  const q = $("qmodeIcoQueue"), s = $("qmodeIcoSteer");
  if (q) q.hidden = steer;
  if (s) s.hidden = !steer;
  const menu = $("qmodeMenu");
  if (menu) menu.querySelectorAll("[data-qmode]").forEach(el =>
    el.setAttribute("aria-checked", String(el.dataset.qmode === m)));
}
function _qmodeToggle(open) {
  const m = $("qmodeMenu"), b = $("qmodeBtn"); if (!m || !b) return;
  const show = (open === undefined) ? m.hidden : !!open;
  m.hidden = !show;
  b.setAttribute("aria-expanded", String(show));
  if (show) { const on = m.querySelector('[aria-checked="true"]'); if (on) on.focus(); }
}
{ const _b = $("qmodeBtn"), _m = $("qmodeMenu");
  if (_b && _m) {
    _b.onclick = (e) => { e.stopPropagation(); _qmodeToggle(); };
    _m.addEventListener("click", (e) => {
      const it = e.target.closest && e.target.closest("[data-qmode]");
      if (!it) return;
      localStorage.setItem("sf_qmode", it.dataset.qmode);
      _qmodePaint(); _qmodeToggle(false); _b.focus();
    });
    _m.onkeydown = (e) => { if (e.key === "Escape") { e.stopPropagation(); _qmodeToggle(false); _b.focus(); } };
    document.addEventListener("click", (e) => {
      if (_m.hidden || !e.target.closest) return;
      if (e.target.closest("#qmodeMenu") || e.target.closest("#qmodeBtn")) return;
      _qmodeToggle(false);
    });
    _qmodePaint();
  } }
/* JAG-283: gradual app zoom. The browser's native Ctrl+± steps are coarse
   (100 → 110 → 125 …), so Ctrl+± / Ctrl+0 and Ctrl+wheel are intercepted and the
   page is scaled in 5% steps instead, and the level is remembered. */
let _zoom = parseFloat(localStorage.getItem("sf_zoom") || "1");
if (!isFinite(_zoom) || _zoom <= 0) _zoom = 1;
function applyZoom() {
  document.documentElement.style.zoom = (_zoom === 1) ? "" : String(_zoom);
  // JAG-359: expose the zoom so the shell can divide its 100dvh height by it and
  // keep filling the real viewport (see the body height rule).
  document.documentElement.style.setProperty("--zoom", String(_zoom));
  try { localStorage.setItem("sf_zoom", String(_zoom)); } catch (e) {}
  _settleHandles();    // JAG-358: a zoom change rescales the page — re-glue the handles
  // JAG-424: the Control view is offset by the topbar height in CSS px — recompute it
  // whenever the zoom changes while the deck is open, or the anchor drifts.
  const cv = document.getElementById("controlView");
  if (cv && cv.classList.contains("on")) cv.style.top = _tabTop() + "px";
}
window.addEventListener("resize", () => {
  const cv = document.getElementById("controlView");
  if (cv && cv.classList.contains("on")) cv.style.top = _tabTop() + "px";
});
function zoomBy(d) {
  // 2026-12-07 (operator: "zoom cannot go further than 160% in longrun webpage why?
  // increase it"): the cap was 160%. On a 4K/ultrawide, or when reading a dense graph,
  // 160% is not enough, so the range is now 50%–300% in the same 5% steps; 100% is
  // still the reset (Ctrl+0).
  _zoom = Math.min(3, Math.max(0.5, Math.round((_zoom + d) * 100) / 100));
  applyZoom();
  toast("zoom " + Math.round(_zoom * 100) + "%");
}
applyZoom();
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  if (e.key === "=" || e.key === "+") { e.preventDefault(); zoomBy(0.05); }
  else if (e.key === "-" || e.key === "_") { e.preventDefault(); zoomBy(-0.05); }
  else if (e.key === "0") { e.preventDefault(); _zoom = 1; applyZoom(); toast("zoom 100%"); }
}, { passive: false });
document.addEventListener("wheel", (e) => {
  if (!(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  zoomBy(e.deltaY < 0 ? 0.05 : -0.05);
}, { passive: false });
$("hide-empty").addEventListener("change", loadSessions);
addEventListener("keydown", e => {
  if (e.key === "Escape" && !$("mcpJsonWin").hidden) { closeMcpJson(); return; }
  if (e.key === "Escape" && settingsWin() && !settingsWin().hidden) { closeSettings(); return; }
  // 2026-11-28: Esc collapses the expanded Source Control panel to the inspector.
  if (e.key === "Escape" && $("gitView") && !$("gitView").hidden) { gitExpand(); return; }
  if ((e.metaKey || e.ctrlKey) && e.key === "k") { e.preventDefault(); openPalette(); }
  // 5b08529d917d: Ctrl/⌘+, opens Settings — the shortcut every IDE uses for it.
  if ((e.metaKey || e.ctrlKey) && e.key === ",") { e.preventDefault(); toggleSettings(); }
  // JAG-416: Alt+X toggles voice input (start / stop).
  if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "x" || e.key === "X")) { e.preventDefault(); micToggle(); }
  if (e.key === "Escape") { closePalette(); closeNewSess(); closeDirPicker(); closeImage(); }
});
/* Operator, 2026-10-26: ENTER sends the message (it used to insert a newline and
   demand Ctrl+Enter). Three cases must NOT send:
     - an IME composition in progress (a CJK/emoji candidate list owns the key),
     - the slash menu open (Enter picks the highlighted command),
     - Shift held (Shift+Enter = newline); Ctrl/Cmd+Enter still sends too. */
$("inp").addEventListener("keydown", e => {
  // EV-42: with a draft typed the composer button sends, so Esc is the stop —
  // scoped to the composer so it can never fight a dialog/palette Escape.
  if (e.key === "Escape" && composerBusy() && !e.isComposing) {
    e.preventDefault(); stopRun(); return;
  }
  if (e.key !== "Enter" || e.isComposing || e.keyCode === 229) return;
  const menu = $("slashMenu");
  if (menu && !menu.hidden && _slashItems.length) return;
  if (e.shiftKey) return;
  e.preventDefault(); send();
});
/* Composer command chips: /tokens render as pills BEFORE send (raw text stays
   untouched — send() parses it exactly as before). Leading /goal = run mode,
   /<skill> = skill reference, anything else unknown. Display-only. */
function _renderCmdChips() {
  const box = $("cmdChips"), inp = $("inp");
  if (!box || !inp) return;
  const v = inp.value || "";
  const names = {};
  try { (_skillsCache || []).forEach(s => { if (s && s.name) names[String(s.name).toLowerCase()] = s.name; }); } catch (e) {}
  const seen = {}, chips = [];
  /* 1b0d30ec3a09: a REAL skill is a button (it opens the skill in the editor); a UI
     command / unknown token stays a plain pill — it has no file to show. */
  /* chip-skill-ui: the pill's SHAPE is CSS now (`.cmdchip` plus a kind modifier in
     app.css, next to the composer rules) — the markup carries only the class, so one
     hover/focus rule covers every kind and the geometry cannot drift from a string.
     The ICON is per token and computed from the NAME, so the same token always paints
     the same glyph (see `skillGlyph` in 01-core.js, next to `uiIcon`). */
  const push = (icon, label, tip, kind, skill) => {
    const tag = skill ? 'button' : 'span';
    chips.push('<' + tag + (skill
        ? ' type="button" data-skill="' + esc(label) + '" aria-label="'
          + esc('open the ' + label + ' skill in the editor') + '"'
        : '')
      + ' class="cmdchip is-' + kind + '" title="' + esc(tip) + '">'
      + '<span class="cmdchip-ico" aria-hidden="true">' + iconHTML(icon) + '</span>'
      + '<b class="cmdchip-lbl">' + esc(label) + '</b></' + tag + '>');
  };
  let m;
  const _goalCmd = SLASH_BY_ID.goal;
  const leadGoal = /^\s*\/goal\b/i.test(v);
  // `kind` selects the CSS modifier (`.is-goal` / `.is-skill` / `.is-plugin` /
  // `.is-cmd` / `.is-unknown`) so a pill's weight matches what it IS: a run mode,
  // a skill reference, a bundle, a harness command, or plain text.
  if (leadGoal) push(_goalCmd.icon, _goalCmd.id, _goalCmd.hint, "goal");
  const re = /(^|\s)\/([A-Za-z0-9_.\-:]+)/g;
  while ((m = re.exec(v))) {
    const t = m[2].toLowerCase();
    if (t === "goal" || seen[t]) continue;
    seen[t] = 1;
    // SL-3: the chip and the menu read ONE table, so the tooltip can no longer claim
    // something the command does not do. A REAL skill still wins over a UI command
    // for the same token — exactly what the server does (`_apply_skill_slash`
    // resolves `/<name>` for every token but `goal`), so the chip cannot lie.
    const _cmd = _slashEntry(t);
    /* chip-skill-ui: a skill pill used to paint the book COLOUR emoji (U+1F4D6) — the
       exact thing `craft-floor` bans in chrome, and the thing the `/` menu already
       replaced with `uiIcon("puzzle")` (16-tools-panels.js, the skills rows). One
       vocabulary for one concept: the chip and the menu now show the SAME drawn glyph.
       Spelled out instead of pasted so the repo's emoji inventory does not count a
       comment as chrome. */
    if (names[t]) push(skillGlyph(names[t]), names[t], "open the skill in the editor — /" + t
                            + " rides along with the message", "skill", true);
    else if (t.indexOf("plugin:") === 0) push(uiIcon("box"), "/" + t,
      "whole plugin — the model receives its member manifest", "plugin");
    else if (_cmd) push(_cmd.icon, _cmd.id, _cmd.hint, "cmd");
    else push("/", m[2], "unknown command — sent as plain text", "unknown");
  }
  box.innerHTML = chips.join("");
   box.style.display = chips.length ? "flex" : "none";
   box.hidden = !chips.length;
   // 1b0d30ec3a09: one delegated door — the pills are rebuilt on every keystroke.
   if (!box._skillDoor) {
     box._skillDoor = true;
     box.addEventListener("click", e => {
       const b = e.target.closest && e.target.closest("[data-skill]");
       if (!b) return;
       e.preventDefault();
       openSkillInEditor(b.getAttribute("data-skill"));
     });
   }
 }
$("inp").addEventListener("input", () => { skillsAutocomplete(); _renderCmdChips(); refreshSendBtn(); _draftSaveSoon(sessionId); });
/* Leaving the box (a click on another session in the rail, the palette, the
   new-chat dialog) flushes the last keystrokes BEFORE that handler runs, so a
   switch can never lose the word typed in the 250 ms window. */
$("inp").addEventListener("blur", () => { _draftSaveSoon(sessionId); _draftFlush(); });
/* JAG-116/JAG-458: track the bottom pin and save each session's reading position. */
// 2026-12-17 (operator: "i click on it and collapse and then open again and try to scroll
// the thread it does not work"): a scroll event is NOT always a reader gesture. Folding a
// group SHRINKS #log, the browser clamps scrollTop to the new maximum and fires `scroll`;
// judging `_nearBottom()` on that clamp answered "the reader is at the bottom" while they
// were mid-transcript, so the next expand pinned them away from where they were (measured
// in Chrome: reader at 1200 of 2730, collapse -> scrollHeight == clientHeight -> stick
// flipped true -> the re-open jumped the reader to 1481). Only a scroll whose HEIGHT did
// not shrink speaks for the reader.
let _logSh = 0;
$("log").addEventListener("scroll", () => {
  const log = $("log");
  // 2026-12-08: the stick + reading-position save need the CURRENT scrollTop (sync, cheap),
  // but updateJump() reads geometry (rects + scrollHeight) — coalesce that to ONE measure
  // per frame via _scheduleJump instead of running it on every scroll event.
  if (log.scrollHeight >= _logSh) _setStick(_nearBottom());
  _logSh = log.scrollHeight;
  _scheduleJump();
  if (_historyReplaySession !== sessionId) _saveChatScrollState(sessionId, log.scrollTop);
}, { passive: true });
/* 1b0d30ec3a09 (operator): "the arrow does not appear always, only if moving the wheel".
   Its visibility IS a state — "this chat is not at the bottom" — so it is
   recomputed on a resize and on any change of the log's box, not only when a
   scroll event happens to fire. */
// 2026-12-08: a resize can fire several times per frame (a drag of the window edge),
// and updateJump reads rects + scrollHeight (a forced layout). Same one-measure-per-frame
// rule as the scroll handlers: schedule, do not measure on the event.
window.addEventListener("resize", () => _scheduleJump());
/* v882: and on ANY scroll anywhere (capture) — the transcript is not always the
   element that scrolls (a nested pane can own the gesture). 2026-12-08: coalesce to
   one measurement per frame (updateJump reads geometry) and make it passive, so a
   scroll gesture no longer forces a layout on every event. */
document.addEventListener("scroll", () => _scheduleJump(), { capture: true, passive: true });
/* v883 (operator: "the arrow is not there when the scrollbar is not at the bottom").
   An IntersectionObserver only fires when the observed node's intersection CHANGES, so
   a state that was already stale when it was armed (a restored reading position, a
   transcript re-rendered under the same last node) stayed stale. The log's own DOM is
   the one signal every path goes through — render, stream, restore, image load — so it
   re-measures once per frame (coalesced, not once per token). */
let _jumpRaf = 0;
function _scheduleJump() {
  if (_jumpRaf) return;
  _jumpRaf = requestAnimationFrame(() => { _jumpRaf = 0; updateJump(); });
}
if (window.MutationObserver) {
  try {
    new MutationObserver(_scheduleJump).observe($("log"),
      { childList: true, subtree: true, characterData: true });
  } catch (e) {}
}
if (window.ResizeObserver) {
  try {
    const _jro = new ResizeObserver(() => updateJump());
    _jro.observe($("log"));
    const _chatBox = $("chat"); if (_chatBox) _jro.observe(_chatBox);
    // 2026-12-03: the `/` menu is pinned to the input — follow the composer as it
    // grows (attachments, queue, chips) and the window as it resizes.
    const _sro = new ResizeObserver(() => _placeSlashMenu());
    const _compBox = $("composer"); if (_compBox) _sro.observe(_compBox);
  } catch (e) {}
}
window.addEventListener("resize", () => _placeSlashMenu());
$("jumpBtn").onclick = () => { _setStick(true); const l = $("log"); l.scrollTop = l.scrollHeight; updateJump(); };
["nsTitle", "nsWs"].forEach(id => { const el = $(id); if (el) el.addEventListener("keydown", e => { if (e.key === "Enter") createNewSession(); }); });
$("inp").addEventListener("keydown", e => {
  const menu = $("slashMenu");
  if (menu && !menu.hidden && _slashItems.length) {
    if (e.key === "ArrowDown") { e.preventDefault(); _setSlashHi(Math.min(_slashHi + 1, _slashItems.length - 1)); _paintSlashHi(); return; }
    if (e.key === "ArrowUp") { e.preventDefault(); _setSlashHi(Math.max(_slashHi - 1, 0)); _paintSlashHi(); return; }
    // SL-4: Tab COMPLETES the highlighted row into the composer without running it
    // (the shell convention; Claude Code expands its candidate list on Tab) — Enter
    // is still the one that runs/picks.
    if (e.key === "Tab") { e.preventDefault(); const it = _slashItems[_slashHi]; if (it && it.complete) it.complete(); return; }
    // While the menu is open it OWNS Enter (with or without Ctrl/Cmd): it picks the
    // highlighted command. The send listener returns early in exactly this state, so
    // the keystroke can never both pick and send. Shift+Enter still inserts a newline.
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); const it = _slashItems[_slashHi]; if (it && it.pick) it.pick(); return; }
  }
  if (e.key === "Escape" && menu) {
    menu.hidden = true;
    _setSlashSkillsOnly(false); _setSlashPluginsOnly(false); _setSlashPluginOnly(null);
  }
});
/* JAG-415: the composer textarea auto-grows with its content up to 160px, then
   scrolls. Reset to auto first so it can also SHRINK when text is deleted.
   2026-11-07: ONE grower for every auto-growing field (composer, Plan step, goal
   objective) — a second copy is how they drift apart. */
function _growField(el, max) {
  if (!el) return;
  el.style.height = "auto";
  el.style.height = Math.min(el.scrollHeight, max) + "px";
  el.style.overflowY = el.scrollHeight > max ? "auto" : "hidden";
}
function _growInp() { _growField($("inp"), 160); }
$("inp").addEventListener("input", _growInp);
/* the Plan field and the goal objective editor grow the same way (the Plan box used
   to be a one-line <input>, so a long step was invisible past the first words). */
function _growPlan() { _growField($("planInp"), 132); }
function _growGoalEdit() { _growField($("goalEditBox"), Math.round(window.innerHeight * 0.42)); }
/* the blackboard note: full-width textarea that wraps and grows to 120px, then scrolls */
if ($("bbContent")) $("bbContent").addEventListener("input", () => _growField($("bbContent"), 120));
["planInp", "goalEditBox"].forEach(id => {
  const el = $(id);
  if (el) el.addEventListener("input", id === "planInp" ? _growPlan : _growGoalEdit);
});
/* JAG-431r8: paste an image (or any file) from the clipboard straight into the
   composer as an attachment — a copied screenshot now "just works" via Ctrl/Cmd+V
   exactly like the file picker (JAG-279). Plain-text paste is left to the browser:
   we only intervene when the clipboard carries actual FILE items. */
$("inp").addEventListener("paste", e => {
  const cd = e.clipboardData; if (!cd) return;
  const files = Array.from(cd.items || [])
    .filter(it => it.kind === "file")
    .map(it => it.getAsFile())
    .filter(Boolean);
  if (!files.length) return;   // text paste -> let the browser handle it
  e.preventDefault();
  // A clipboard screenshot arrives as an unnamed blob; give it a name+extension so
  // the upload and the server-side extension sniffing work.
  const named = files.map((f, i) => {
    if (f.name) return f;
    const ext = (f.type && f.type.split("/")[1]) || "png";
    return new File([f], "pasted-" + Date.now() + "-" + i + "." + ext,
                    { type: f.type || "image/png" });
  });
  attachFiles(named);
});
/* 296680ba48ca: the rail toolbar — the magnifier opens the search row ON DEMAND (Esc
   closes it and clears the filter), and the session name is asked in the
   new-session DIALOG (＋ → newSession), so no permanent input row sits in the
   rail. Both controls keep their old ids and behaviour. */
(function bindRailTools() {
  const btn = $("railSearch"), row = $("railSearchRow"), inp = $("session-search");
  if (!btn || !row || !inp) return;
  const setOpen = (open) => {
    row.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) inp.focus();
  };
  btn.addEventListener("click", () => setOpen(row.hidden));
  inp.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (inp.value) { inp.value = ""; loadSessions(); }
    setOpen(false);
  });
})();
/* f853eef9ef04: the rail's funnel is the ONE filter+sort control — the same shared panel
   the Control AGENTS table mounts (webui/assets/filtersort.js): team scope, sort
   key + direction, hide-empty, running-only. `#hide-empty` stays the effective
   value of its filter, mirrored from the panel state, so every existing filter
   path keeps working unchanged. */
let _sessFs = null;
function _sessTeamOptions() {
  // 2026-11-22: the option SPEC is the shared module's (`FilterSort.teamOptions`), the
  // same one the deck's AGENTS table renders — the rail supplies its own team list only.
  // sessions-project-view: in PROJECT view the SAME dropdown scopes projects
  // (folder titles + counts), because the render reads the same `team` slot.
  try {
    if (typeof _sessGroupBy === "function" && _sessGroupBy() === "projects") {
      const seen = new Map();
      let nScratch = 0;
      (_sessList || []).forEach(s => {
        // 2026-12-10: scratch workspaces are ONE funnel row, never per-path rows.
        if (_isScratchWs(s.workspace)) { nScratch++; return; }
        const k = _projKeyOf(s);
        seen.set(k, (seen.get(k) || 0) + 1);
      });
      const rows = [{ id: "ALL", label: "ALL projects" },
        { id: "__noproj__", label: "No project" + (seen.has("__noproj__") ? " (" + seen.get("__noproj__") + ")" : "") },
        ...(nScratch ? [{ id: "__scratch__", label: "◧ Agent scratch (" + nScratch + ")" }] : [])];
      const _pkl = [...seen.keys()].filter(k => k !== "__noproj__");
      const _pdn = k => _projDisplay(k, _pkl);
      _pkl.sort((a, b) => String(_pdn(a)).localeCompare(String(_pdn(b))))
        .forEach(k => rows.push({ id: k, label: "📁 " + _pdn(k) + " (" + seen.get(k) + ")" }));
      return rows;
    }
  } catch (e) {}
  return window.FilterSort
    ? FilterSort.teamOptions(Object.values(_teamsById))
    : [{ id: "ALL", label: "ALL teams" }, { id: "__none__", label: "No team" }];
}
/* sessions-project-view: the teams/projects switch — one persisted choice, the
   funnel re-reads its options for the new view, the rail re-renders. */
function bindSessView() {
  const t = $("railViewTeams"), p = $("railViewProjects");
  if (!t || !p) return;
  const pick = v => {
    _setSessGroupBy(v);
    try { _paintSessView(); } catch (e) {}
    if (_sessFs) _sessFs.refreshTeams();
    loadSessions();
  };
  t.addEventListener("click", () => pick("teams"));
  p.addEventListener("click", () => pick("projects"));
  try { _paintSessView(); } catch (e) {}
}
function bindSessionFilter() {
  const btn = $("hideEmptyBtn"), cb = $("hide-empty");
  if (!btn || !cb || !window.FilterSort) return;
  _sessFs = FilterSort.mount({
    key: "sessions", button: btn, host: document.body, panelId: "fsPanelSessions",
    // projmenu-groupsort: the group-sort button opens the SAME panel — the
    // shared groups row inside it is the upper-level filter.
    button2: $("railGroupBtn"),
    ids: { team: "sessTeam", sort: "sessSort", dir: "sessDir",
           hideEmpty: "sessHideEmpty", running: "sessRunning",
           gsort: "sessGsort", gsdir: "sessGsdir" },
    teams: _sessTeamOptions,
    onChange: (st) => { cb.checked = !!st.hideEmpty; loadSessions(); _dpPushFilter(); }
  });
  cb.checked = !!FilterSort.get("sessions").hideEmpty;
}
// M3: deferred (was an IIFE) — reads 09-sessions lets (_teamsById…) still in TDZ while this module evaluates.
document.addEventListener("DOMContentLoaded", bindSessionFilter);
// sessions-project-view: the teams/projects switch wires on boot, same gate.
document.addEventListener("DOMContentLoaded", bindSessView);

function _refreshPageData({ history = true, draft = false } = {}) {
  // Chat-critical first: the rail, transcript, meter, live feed and the composer's slash
  // cache load before the side panels — the boot fan-out used to race the first paint the
  // same way a session switch did (measured 2026-12-08). Every loader below still runs, one
  // idle tick later, so nothing is dropped; only the order changes.
  loadSessions(); loadCtx(); loadSkills();
  if (history) loadHistory();
  connectFeed();
  _syncAttachmentBusyUI(); refreshSendBtn();
  if (draft) _draftRestore(sessionId);
  const _panels = () => {
    loadPlan(); loadGraph(); loadStatus(); loadModels(); loadApprovals();
    loadImprovement(); loadRole(); loadCompactionRef(); loadCosts();
    loadRules(); cbStatus(); loadIndexCfg(); loadDiagnostics(); loadSlashCatalog(); loadDocBar();
  };
  if (window.requestIdleCallback) requestIdleCallback(_panels, { timeout: 300 });
  else setTimeout(_panels, 0);
}

document.addEventListener("DOMContentLoaded", () => { ensureToken().then(() => {
  setupPWA();   // JAG-390: inject the manifest (with the token) + register the SW
  // G-1: the initializers run as INDEPENDENT steps. This used to be one long
  // statement, so a single throw (seen intermittently on the DGX, ~1 run in 4)
  // silently dropped every later initializer — including the Active-goal bar,
  // which then looked like "the feature does not exist".
  const _boot = [
    loadGoal,   // G-1: also works on a deep-linked session (?session=)
    voiceUpgrade,   // JAG-417: proven-TLS origins upgrade to https on their own
    () => {         // ...and `?voice=1` (set by that upgrade) starts the mic here
      let want = null;
      try { want = new URL(location.href).searchParams.get("voice"); } catch (e) {}
      if (!want) return;
      try {
        const u = new URL(location.href);
        u.searchParams.delete("voice");
        history.replaceState(null, "", u.pathname + (u.search || "") + u.hash);
      } catch (e) {}
      setTimeout(() => { try { micToggle(); } catch (e) {} }, 350);
    },
    () => _refreshPageData({ history: true, draft: true }),
    // 2026-12-05: the "running" marker must not depend on ONE broadcast — a missed
    // `chat.run`/`chat.done` (feed gap, backgrounded tab, PWA resume, restart) left a
    // foreign turn (telegram, a job, a teammate) looking idle for its whole duration.
    // Reconcile against the server's own registry while the tab is visible.
    () => {
      reconcileRunning();
      setInterval(reconcileRunning, 4000);
      document.addEventListener("visibilitychange", () => { if (!document.hidden) reconcileRunning(); });
    },
  ];
  for (const step of _boot) {
    try { step(); } catch (e) { console.error("boot step failed:", e); }
  }
  // auto-open the pending changes of a restored-open Files panel (no manual ↻)
  { const _fs = document.querySelector('#inspector section[data-insp="files"]');
    if (_fs && _fs.classList.contains("insp-open")) loadEdits(); }

/* JAG-362: a long-lived tab must notice that the app on disk was updated. The
   server serves the SPA with no-store, but an OPEN tab never re-fetches
   index.html — which is why a freshly-fixed UI could keep looking stale. Compare
   the /api/build fingerprint on load, on focus and every 60s.
   JAG-500: it used to `location.reload()` on a change — a full page restart that
   blanked an open chat mid-reply (the agent, or another agent, rewrites
   index.html while the user reads). It never reloads now: the tab stays intact
   and a click-to-reload chip appears instead. */
let _build0 = null, _buildOffered = null;
/* 2026-11-25 (operator: *"neanche un messaggio in webui che accerti che il restart
   command e stato effettivamente mandato e recepito nella chat"*): keep the durable
   restart confirmation in this live page; do not navigate away and erase the transcript. */
function _restartArrival() {
  let at = 0;
  try { at = Number(localStorage.getItem("lr_restart_at") || 0); } catch (_) { return; }
  if (!at) return;
  try { localStorage.removeItem("lr_restart_at"); } catch (_) {}
  if (!(Date.now() - at >= 0 && Date.now() - at < 10 * 60 * 1000)) return;  // stale: not this restart
  let box = $("sfToast");
  if (!box) { box = document.createElement("div"); box.id = "sfToast"; document.body.appendChild(box); }
  if (box.querySelector(".sf-toast.action")) return;
  const t = document.createElement("div");
  t.className = "sf-toast action show";
  t.setAttribute("role", "status");
  t.textContent = "↻ harness restarted at " + new Date(at).toLocaleTimeString() + " — the service is back";
  t.title = "You ran /restart: this page saw a new service answer and refreshed its live data. Click to dismiss.";
  t.onclick = () => t.remove();
  box.appendChild(t);
}
document.addEventListener("longrun:service-restarted", () => {
  _restartArrival();
  _refreshPageData({ history: false });
  reconcileRunning();
  attachIfRunning(sessionId);
  if (_gitOpen()) loadGit();
});
function _offerReload() {
  let box = $("sfToast");
  if (!box) { box = document.createElement("div"); box.id = "sfToast"; document.body.appendChild(box); }
  if (box.querySelector(".sf-toast.action")) return;
  const t = document.createElement("div");
  t.className = "sf-toast action show";
  t.setAttribute("role", "status");
  t.textContent = "UI updated on the server — click to reload";
  t.title = "A newer WebUI build is on disk. This tab keeps working; click to load the new build.";
  t.onclick = () => location.reload();
  box.appendChild(t);
}
async function _checkBuild() {
  try {
    const d = await api("GET", "/api/build");
    const b = d && d.build;
    if (!b) return;
    if (_build0 === null) { _build0 = b; return; }
    if (b !== _build0) { _build0 = b; if (_buildOffered !== b) { _buildOffered = b; _offerReload(); } }
  } catch (e) { /* offline is fine — never break the app for a build check */ }
}
_checkBuild();
_restartArrival();   // 2026-11-25: the durable "/restart did happen" chip (one-shot marker)
setInterval(_checkBuild, 60000);
addEventListener("focus", _checkBuild);

/* 2026-12-05 (operator): the context rings are fed by TWO paths — the SSE
   `context.built` event (fires at the start of a turn and again when the real usage
   comes back) and this poll. The event is the fast path; the poll is the SAFETY NET
   for what the feed cannot deliver: a suspended tab receives no events at all until
   it is visible again, and a torn connection can drop a frame. 15 s is cheap
   (`/api/context` is a read over in-memory state) and the whole loop is skipped while
   the tab is hidden, so a background tab costs nothing. `loadCtx` short-circuits
   through `_repaintCtx`, so an unchanged number does not touch the DOM. */
let _ctxPoll = null;
function _ctxPollTick() {
  if (document.hidden) return;          // a hidden tab does not need to paint
  if (!sessionId) return;
  loadCtx();
}
if (!_ctxPoll) _ctxPoll = setInterval(_ctxPollTick, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) _ctxPollTick(); });
document.addEventListener("visibilitychange", function () {
  if (!document.hidden) _checkBuild();
});

  attachIfRunning(sessionId);   // JAG-181: a refresh must not lose a running turn
}); });   // M3: deferred (was a top-level call)
// A hidden tab paints nothing: skip these polls while it is hidden and refresh once
// when it becomes visible again (the SSE feed stays the fast path).
// 2026-12-12 (operator: "WebUI very sluggish"): a poll whose request is STILL on the
// wire must not start another. /api/status measured 4.1 s cold (it built the whole
// tool catalogue), /api/approvals 0.7 s; on a 5 s interval the browser was allowed to
// queue a NEW GET on the same single-GIL server while the old one ran, and the
// network log showed ~1000 pending requests — user clicks then queued behind them.
// One in-flight guard per poll keeps the queue at one request each.
const _pollOnly = (fn) => {
  let busy = false;
  return async () => {
    if (document.hidden || busy) return;
    busy = true;
    try { await fn(); } finally { busy = false; }
  };
};
const _pollStatus = _pollOnly(loadStatus);
const _pollApprovals = _pollOnly(loadApprovals);
const _pollRunning = _pollOnly(loadRunning);
setInterval(_pollStatus, 5000);
setInterval(_pollApprovals, 4000);
setInterval(_pollRunning, 5000);   // JAG-536: the live running list, while it is visible
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { _pollStatus(); _pollApprovals(); _pollRunning(); }
});
/* JAG-425 (#6): ONE delegated dispatcher drives every control converted out of an
   inline handler (static markup now carries data-call / data-change / data-key-fn).
   The target name is resolved on the global object and MUST be a function — no eval,
   and a mis-typed name simply does nothing instead of throwing. */
function _bindInlineActions() {
  const invoke = (name, el, args) => {
    const fn = window[name];
    if (typeof fn === "function") fn.apply(el, args || []);
  };
  const closest = (t, sel) => (t && t.closest) ? t.closest(sel) : null;
  document.addEventListener("click", e => {
    const el = closest(e.target, "[data-call]");
    if (!el || el.disabled) return;
    e.preventDefault();
    let a = []; try { a = JSON.parse(el.dataset.args || "[]"); } catch (_) {}
    invoke(el.dataset.call, el, a);
  });
  // JAG-431d: per-todo rewind button inside a chat todo group (<summary>). Swallow the
  // click so it does NOT also toggle the <details>.
  document.addEventListener("click", e => {
    const b = closest(e.target, ".tc-rw");
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    if (b.dataset.rw) rewindToTodo(b.dataset.rw);
  });
  document.addEventListener("change", e => {
    const el = closest(e.target, "[data-change]");
    if (!el || el.disabled) return;
    const a = el.dataset.argNode ? [el[el.dataset.argNode]] : [];
    invoke(el.dataset.change, el, a);
  });
  document.addEventListener("keydown", e => {
    const el = closest(e.target, "[data-key-fn]");
    if (!el || !e.key) return;
    if (e.key.toLowerCase() !== (el.dataset.key || "enter").toLowerCase()) return;
    // 2026-11-07: in a MULTI-LINE field (the Plan step is a textarea now) Shift+Enter
    // is a line break, not the action — the same rule the composer has.
    if (el.tagName === "TEXTAREA" && e.shiftKey) return;
    e.preventDefault();
    invoke(el.dataset.keyFn, el, []);
  });
}
_bindInlineActions();
document.addEventListener("DOMContentLoaded", _restoreProviderDraft);   // M3: deferred (was a top-level call)
_bindSessBadgeReveal();   // JAG-428: clicking the collapsed-panel session badge reveals it

// M3: module exports
export { _closeSessionsChrome, loadPaletteDynamic, renderPalette, paintPalHi, paletteKey, openPalette, closePalette, revealToken, copyToken, saveToken, _tabTop, TAB_IDS, _setTabs, _dockControlSettle, _ctlShellUrl, _ctlShellSeen, _ctlShellWatch, _DP_PANELS, _DP, _deckPanelUrl, _dpZoom, _dpGeoGet, _dpGeoSave, _dpAnchor, _dpRailState, _dpPaint, _dpScopeLabel, _dpTaskNode, _dpPostReady, _dpFilterState, _dpPushFilter, _dpSend, _dpPostTeam, _dpPostAgent, _dpPostAgentsAction, _openDeckPanel, _ensureDeckPanel, _closeDeckPanel, showControl, showArtifacts, showMarket, openMarketKind, showSessions, goControlDetached, goControl, goSession, goArtifacts, goMarket, CHAT_MIN_W, _panelRoom, _dockRoomW, _toolsRoomW, _dockMaxW, _fitPanels, _isDrawer, _drawerVar, positionDrawerResizers, bindResizer, _vw, _overlayLeft, _overlayRight, _toggleMobileDrawer, _persistPanes, _restorePanes, toggleLeftPanel, toggleRightPanel, _panelShown, _activeTitle, updateSessBadge, renderChatHead, _copySessionName, _copySessionPath, revealActiveSession, _centerActiveRow, _bindSessBadgeReveal, _pageScale, _paintPaneState, _settleHandles, _railGroupsOpen, _paintRailToggle, _anyInspOpen, _paintInspToggle, _qmode, _qmodePaint, _qmodeToggle, _zoom, applyZoom, zoomBy, _renderCmdChips, _jumpRaf, _scheduleJump, _growField, _growInp, _growPlan, _growGoalEdit, _sessFs, _sessTeamOptions, _bindInlineActions, _setActiveTitle};

// M3: globals for inline handlers / classic assets
window._pageScale = _pageScale;
window._settleHandles = _settleHandles;
window._vw = _vw;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setActiveTitle(v) { _activeTitle = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { _dockControlSettle, _dockMaxW, copyToken, openMarketKind, revealActiveSession, revealToken, saveToken, showArtifacts, showControl, showMarket, showSessions });
