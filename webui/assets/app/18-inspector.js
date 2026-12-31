/* a7231e0c1e17 (operator: "add the icons to open and center all the RH panel menus"). The
   Inspector is a long, user-ordered list; these are its jumps. Order and presence come
   from the DOM (`#inspector section[data-insp]`), never from a second list; the open
   section is painted from the real `.insp-open` class, so the rail cannot lie. */

// M3: cross-module imports
import { $, sessionId } from './01-core.js';
import { _railOpenInsp, toggleGroups } from './02-chat-todos.js';
import { scroll } from './03-pwa.js';
import { _q, flushQueue, renderQueue } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api, send } from './08-slash-send.js';
import { _isum, loadCosts, loadCtx, loadRulesPanel } from './11-context-costs.js';
import { goalEditCancel, goalMenuClose, goalRec, goalVisible, graph, listRunId, loadGraph, loadPlan, renderGoal, renderTaskList } from './13-plan-goal.js';
import { loadApprovals } from './14-models-approvals.js';
import { loadRunning, setRunning, turnSSE } from './15-feed.js';
import { confirmDelete, loadRules } from './16-tools-panels.js';
import { _fmtSize, esc, loadIndexCfg } from './19-knowledge-docs.js';
import { _attr, _short, loadEdits, loadGit } from './20-git.js';
import { openInEditor } from './21-diff-markdown.js';
import { termSelect, termTabs } from './22-terminal-memory.js';
import { _paintInspToggle, _toggleMobileDrawer, _vw } from './23-layout-boot.js';

const INSP_JUMP_SKIP = ["approvals", "files"];   // already own a badged object button
/* 64dc10710223: the runtime panels are a group of their own, not Inspector sections of the
   session (operator: "feed and terminal shall not be put there, they shall be put in
   other sidebar groups separated"). */
const INSP_JUMP_RUNTIME = ["terminal", "feed"];
const INSP_JUMP_ICONS = {
  cost: '<circle cx="12" cy="12" r="8.6"/><path d="M12 7.2v9.6"/><path d="M14.7 9.8h-3.3a1.8 1.8 0 0 0 0 3.6h1.2a1.8 1.8 0 0 1 0 3.6H9.3"/>',
  context: '<path d="M3.5 20h17"/><path d="M7 20v-6M12 20V7.5M17 20v-9.5"/>',
  plan: '<path d="M10 6h10M10 12h10M10 18h10"/><path d="m3.6 6 1.3 1.3L7.4 4.7"/><path d="m3.6 12 1.3 1.3 2.5-2.6"/><path d="m3.6 18 1.3 1.3 2.5-2.6"/>',
  rules: '<path d="M6 3.5h9l4 4V20a.5.5 0 0 1-.5.5h-12A.5.5 0 0 1 6 20Z"/><path d="M15 3.5V8h4.5"/><path d="M9 12h6M9 15.5h6"/>',
  codebase: '<path d="m8.5 8-4.5 4 4.5 4"/><path d="m15.5 8 4.5 4-4.5 4"/>',
  git: '<circle cx="6.5" cy="6" r="2.2"/><circle cx="6.5" cy="18" r="2.2"/><circle cx="17.5" cy="9" r="2.2"/><path d="M6.5 8.2v7.6M8.7 6h6.6a2.2 2.2 0 0 1 2.2 2.2v.6"/>',
  terminal: '<rect x="3.2" y="4.5" width="17.6" height="15" rx="2.2"/><path d="m7 9.6 2.5 2.4L7 14.4"/><path d="M12.6 15h4"/>',
  feed: '<circle cx="12" cy="12" r="2"/><path d="M8.7 8.7a4.7 4.7 0 0 0 0 6.6M15.3 15.3a4.7 4.7 0 0 0 0-6.6M5.7 5.7a9 9 0 0 0 0 12.6M18.3 18.3a9 9 0 0 0 0-12.6"/>',
  trace: '<path d="M3 12h4l2.5-6 4 12L16 12h5"/>'
};
function _inspSecOf(key) {
  return document.querySelector('#inspector section[data-insp="' + key + '"]');
}
/* The header's own first text node IS the section's name ("Approvals", "Workspace"…) —
   read it instead of copying the labels into a second table. */
function _inspLabel(sec) {
  const hd = sec.querySelector(".insp-hd");
  const first = hd && hd.firstChild;
  const t = (first && first.nodeType === 3) ? first.textContent : (hd ? hd.textContent : "");
  return String(t || "").replace(/\s+/g, " ").trim() || sec.dataset.insp;
}
function _inspJumpBoxes() {
  // The chat group hosts the PLAN jump (2026-11-14), so its current-state mark must
  // be painted with the others.
  return ["inspJump", "inspJumpRuntime", "chatViewSec"].map(id => $(id)).filter(Boolean);
}
function _buildInspJump() {
  const main = $("inspJump"), runt = $("inspJumpRuntime");
  if (!main || !runt) return;
  main.innerHTML = ""; runt.innerHTML = "";
  _inspSections().forEach(sec => {
    const key = sec.dataset.insp;
    if (!key || INSP_JUMP_SKIP.indexOf(key) >= 0) return;
    const label = _inspLabel(sec);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ghost";
    b.dataset.inspJump = key;
    b.title = "expand or collapse the " + label + " panel";
    b.setAttribute("aria-label", "expand or collapse the " + label + " panel");
    b.innerHTML = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" '
      + 'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
      + (INSP_JUMP_ICONS[key] || INSP_JUMP_ICONS.plan) + "</svg>";
    b.onclick = () => { _inspJumpToggle(key); _paintInspJump(); };
    if (key === "plan") {
      // 2026-11-14 (operator): "the button icon to collapse expand plan shall be just
      // above autogenerate since used frequently. so near the chat box" — the plan
      // toggle lives in the CHAT group, immediately before the ✨ (which is mounted
      // last in that row), not with the other Inspector jumps.
      const host = $("chatViewSec");
      if (host) {
        const old = host.querySelector('[data-insp-jump="plan"]');
        if (old) old.remove();          // rebuild = replace, never a second plan toggle
        const spark = host.querySelector('[data-gen-surface="chat.prompt"]');
        if (spark) host.insertBefore(b, spark); else host.appendChild(b);
        // 2026-11-15 (operator): "the collapse all groups icon just above the expand or
        // collapse plan one in the sidebar". Both control how much of the transcript
        // tree is open, so they sit together and the fold-all is the row ABOVE the plan
        // toggle — moved here, not in the markup, so a rebuild cannot separate them.
        const groups = host.querySelector('[data-call="toggleGroups"]');
        if (groups) host.insertBefore(groups, b);
        return;
      }
    }
    (INSP_JUMP_RUNTIME.indexOf(key) >= 0 ? runt : main).appendChild(b);
  });
  _paintInspJump();
}
/* ONE jump, two directions: a collapsed section expands (the rail opens and the
   section is centred); an open one collapses in place. */
function _inspJumpToggle(name) {
  const sec = _inspSecOf(name);
  const body = sec && sec.querySelector(".insp-body");
  if (!sec || !body) return;
  if (body.hidden) { _railOpenInsp(name); return; }
  toggleInsp(name);
  // 2026-11-08 (operator): "clicking those sidebar buttons shall also expand/collapse
  // the relevant linked menu". On a phone the inspector IS a drawer: collapsing its
  // last open section used to leave the drawer on screen showing nothing, so the
  // button looked one-way. Close it — the section is the drawer's content.
  if (_vw() <= 1100 && document.body.classList.contains("show-right")
      && !document.querySelector("#inspector section.insp-open")) {
    _toggleMobileDrawer("right");
  }
}
function _paintInspJump() {
  _inspJumpBoxes().forEach(box => {
    Array.prototype.forEach.call(box.children, b => {
      const sec = _inspSecOf(b.dataset.inspJump);
      const on = !!(sec && sec.classList.contains("insp-open"));
      b.classList.toggle("is-current", on);
      if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
    });
  });
  _paintRailObjects();   // 2026-11-15: the object doors keep their accent too
}
/* 2026-11-15 (operator): the two OBJECT buttons are the jump list's deliberate skips
   (`INSP_JUMP_SKIP`) but they open a real Inspector section, so they get the same mark
   from the same source of truth (`.insp-open`) — no second state to drift. */
const RAIL_OBJECT_PANELS = [["editsBtn", "files"], ["apprBtn", "approvals"]];
function _paintRailObjects() {
  RAIL_OBJECT_PANELS.forEach(pair => {
    const b = $(pair[0]); if (!b) return;
    const sec = _inspSecOf(pair[1]);
    const on = !!(sec && sec.classList.contains("insp-open"));
    b.classList.toggle("is-current", on);
    if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
  });
}
function toggleInsp(name) {
  const sec = document.querySelector('#inspector section[data-insp="' + name + '"]');
  if (!sec) return;
  const body = sec.querySelector(".insp-body");
  // 2026-11-22: the body may be on loan to the composer bar — bring it back first.
  if (!body) { _csReturn(); return; }
  body.hidden = !body.hidden;
  sec.classList.toggle("insp-open", !body.hidden);
  localStorage.setItem("sf_insp_" + name, body.hidden ? "0" : "1");
  if (!body.hidden) _loadInspector(name);   // populate on open (no manual ↻)
  _paintInspToggle();   // d2e58ffba442: one section changed -> the aggregate glyph follows
  _paintInspJump();   // a7231e0c1e17: so does the jump list's current-section mark
}
/* 2026-11-22 ROUND 171 (operator): *"trae li ha come sovrabar intercambiabile sopra la msg
   box … non distruggere il RH panel, non duplicare codice"*. The bar BORROWS the live
   inspector body (same ids, same renderers, same listeners) and returns it on close, so the
   Workspace and Plan panels have ONE implementation.
   ROUND 180 (operator, TRAE reference): the same bar is now the SESSION STATUS strip —
   five icon toggles (tasks · files · queue · background shell · goal), a status label,
   and the panel opens above. `queue` and `goal` borrow their REAL nodes (#queueBar,
   #goalBar), so edit/steer/remove and verify/pause/edit/delete keep working; `bg` is a
   compact list read from GET /api/bgjobs. */
/* `var`, not `const`: renderGoal/renderQueue call `_csPaint()`/`_csLabel()` during boot
   and the guards below tolerate the pre-initialisation window. */
var _cs = { key: null, node: null, parent: null, next: null, wasHidden: false };
const _CS_NODES = { queue: "queueBar", goal: "goalBar" };
function _csIsOpen(key) { return !!(_cs && _cs.key === key); }
function _csSec(key) { return document.querySelector('#inspector section[data-insp="' + key + '"]'); }
function _csPaint() {
  if (!_cs) return;
  const on = _cs.key;
  document.querySelectorAll("#cmpSuper .cs-tab").forEach(b => {
    const k = b.dataset.cs;
    b.setAttribute("aria-pressed", String(k === on));
    // A count on the icon (queue · background) so a waiting message is never hidden
    // by the label's priority; the same number goes into the accessible name.
    const n = (k === "queue") ? _q().length
      : (k === "bg") ? (_bgJobs || []).filter(j => j && j.running).length : 0;
    if (b.dataset.baseLabel === undefined) b.dataset.baseLabel = b.getAttribute("aria-label") || "";
    if (n > 0) b.dataset.count = String(n); else b.removeAttribute("data-count");
    const extra = n > 0 ? (k === "queue" ? " \u2014 " + n + " queued" : " \u2014 " + n + " running") : "";
    b.setAttribute("aria-label", b.dataset.baseLabel + extra);
    if (k === "goal") {
      const ok = goalVisible();
      b.disabled = !ok;
      b.setAttribute("aria-disabled", ok ? "false" : "true");
      b.title = ok ? "goal — objective, progress and actions" : "no active goal";
    }
  });
  const x = $("csClose"); if (x) x.hidden = !on;
  _csLabel();
}
/* One label, one place: the active panel's status, else the most urgent live state
   (background command > queued message > goal > open tasks). Empty = nothing to say. */
function _goalStatusText() {
  if (!goalVisible()) return "";
  const g = goalRec.goal || {};
  const st = String(goalRec.effective_status || g.status || "");
  if (st === "paused") return "Goal paused";
  if (st === "completed") return "Goal completed";
  if (st === "reopened") return "Goal reopened";
  return "Goal active";
}
function _taskStatusText(onlyOpen) {
  const tc = $("taskCount");
  const t = tc ? String(tc.textContent || "").trim() : "";
  const m = /^(\d+)\/(\d+)$/.exec(t);
  if (!m) return "";
  const done = Number(m[1]), total = Number(m[2]);
  if (!total) return "";
  if (onlyOpen && done >= total) return "";
  return done + "/" + total + " tasks Completed";
}
function _filesStatusText() {
  const b = $("editsBtnBadge");
  const n = b && !b.hidden ? Number(b.textContent || 0) : 0;
  return n ? n + (n === 1 ? " file changed" : " files changed") : "no changes";
}
function _bgStatusText() {
  const n = (_bgJobs || []).filter(j => j.running).length;
  return n ? n + (n === 1 ? " background command running" : " background commands running") : "nothing running";
}
function _csLabel() {
  const el = $("csLabel");
  if (!el || !_cs) return;
  const q = _q().length;
  let txt = "";
  if (_cs.key === "plan") txt = _taskStatusText(false);
  else if (_cs.key === "files") txt = _filesStatusText();
  else if (_cs.key === "queue") txt = q ? q + " waiting to send" : "no messages waiting";
  else if (_cs.key === "bg") txt = _bgStatusText();
  else if (_cs.key === "goal") txt = _goalStatusText() || "no goal";
  else {
    // 2026-11-21 (operator): a queued message must not disappear behind a background
    // command — the label lists BOTH (queue first: it is the operator's own action).
    const bg = _bgStatusText();
    const parts = [];
    if (q) parts.push(q + " waiting to send");
    if (bg !== "nothing running") parts.push(bg);
    // 2026-12-06: with the separate #todoBar row gone, this ONE label is where the
    // done/total count lives while the compact list is closed (the TRAE line), so the
    // count is never duplicated and never disappears.
    txt = parts.length ? parts.join(" \u00b7 ")
      : (_goalStatusText() || _taskStatusText(true));
  }
  if (el.textContent !== txt) el.textContent = txt;
}
function _csReturn() {
  const key = _cs.key;
  // A fixed goal popover must not outlive its bar: close both before the node goes home.
  if (key === "goal") { goalMenuClose(); goalEditCancel(); }
  // 2026-12-13: the verdict DETAIL and the EDITOR travel with their bar into the
  // dropup (see _csOpen) — both must go HOME before csBody is emptied, otherwise
  // they were left in the composer flow under the absolute dropup.
  if (_cs.verdictNode) {
    if (_cs.verdictParent) _cs.verdictParent.insertBefore(_cs.verdictNode, _cs.verdictNext || null);
    _cs.verdictNode.hidden = _cs.verdictWasHidden;
    _cs.verdictNode = _cs.verdictParent = _cs.verdictNext = null;
  }
  if (_cs.editorNode) {
    if (_cs.editorParent) _cs.editorParent.insertBefore(_cs.editorNode, _cs.editorNext || null);
    _cs.editorNode.hidden = _cs.editorWasHidden;
    _cs.editorNode = _cs.editorParent = _cs.editorNext = null;
  }
  if (_cs.node) {
    if (_cs.parent) _cs.parent.insertBefore(_cs.node, _cs.next || null);
    _cs.node.hidden = _cs.wasHidden;
  }
  const sec = key ? _csSec(key) : null; if (sec) sec.classList.remove("cs-lent");
  _cs.key = _cs.node = _cs.parent = _cs.next = null;
  const body = $("csBody"); if (body) { body.hidden = true; body.innerHTML = ""; }
  if (key === "bg") { _bgPollStop(); _bgPanelSignature = ""; }
  if (key === "queue") renderQueue();
  if (key === "goal") renderGoal();
  _csPaint();
}
function _csOpen(key) {
  if (_cs.key === key) { _csReturn(); return; }
  if (key === "goal" && !goalVisible()) return;
  if (key === "bg") {
    _csReturn();
    _cs.key = "bg";
    $("csBody").hidden = false;
    _renderBgPanel();
    _bgPollStart();
    _loadBgJobs();
    _csPaint();
    return;
  }
  // 2026-12-06 (operator: *"se clicchi quei quattro trattini lì deve apparire la nuova
  // modalità compatta dei Task … non mi puoi duplicare le icone"*): `plan` is the ONE
  // trigger of the compact list, rendered into #csBody like `bg` — it no longer borrows
  // the RH inspector's Plan section, and the deleted #todoBar row is not replaced by a
  // second icon. The sidebar panel keeps its own section, untouched.
  if (key === "plan") {
    _csReturn();
    _cs.key = "plan";
    $("csBody").hidden = false;
    loadPlan();
    renderTaskList($("csBody"));
    _csPaint();
    return;
  }
  let node = null, sec = null;
  if (_CS_NODES[key]) {
    node = $(_CS_NODES[key]);
    if (!node) return;
  } else {
    sec = _csSec(key);
    if (!sec) return;
    node = sec.querySelector(".insp-body");
    if (!node) return;
  }
  _csReturn();
  _cs.key = key; _cs.node = node;
  _cs.parent = node.parentNode; _cs.next = node.nextSibling; _cs.wasHidden = node.hidden;
  if (sec) sec.classList.add("cs-lent");
  node.hidden = false;
  $("csBody").appendChild(node);
  // 2026-12-13 (operator: "verification is not visible over other goal part panel …
  // anchor panels so not overlap"): the goal's sub-panels are NOT floating popovers
  // any more — the EDITOR and the VERDICT are borrowed into the dropup too, so the
  // panel is ONE flow: editor on top, then the bar, then the verdict. `_csReturn`
  // puts both home. CSS makes them static inside `.cs-body`.
  if (key === "goal") {
    const body = $("csBody");
    const ed = $("goalEditPanel");
    if (ed && ed.parentNode !== body) {
      _cs.editorNode = ed; _cs.editorParent = ed.parentNode;
      _cs.editorNext = ed.nextSibling; _cs.editorWasHidden = ed.hidden;
      body.insertBefore(ed, node);          // the editor sits ABOVE the bar
    }
    const vd = $("goalVerdict");
    if (vd && vd.parentNode !== body) {
      _cs.verdictNode = vd; _cs.verdictParent = vd.parentNode;
      _cs.verdictNext = vd.nextSibling; _cs.verdictWasHidden = vd.hidden;
      body.appendChild(vd);                 // the detail sits BELOW the bar
    }
  }
  $("csBody").hidden = false;
  if (key === "queue" && !_q().length) {
    const e = document.createElement("div");
    e.className = "cs-empty";
    e.textContent = "no messages waiting";
    $("csBody").appendChild(e);
  }
  // The borrowed body must be fresh: the same loaders the inspector itself calls.
  if (key === "plan") { loadPlan(); loadGraph(); }
  else if (key === "files") loadEdits();
  _csPaint();
}
document.addEventListener("click", e => {
  const tab = e.target.closest && e.target.closest("#cmpSuper .cs-tab");
  if (tab) { e.preventDefault(); if (!tab.disabled) _csOpen(tab.dataset.cs); return; }
  const x = e.target.closest && e.target.closest("#csClose");
  if (x) { e.preventDefault(); _csReturn(); }
});
/* ROUND 180: shell background jobs — the strip's "N background commands running" and
   its panel. One cache, one poll (5 s, visible tab only), no second renderer. */
var _bgJobs = [], _bgTimer = null, _bgPanelSignature = "";
function _bgJobsSignature(jobs) {
  return JSON.stringify((jobs || []).map(j =>
    [j.job, j.running, j.exit_code, j.command, j.cwd, j.label]));
}
async function _loadBgJobs() {
  if (!sessionId) { _bgJobs = []; _csPaint(); return; }
  try {
    const d = await api("GET", "/api/bgjobs?session=" + encodeURIComponent(sessionId));
    if (d && Array.isArray(d.jobs)) _bgJobs = d.jobs;
  } catch (e) { /* a strip must never break the chat */ }
  _csPaint();   // label + the count on the bg icon
  if (_cs.key === "bg") {
    if (_bgJobsSignature(_bgJobs) !== _bgPanelSignature) _renderBgPanel();
    else _updateBgPanel();
  }
}
function _bgPollStart() {
  if (_bgTimer) return;
  _bgTimer = setInterval(() => {
    if (document.visibilityState === "visible") { _loadBgJobs(); _queueReconcile(); }
  }, 5000);
}
/* 2026-11-21: a message can only wait while a turn runs. If the page missed the
   `done` (a dropped frame, a channel that was closed on us) the queue used to sit
   there for ever with the strip still saying it was running. While something is
   waiting, ask the SERVER every 5 s; when it says idle, drop the stale handle and
   flush — the queue never becomes a dead end. */
async function _queueReconcile() {
  if (!sessionId || !_q().length) return;
  try {
    const l = await api("GET", "/api/chat/live");
    if (((l && l.active) || []).includes(sessionId)) return;
    const es = turnSSE[sessionId];
    if (es) { try { es.close(); } catch (e) {} delete turnSSE[sessionId]; }
    setRunning(sessionId, false);
    flushQueue(sessionId);
  } catch (e) { /* offline: try again on the next tick */ }
}
function _bgPollStop() {
  if (_bgTimer) { clearInterval(_bgTimer); _bgTimer = null; }
}
function _updateBgPanel() {
  const box = $("csBody");
  if (!box || _cs.key !== "bg") return;
  box.querySelectorAll(".cs-bgrow").forEach((row, i) => {
    const job = (_bgJobs || [])[i];
    if (!job) return;
    const state = job.running ? Math.round(Number(job.seconds) || 0) + "s"
      : (job.exit_code == null ? "done" : "exit " + job.exit_code);
    const meta = row.querySelector(".cs-bgmeta");
    if (meta && meta.textContent !== state) meta.textContent = state;
    const tail = box.querySelector('[data-bgt="' + i + '"]');
    if (tail && tail.textContent !== (job.tail || "")) tail.textContent = job.tail || "";
  });
}
function _renderBgPanel() {
  const box = $("csBody");
  if (!box || _cs.key !== "bg") return;
  const jobs = _bgJobs || [];
  _bgPanelSignature = _bgJobsSignature(jobs);
  const rows = jobs.map((j, i) => {
    const st = j.running ? Math.round(Number(j.seconds) || 0) + "s"
      : (j.exit_code == null ? "done" : "exit " + j.exit_code);
    return '<div class="cs-bgrow">'
      + '<span class="cs-bgcmd" title="' + _attr(j.command || j.job) + '">' + esc(j.command || j.job) + '</span>'
      + '<span class="cs-bgmeta">' + esc(st) + '</span>'
      + '<button type="button" class="ghost" data-bgtail="' + i + '" title="show the end of the log" aria-label="show the log">▸</button>'
      + (j.running ? '<button type="button" class="ghost" data-bgstop="' + _attr(j.job) + '" title="stop this command">stop</button>' : "")
      + '</div><div class="cs-bgpathrow">'
      + '<a href="#" class="cs-bgpath" data-bgtab="' + _attr(j.job)
      + '" style="display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:ui-monospace,monospace" title="open this process log in Terminal">'
      + esc(j.cwd || "(workspace unavailable)") + "</a></div>"
      + '<pre class="cs-bgtail" data-bgt="' + i + '" hidden>' + esc(j.tail || "") + "</pre>";
  });
  box.innerHTML = '<div class="cs-bg">'
    + (rows.length ? rows.join("") : '<div class="cs-empty">nothing running</div>')
    + '<div class="cs-bgfoot"><button type="button" class="lnk" data-bgfeed="1">all processes ↗</button></div></div>';
  box.querySelectorAll("[data-bgtail]").forEach(b => {
    b.onclick = () => {
      const t = box.querySelector('[data-bgt="' + b.dataset.bgtail + '"]');
      if (!t) return;
      t.hidden = !t.hidden;
      b.textContent = t.hidden ? "▸" : "▾";
    };
  });
  box.querySelectorAll("[data-bgstop]").forEach(b => {
    b.onclick = async () => {
      const r = await api("POST", "/api/bgjobs", { job: b.dataset.bgstop });
      if (r && r.error && typeof toast === "function") toast("stop: " + r.error, "err");
      _loadBgJobs();
    };
  });
  // 2026-12-31 (operator, phone: *"see the batch process hyperlink. they do nothing,
  // don't open the relevant terminal in mobile"*): `focusInsp` only expands the
  // section — it never opens the RIGHT DRAWER, and on a phone the inspector IS a
  // drawer (body.show-right), so the panel opened behind a still-closed rail and the
  // tap looked dead. `_railOpenInsp` is the ONE door that ALSO surfaces the rail
  // (drawer on a phone, un-collapse on a desktop column).
  box.querySelectorAll("[data-bgtab]").forEach(a => {
    a.onclick = ev => {
      ev.preventDefault();
      _csReturn();
      _railOpenInsp("terminal");
      termTabs().then(() => termSelect("bgjob:" + a.dataset.bgtab));
    };
  });
  const f = box.querySelector("[data-bgfeed]");
  if (f) f.onclick = () => { _csReturn(); _railOpenInsp("feed"); };
}
/* ROUND 174 removed the copied plan summary; ROUND 180 brings a DIFFERENT line — the
   live status of the selected item (or the most urgent state), owned by `_csLabel`. */
// M3: deferred — _csPaint reaches goalRec (let in 13-plan-goal) and _loadBgJobs reads
// sessionId (let in 01-core); in the import cycle those modules may evaluate AFTER
// this one, so run on DOMContentLoaded (whole graph evaluated, DOM ready).
document.addEventListener("DOMContentLoaded", () => {
  _csPaint();
  _bgPollStart();   // ROUND 180: the background-command count every 5 s (visible tab only)
  _loadBgJobs();
});
function _setAllInspector(open) {
  document.querySelectorAll("#inspector section[data-insp]").forEach(section => {
    const body = section.querySelector(".insp-body");
    if (!body) return;
    const wasHidden = body.hidden;
    body.hidden = !open;
    section.classList.toggle("insp-open", open);
    localStorage.setItem("sf_insp_" + section.dataset.insp, open ? "1" : "0");
    if (open && wasHidden) _loadInspector(section.dataset.insp);
  });
  _paintInspToggle();   // d2e58ffba442: one control, its glyph is the state
  _paintInspJump();   // a7231e0c1e17
}
/* GenAI trace (RH inspector, data-insp=trace): renders the additive `genai`
   block of the EXISTING run trace (GET /api/runs/<id>/trace, served by
   get_run_trace in util/tracing.py). Fetched only on section open / refresh -
   no SSE, no polling, no second feed. A chat run id IS its session id, so the
   session id is the fallback when no graph run is loaded yet. */
async function loadGenAITrace() {
  const box = $("genaiBody"); if (!box) return;
  const rid = listRunId() || sessionId;
  if (!rid) {
    box.innerHTML = '<div class="remaining">no run selected - open a session first</div>';
    _isum("sTrace", "");
    return;
  }
  let d = null;
  try { d = await api("GET", "/api/runs/" + encodeURIComponent(rid) + "/trace"); } catch (e) { d = null; }
  const g = (d && d.genai) || null;
  if (!g || !Object.keys(g).length) {
    box.innerHTML = '<div class="remaining">no GenAI trace recorded for this run</div>';
    _isum("sTrace", "no genai");
    return;
  }
  const rows = [
    ["span", g.span_name], ["model", g.model],
    ["input tokens", g.input_tokens], ["output tokens", g.output_tokens],
    ["key", g.key], ["format", g.format],
  ];
  box.innerHTML = rows.map(function (r) {
    const v = (r[1] === null || r[1] === undefined || r[1] === "") ? "-" : String(r[1]);
    return '<div class="hrow"><span class="remaining">' + esc(r[0]) + '</span> <span>' + esc(v) + '</span></div>';
  }).join("");
  _isum("sTrace", g.span_name || g.model || "");
}
function _loadInspector(name) {
  const key = ({ graph: "plan", plan: "plan" })[name] || name;
  if (key === "plan") { loadPlan(); loadGraph(); }
  else if (key === "context") { loadCtx(); }
  else if (key === "cost") { loadCosts(); }
  else if (key === "rules") { loadRulesPanel(); }
  else if (key === "approvals") { loadApprovals(); }
  else if (key === "feed") { loadRunning(); }
  else if (key === "files") { loadEdits(); loadRules(); }
  else if (key === "codebase") { cbStatus(); loadIndexCfg(); }
  else if (key === "git") { loadGit(); }
  else if (key === "terminal") { termTabs(); }
  else if (key === "trace") { loadGenAITrace(); }
}
function focusInsp(name, opts) {
  const map = { graph: "plan", plan: "plan", context: "context", approvals: "approvals", files: "files", codebase: "codebase", feed: "feed" };
  const key = map[name] || name;
  const sec = document.querySelector('#inspector section[data-insp="' + key + '"]');
  if (sec) {
    sec.querySelector(".insp-body").hidden = false;
    sec.classList.add("insp-open");
    // JAG-506: an in-panel click (Codebase hit -> editor) must not move the rail.
    if (!opts || opts.scroll !== false) {
      requestAnimationFrame(function () { sec.scrollIntoView({ block: "start" }); });
    }
  }
  localStorage.setItem("sf_insp_" + key, "1");
  _loadInspector(key);
}
function restoreInspector() {
  // 2026-11-01 (v2): the operator's stored "every section open" state WAS the
  // wall he reported ("apri tutti i menu vedi che roba"). The new default is ONE
  // open section; a one-time migration drops the old per-section keys so that
  // default applies exactly once, then his choices stick again.
  if (localStorage.getItem("sf_insp_v") !== "2") {
    Object.keys(localStorage).forEach(k => { if (k.indexOf("sf_insp_") === 0) localStorage.removeItem(k); });
    localStorage.setItem("sf_insp_v", "2");
  }
  document.querySelectorAll("#inspector section").forEach(s => {
    const v = localStorage.getItem("sf_insp_" + s.dataset.insp);
    if (v === "0") { s.querySelector(".insp-body").hidden = true; s.classList.remove("insp-open"); }
    else if (v === "1") { s.querySelector(".insp-body").hidden = false; s.classList.add("insp-open"); }
  });
  _paintInspToggle();   // d2e58ffba442
}
/* 2026-11-01: the Inspector became a list of VIEWS, like the sessions rail —
   every section is a row you can collapse and DRAG to reorder, and the order is
   remembered (VS Code's movable views are the reference). The grip is injected
   here instead of being written ten times in the markup, so a new section gets
   the same affordance for free; it only shows on hover, so the rail stays quiet. */
const INSP_ORDER_KEY = "sf_insp_order";
function _inspList() {
  const box = $("inspector");
  return box ? (box.querySelector(".insp-list") || box) : null;
}
function _inspSections() {
  return Array.prototype.slice.call(document.querySelectorAll("#inspector section[data-insp]"));
}
const INSP_DEFAULT_ORDER = ["git", "approvals", "cost", "context", "plan", "rules", "files", "codebase", "terminal", "feed"];
function _applyInspOrder() {
  const box = _inspList();
  if (!box) return;
  let ids = [];
  try { ids = JSON.parse(localStorage.getItem(INSP_ORDER_KEY) || "[]"); } catch (e) { ids = []; }
  if (!Array.isArray(ids) || ids.length < 2) ids = INSP_DEFAULT_ORDER.slice();
  const by = new Map(_inspSections().map(s => [s.dataset.insp, s]));
  ids.forEach(id => { const s = by.get(id); if (s) box.appendChild(s); });
}
function _initInspectorChrome() {
  const box = $("inspector");
  if (!box) return;
  _applyInspOrder();
  _inspSections().forEach(sec => {
    if (!sec.querySelector(".insp-grip")) {
      const g = document.createElement("span");
      g.className = "insp-grip";
      g.textContent = "\u283f";
      g.title = "drag to reorder this panel (same gesture as the session list)";
      g.setAttribute("aria-hidden", "true");
      sec.insertBefore(g, sec.firstChild);
    }
    const grip = sec.querySelector(".insp-grip");
    if (sec.dataset.dragBound || !grip) return;
    sec.dataset.dragBound = "1";
    /* 2026-11-01: this list is a plain vertical stack, so it drives its own drag
       instead of the grouped/region shape `DragSort.bind` models for the sessions
       rail (a shared engine that has to be told about regions, groups and a server
       order was the wrong contract here — and the operator reported the panels did
       not move at all). The pure reorder MATH stays shared: DragSort.moveItem. */
    grip.addEventListener("pointerdown", e => {
      if (e.button !== 0 || e.target !== grip) return;
      e.preventDefault();
      const startY = e.clientY;
      const me = sec.dataset.insp;
      let live = false, targetId = null, after = false;
      try { grip.setPointerCapture(e.pointerId); } catch (_) {}
      const clear = () => box.querySelectorAll(".drop-before,.drop-after")
        .forEach(el => el.classList.remove("drop-before", "drop-after"));
      const onMove = ev => {
        if (!live && Math.abs(ev.clientY - startY) < 6) return;
        live = true;
        sec.classList.add("dragging");
        const under = document.elementFromPoint(ev.clientX, ev.clientY);
        const row = (under && under.closest) ? under.closest("#inspector section[data-insp]") : null;
        const t = (row && row !== sec) ? row : null;
        targetId = t ? t.dataset.insp : null;
        after = false;
        if (t) {
          const r = t.getBoundingClientRect();
          after = ev.clientY >= r.top + r.height / 2;
        }
        clear();
        if (t) t.classList.add(after ? "drop-after" : "drop-before");
      };
      const onUp = () => {
        grip.removeEventListener("pointermove", onMove);
        grip.removeEventListener("pointerup", onUp);
        grip.removeEventListener("pointercancel", onUp);
        sec.classList.remove("dragging");
        clear();
        if (!live || !targetId) return;
        const next = DragSort.moveItem(_inspSections().map(s => s.dataset.insp), me, targetId, after);
        localStorage.setItem(INSP_ORDER_KEY, JSON.stringify(next));
        _applyInspOrder();
        _buildInspJump();   // a7231e0c1e17: the jumps follow the new order
      };
      grip.addEventListener("pointermove", onMove);
      grip.addEventListener("pointerup", onUp);
      grip.addEventListener("pointercancel", onUp);
    });
  });
}
restoreInspector();
_initInspectorChrome();
_buildInspJump();   // a7231e0c1e17: the rail's jump list
function openPanel(name, opts) { focusInsp(name, opts); }

/* ---- JAG-400: CODEBASE index — PER WORKSPACE (like project rules) ---- */
function _cbQS() { return sessionId ? ("?session=" + encodeURIComponent(sessionId)) : ""; }
let _cbWorkspace = "", _cbBuildBusy = false, _cbProgressTimer = null;
// The session's own folder can be an EMPTY agent workspace. The panel then offers
// an explicit "index the default workspace" action instead of swapping the scope.
let _cbDefault = "";
let _cbFilesOpen = false;
function _setCbBuildBusy(busy) {
  _cbBuildBusy = !!busy;
  const btn = $("cbBuildBtn");
  if (btn) {
    btn.disabled = _cbBuildBusy;
    btn.setAttribute("aria-busy", _cbBuildBusy ? "true" : "false");
    // the idle label lives in the markup (ONE truth) — the busy pass only swaps it
    if (_cbBuildBusy) {
      if (!btn.dataset.idle) btn.dataset.idle = btn.textContent;
      btn.textContent = "Indexing…";
    } else if (btn.dataset.idle) {
      btn.textContent = btn.dataset.idle;
      delete btn.dataset.idle;
    }
  }
}
function _applyCodebaseEvent(ev) {
  const kind = ev && ev.kind, d = ev || {};
  if (!kind || !kind.startsWith("index.")) return;
  if (d.session && d.session !== sessionId) return;
  if (d.workspace && _cbWorkspace && d.workspace !== _cbWorkspace) return;
  const progress = $("cbProgress"), text = $("cbProgressText"), spinner = progress && progress.querySelector(".cb-spinner");
  if (!progress || !text) return;
  clearTimeout(_cbProgressTimer);
  if (kind === "index.progress") {
    _setCbBuildBusy(true);
    progress.hidden = false;
    progress.className = "cb-progress";
    if (spinner) spinner.hidden = false;
    if (d.phase === "scan") {
      text.textContent = "Scanning workspace · " + Number(d.scanned_files || 0).toLocaleString("en-US") + " files discovered";
    } else if (d.phase === "embedding") {
      text.textContent = "Embedding vectors · " +
        Number(d.embedded || 0).toLocaleString("en-US") + " / " +
        Number(d.total_embeddings || 0).toLocaleString("en-US") + " chunks";
    } else {
      text.textContent = "Preparing codebase index…";
    }
    return;
  }
  _setCbBuildBusy(false);
  progress.hidden = false;
  if (kind === "index.error") {
    progress.className = "cb-progress is-error";
    if (spinner) spinner.hidden = true;
    text.textContent = "Build failed · " + String(d.error || "unknown error");
    return;
  }
  progress.className = "cb-progress is-ok";
  if (spinner) spinner.hidden = true;
  text.textContent = "Complete · " + Number(d.files || 0).toLocaleString("en-US") +
    " files · " + Number(d.chunks || 0).toLocaleString("en-US") + " chunks" +
    (d.duration_ms ? " · " + Math.round(Number(d.duration_ms) / 1000) + "s" : "") +
    (d.embed_error ? " · vectors incomplete" : "");
  cbStatus();
  _cbProgressTimer = setTimeout(() => { progress.hidden = true; }, 10000);
}
/* ONE age formatter for every surface (codebase panel, MyArtifacts, …). */
function _ago(ts) {
  const secs = Math.max(0, Math.round((Date.now() / 1000) - Number(ts || 0)));
  if (secs < 60) return secs + "s ago";
  if (secs < 3600) return Math.round(secs / 60) + "m ago";
  return Math.round(secs / 3600) + "h ago";
}
async function cbStatus() {
  try {
    const s = await api("GET", "/api/codebase/status" + _cbQS());
    const prevWorkspace = _cbWorkspace;
    _cbWorkspace = s.workspace || "";
    if (prevWorkspace && prevWorkspace !== _cbWorkspace) {
      _setCbBuildBusy(false);
      const progress = $("cbProgress");
      if (progress) progress.hidden = true;
      // The file list belongs to the OLD workspace: close it with the scope change.
      _cbFilesOpen = false;
      const fbox = $("cbFilesBox");
      if (fbox) { fbox.innerHTML = ""; fbox.hidden = true; }
    }
    const meta = $("cbMeta");
    if (s.error) {
      if (meta) meta.innerHTML = '<span class="cb-error">Could not read index status · ' + esc(s.error) + "</span>";
      return s;
    }
    const files = Number(s.files || 0), chunks = Number(s.chunks || 0), embedded = Number(s.embedded || 0);
    _cbDefault = s.default_workspace || "";
    const btnDefault = $("cbDefaultBtn");
    if (btnDefault) {
      const offer = files === 0 && !!_cbDefault && _cbDefault !== _cbWorkspace;
      btnDefault.hidden = !offer;
      if (offer) btnDefault.title = "no indexable file in " + _cbWorkspace +
        " — link and index " + _cbDefault + " instead";
    }
    const count = n => n.toLocaleString("en-US");
    // "I see what is real": the automatic pass is silent by design, so the panel
    // must say whether a watcher exists and when it last ran.
    const auto = s.auto || {}, watcher = auto.watcher || {}, last = watcher.last || null;
    const autoOn = auto.enabled !== false;
    let autoHow = "";
    if (!autoOn) autoHow = " · automatic indexing is off";
    else if (!watcher.watched) autoHow = " · <span class=\"cb-off\">no watcher for this workspace</span>";
    else if (!last) autoHow = " · waiting for the first pass";
    else if (last.error) autoHow = " · <span class=\"cb-err\">last pass failed · " + esc(last.error) + "</span>";
    else if (last.skipped) autoHow = " · " + esc(last.skipped);
    else autoHow = " · last pass " + _ago(last.at) + " · " + count(Number(last.files || 0)) +
      " files · every " + Number(watcher.interval_s || 10) + "s";
    // 67f6ac7fc0bd: "auto-index …" and the freshness verdict are ONE line — two separate
    // lines said almost the same thing ("no watcher" then "no re-index needed").
    const fr = s.freshness || null;
    // 2026-12-09 (operator: "the panel says no re-index needed while it also says
    // Embedding incomplete"): freshness answers FILES, never VECTORS. A complete
    // file walk with 4 810 chunks unembedded is NOT fresh; say what is pending.
    const pending = Math.max(0, chunks - embedded);
    let freshHtml = "";
    if (fr) {
      if (fr.stale) {
        const n = Number(fr.newer_files || 0);
        freshHtml = ' \u00b7 <span class="cb-stale">\u26a0 ' +
          esc(fr.reason || (count(n) + (n === 1 ? " file is" : " files are") + " newer than the index")) +
          " \u00b7 press build to re-index</span>";
      } else if (pending > 0) {
        freshHtml = ' \u00b7 <span class="cb-stale">\u26a0 ' + count(pending) +
          " vector" + (pending === 1 ? "" : "s") +
          " pending \u00b7 the auto pass retries (reason above)</span>";
      } else {
        // A warm watcher is proof enough (it just walked the tree), so no scan happened.
        const how = fr.source === "watcher"
          ? "auto-index just walked it"
          : "checked " + count(Number(fr.checked || 0)) + " files" + (fr.partial ? " (partial)" : "");
        freshHtml = ' \u00b7 <span class="cb-fresh">\u2713 no re-index needed \u00b7 ' + esc(how) + "</span>";
      }
    }
    const autoHtml = '<div class="cb-line cb-wrap">auto-index <b>' + (autoOn ? "on" : "off") + "</b>" +
      autoHow + freshHtml + "</div>";
    if (meta) meta.innerHTML = (s.exists
      ? '<div class="cb-line"><b>' + count(files) + "</b> files · <b>" + count(chunks) +
        "</b> chunks · <b>" + count(embedded) + "/" + count(chunks) + "</b> vectors</div>" +
        '<div class="cb-line"><b class="cb-path" title="' + _attr(_cbWorkspace) + '">' +
        esc(_short(_cbWorkspace)) + "</b> · " + esc(s.embed_model || "lexical only") +
        (s.dim ? " · " + count(Number(s.dim)) + "d" : "") +
        " · " + esc(_fmtSize((s.size_kb || 0) * 1024)) +
        (s.built_at ? " · built " + _ago(s.built_at) : "") + "</div>" +
        autoHtml +
        (s.embed_error ? '<span class="cb-error">Embedding incomplete · ' + esc(s.embed_error) + "</span>" : "") +
        (files === 0 ? '<span class="cb-empty">' +
          esc(s.hint || "No indexable files found. Check this workspace and its ignore patterns.") +
          "</span>" : "")
      : '<div class="cb-line"><b class="cb-path" title="' +
        _attr(_cbWorkspace) + '">' + esc(_short(_cbWorkspace)) + "</b></div>" +
        autoHtml +
        '<span class="cb-empty">No index yet. Build to scan this workspace.</span>');
    _isum("sCodebase", s.exists ? (count(files) + " files · " + count(chunks) + " chunks") : "empty", s.exists && files ? "" : "warn");
    return s;
  } catch (e) { const meta = $("cbMeta"); if (meta) meta.textContent = "error: " + e; }
}
async function cbFiles() {
  const box = $("cbFilesBox"); if (!box) return;
  // A TOGGLE: clicking `files` again closes the list instead of leaving it stuck open.
  if (_cbFilesOpen) { _cbFilesOpen = false; box.innerHTML = ""; box.hidden = true; return; }
  _cbFilesOpen = true; box.hidden = false;
  box.innerHTML = '<div class="remaining">loading…</div>';
  try {
    const r = await api("GET", "/api/codebase/files" + _cbQS());
    const rows = r.files || [];
    box.innerHTML = rows.length
      ? ('<div class="remaining" style="margin-bottom:4px">' + rows.length + " files · " +
         rows.reduce((n, f) => n + (f.chunks || 0), 0) + " chunks</div>" +
         rows.map(f => '<div style="display:flex;gap:6px;font-size:11px;align-items:center">' +
           '<span data-open="' + _attr(f.path) + '" style="flex:1;min-width:0;cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="open ' + _attr(f.path) + '">' +
           // d7acd3275bf7: a digit needs a unit — "12" alone says nothing.
           esc(_short(f.path)) + '</span><span style="flex:0 0 auto;color:var(--dim);font-size:10px;white-space:nowrap" title="indexed chunks">' +
           (f.chunks || 0) + " chunks</span></div>").join(""))
      : '<div class="remaining">nothing indexed yet — press build</div>';
    box.querySelectorAll("[data-open]").forEach(el => el.onclick = () => openInEditor(el.getAttribute("data-open")));
  } catch (e) { box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function cbBuild(force) {
  if (_cbBuildBusy) return;
  _setCbBuildBusy(true);
  _applyCodebaseEvent({ kind: "index.progress", phase: "start",
                        session: sessionId, workspace: _cbWorkspace });
  try {
    const r = await api("POST", "/api/codebase/build", { session: sessionId || undefined, force: !!force });
    if (r.error || r.ok === false) {
      _applyCodebaseEvent({ kind: "index.error", session: sessionId,
                            workspace: _cbWorkspace, error: r.error || "request failed" });
      if (typeof toast === "function") toast("Codebase build failed", "err");
    } else if (!Number(r.files || 0)) {
      if (typeof toast === "function") toast(
        "No indexable files in " + _short(r.workspace || _cbWorkspace), "err");
      await cbStatus();
    } else {
      if (typeof toast === "function") toast(
        "Codebase ready · " + r.files + " files / " + r.chunks + " chunks",
        r.embed_error ? "err" : "ok");
      await cbStatus();
    }
  } catch (e) {
    _applyCodebaseEvent({ kind: "index.error", session: sessionId,
                          workspace: _cbWorkspace, error: String(e) });
    if (typeof toast === "function") toast("Codebase build failed", "err");
  } finally {
    if (_cbBuildBusy) _setCbBuildBusy(false);
  }
}
async function cbSearch() {
  const q = $("cbQuery") ? $("cbQuery").value.trim() : "";
  const box = $("cbResults");
  if (!q) { if (box) box.innerHTML = ""; return; }
  if (box) box.innerHTML = '<div class="remaining">searching…</div>';
  try {
    const r = await api("POST", "/api/codebase/search", { session: sessionId || undefined, q: q, k: 12 });
    const rows = r.results || [];
    box.innerHTML = rows.length
      ? ('<div class="remaining" style="margin-bottom:4px">' + esc(r.mode || "bm25") + " · " + rows.length + " hits</div>" +
         rows.map(x => '<div class="ctxitem" data-open="' + _attr(x.path) + '" title="open ' + _attr(x.path) + '">' +
           "<b>" + esc(_short(x.path)) + ":" + (x.start || "") + "</b> " + esc(x.name || "") +
           '</div><div class="remaining" style="margin:0 0 6px 4px">' +
           esc((x.snippet || "").replace(/\n/g, " ").slice(0, 220)) + "</div>").join(""))
      : '<div class="remaining">no matches</div>';
    box.querySelectorAll("[data-open]").forEach(el => el.onclick = () => openInEditor(el.getAttribute("data-open")));
  } catch (e) { if (box) box.innerHTML = '<div class="remaining">error: ' + esc(String(e)) + "</div>"; }
}
async function cbClear() {
  if (typeof confirmDelete === "function" && !(await confirmDelete("delete THIS workspace's codebase index?"))) return;
  try { await api("POST", "/api/codebase/clear", { session: sessionId || undefined }); cbStatus(); } catch (e) {}
}
/* An agent session owns an EMPTY folder, so its code index is legitimately empty.
   Link the DEFAULT workspace to this session and build it — one explicit click,
   never a silent scope swap (the Workspace rail shows the result). */
async function cbUseDefaultWorkspace() {
  if (!_cbDefault) return;
  const target = _cbDefault;
  try {
    const r = await api("POST", "/api/workspace", { session: sessionId || undefined, path: target });
    if (!r || r.ok === false) {
      if (typeof toast === "function") toast("Could not link " + _short(target), "err");
      return;
    }
    // "I see what is real": the Workspace rail must show the folder we just linked,
    // not the empty agent folder it showed a second ago.
    if (typeof loadRules === "function") await loadRules();
    await cbStatus();
    await cbBuild(false);
  } catch (e) {
    if (typeof toast === "function") toast("error: " + e, "err");
  }
}

// M3: module exports
export { INSP_JUMP_SKIP, INSP_JUMP_RUNTIME, INSP_JUMP_ICONS, _inspSecOf, _inspLabel, _inspJumpBoxes, _buildInspJump, _inspJumpToggle, _paintInspJump, RAIL_OBJECT_PANELS, _paintRailObjects, toggleInsp, _cs, _CS_NODES, _csIsOpen, _csSec, _csPaint, _goalStatusText, _taskStatusText, _filesStatusText, _bgStatusText, _csLabel, _csReturn, _csOpen, _bgJobs, _bgTimer, _loadBgJobs, _bgPollStart, _queueReconcile, _bgPollStop, _renderBgPanel, _setAllInspector, _loadInspector, loadGenAITrace, focusInsp, restoreInspector, INSP_ORDER_KEY, _inspList, _inspSections, _applyInspOrder, _initInspectorChrome, openPanel, _cbQS, _cbWorkspace, _cbBuildBusy, _cbProgressTimer, _cbDefault, _cbFilesOpen, _setCbBuildBusy, _applyCodebaseEvent, _ago, cbStatus, cbFiles, cbBuild, cbSearch, cbClear, cbUseDefaultWorkspace };

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { cbBuild, cbClear, cbFiles, cbSearch, cbStatus, cbUseDefaultWorkspace, loadGenAITrace, toggleInsp });
