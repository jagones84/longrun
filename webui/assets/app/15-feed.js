/* 2026-12-09 (operator: "media in the msg box and send queue is reported only as a
   path at the moment of actual sending … it must not differ between web app and
   Telegram"): a caption-less media turn has EMPTY clean text, so the old
   `_userBubblePresent(clean || d.text)` check fell through to the RAW model
   preamble ("- file: /path") and painted paths. The live `chat.user` echo now
   renders the same clean text + chips as a reload. For the empty-text case the
   duplicate probe must match the CHIP PATHS, because `_userBubblePresent("")`
   is always true. */
function _userAttachmentsPresent(atts) {
  const paths = (atts || []).map(a => String((a && a.value) || "")
    .replace(/^file:\s*/, "").trim()).filter(Boolean);
  if (!paths.length) return false;
  const chips = [...document.querySelectorAll("#log .chatatt")];
  return paths.every(p => chips.some(c => c.dataset.path === p));
}

/* JAG-168: a chat turn belongs to ONE session. `turnSSE` maps each session to
   its live EventSource and `runningSessions` marks the busy ones, so switching
   to another session never aborts a turn nor paints its output into the wrong
   log — every session runs independently in parallel. */


// M3: cross-module imports
import { $, feedSince, sessionId, setFeedSince, setCurAns, setCurThink} from './01-core.js';
import { _shortTok, applyThreadTitles, loadThreadTitles, nameThreads } from './02-chat-todos.js';
import { authQS, who } from './03-pwa.js';
import { _forgetChatScrollState, _forgetTodoOpenState, _historySeq, _refreshJobSheet, _turnBegin, _turnEnd, _setTurnOrigin, endStream } from './04-toolcards.js';
import { _applyFinalReply, _attachmentPending, _goalVerdictRow, _q, _resetChatTree, _userBubblePresent, flushQueue } from './05-transcript.js';
import { toast } from './06-composer.js';
import { _bindRenderStream, _attachmentChips, _bindAttachmentChips, _splitAttBlock, api, send } from './08-slash-send.js';
import { _agentNum, _agents, _sidebarOrder, _railLevelReset, loadAgents, loadSessions, openSessMenu, selectSession } from './09-sessions.js';
import { _paintHistoryStart, loadHistory, reloadChat } from './10-session-actions.js';
import { _isum, loadCtx, loadRulesPanel } from './11-context-costs.js';
import { loadSettingsForms } from './12-settings.js';
import { applyGraphEvent, graph, loadDocBar, loadGoal, loadGraph, loadPlan, renderGraph, replanGraph } from './13-plan-goal.js';
import { _sessList, _sessModel, _sessTitle, approvalCard, improveCard, loadApprovals, loadHome, loadImprovement, loadRemainsPill } from './14-models-approvals.js';
import { confirmDelete, loadBestofn, loadDifficulty, loadGoalVerify, loadMcpClients, loadRules, loadRuntime, loadSkills, loadVerifier, renderTools } from './16-tools-panels.js';
import { _winRestore, scheduleDiagnosticsRefresh, settingsSyncFromBackend, subagentsSyncFromBackend } from './17-settings-window.js';
import { _applyCodebaseEvent, _loadBgJobs, focusInsp } from './18-inspector.js';
import { esc, loadIndexCfg } from './19-knowledge-docs.js';
import { _artIfOpen, loadEdits, refreshEdits, _gitMergeRefresh } from './20-git.js';
import { linkifyAll } from './21-diff-markdown.js';
import { loadMemories } from './22-terminal-memory.js';
import { _closeSessionsChrome, _dpZoom, _settleHandles, revealActiveSession, showSessions } from './23-layout-boot.js';

let turnSSE = {};                // sessionId -> EventSource of a running chat turn
let _streamedDone = {};          // JAG-500: sessionId -> true once THIS tab streamed its turn to the end
let runningSessions = {};        // sessionId -> true while its chat turn streams
/* 2026-12-05: the epoch of the last RUNNING event per session — the same guard
   4a1c5cc7f47e gave the `naming` marker. `loadSessions` reconciles `running` from the
   server list, and a list REQUESTED before a `chat.run` can resolve AFTERSIDE it:
   its `running:false` then erased the marker the event had just painted. A turn
   THIS tab streams survived (turnSSE guards it), but a FOREIGN turn (telegram, a
   job, a teammate) has no such guard — so its row stayed idle for the WHOLE turn
   (operator: "session running … no animation and not identified as running").
   The epoch tells a stale list from a real "no longer running". */
let _runningEpoch = 0;
let _runningSeen = Object.create(null);
/* 5955a8841bda: sessionId -> true while a BACKGROUND model job (the label naming) runs for
   it.
   The rail used to show nothing until `threads.named`, so a chat that was naming
   looked idle and two of them could not be told apart. Per SESSION on purpose: the
   status of a chat must follow that chat, never "something is running somewhere". */
let namingSessions = Object.create(null);
/* 4a1c5cc7f47e: the epoch of the last naming EVENT per session, so `loadSessions` can
   tell a stale list (requested before the event) from a real "no longer naming".
   Without it a render would erase the marker a start event had just painted. */
let _namingEpoch = 0;
let _namingSeen = Object.create(null);
function setNaming(sid, on) {
  if (!sid) return;
  if (on) namingSessions[sid] = true; else delete namingSessions[sid];
  _namingSeen[sid] = ++_namingEpoch;   // the epoch decides which render wins
  document.querySelectorAll('.sess[data-sid="' + sid + '"]').forEach(
    row => row.classList.toggle("naming", !!on));
  _namingBtn(sid, !!on);
}
/* 4a1c5cc7f47e: the 🏷 control's in-flight look. It is a class on the SAME button — the
   SVG keeps its place and spins — so a finished run leaves the rail exactly as it
   was. Only the OPEN chat owns the control (another chat's run is its row's
   business, like every other per-session marker). */
function _namingBtn(sid, on) {
  const b = document.querySelector('[data-call="nameThreads"]');
  if (!b) return;
  if (sid && sessionId && sid !== sessionId) return;
  b.classList.toggle("is-busy", !!on);
  if (on) b.setAttribute("aria-busy", "true"); else b.removeAttribute("aria-busy");
}
/* JAG-479: reading state is genuinely the CLIENT's (the server cannot know which
   browser looked at a chat), so it lives in localStorage and is pruned against the
   real session list on every refresh — a deleted session never leaves a ghost row. */
const UNREAD_KEY = "sf_unread";
function _loadUnread() {
  try { const v = JSON.parse(localStorage.getItem(UNREAD_KEY) || "{}");
    return (v && typeof v === "object" && !Array.isArray(v)) ? v : {}; }
  catch (e) { return {}; }
}
function _saveUnread() { try { localStorage.setItem(UNREAD_KEY, JSON.stringify(doneSessions)); } catch (e) {} }
let doneSessions = _loadUnread();  // JAG-218/479: finished while you were on another
                                  // session — PERSISTED, so the bell + the runs
                                  // panel survive a reload until the session is opened
function setRunning(sid, on) {
  if (!sid) return;
  if (on) { runningSessions[sid] = true; clearDone(sid); }
  else { delete runningSessions[sid]; compactBarClear(sid); _actClear(sid); }
  // 2026-12-05: a LIVE signal always beats a session list that may have left the
  // server BEFORE it (see `_runningSeen`); `loadSessions` reads this epoch.
  _runningSeen[sid] = ++_runningEpoch;
  // JAG-414: update every row of this session (76f64a41f747 draws it once, but the
  // selector stays so a future grouping change cannot leave a stale copy).
  document.querySelectorAll('.sess[data-sid="' + sid + '"]').forEach(
    row => row.classList.toggle("running", !!on));
  // JAG-465: the Plan panel marks the step of a LIVE turn (animated); re-render so
  // the marker appears/disappears the moment the turn starts or ends.
  if (sid === sessionId) { try { renderGraph(); } catch (e) {} }
  renderRuns();       // JAG-479: the rail's running COUNT follows the real signal
  refreshSendBtn();   // JAG-424: the send button becomes STOP while the ACTIVE turn runs
}
/* 2026-12-05 (operator): *"the webui … not identified as running [while a foreign
   session runs]"*. The rail must not depend on ONE broadcast: `chat.run`/`chat.done`
   can be missed (a feed gap, a backgrounded tab, a PWA resume, a restart) and then
   the row showed idle for the whole turn. `/api/chat/live` is the server's own
   in-memory registry (`_ACTIVE_CHAT`) — the same truth `/api/sessions` reports — so
   reconcile against it while the tab is VISIBLE (a hidden tab is throttled anyway,
   and re-reads on becoming visible). One cheap request; never invents a run and
   never clears a turn this tab is itself streaming. */
async function reconcileRunning() {
  if (document.hidden) return;
  let active;
  try { active = ((await api("GET", "/api/chat/live")) || {}).active || []; }
  catch (e) { return; }
  const live = new Set(active);
  live.forEach(sid => { if (!runningSessions[sid]) setRunning(sid, true); });
  Object.keys(runningSessions).forEach(sid => {
    if (!live.has(sid) && !turnSSE[sid]) setRunning(sid, false);
  });
  _actSeed();
}
/* JAG-424 / 3ad88eb3e52e / EV-42: ONE composer button. Normally ↑ = send. While the ACTIVE
   session runs a turn it still SENDS when the box holds text (the queue/steer picker
   decides what happens to it) and becomes the red ■ when the box is empty. There is
   no second stop control: with a draft typed, Esc (caret in the composer) stops the
   turn — the operator saw the old left chip as a duplicate button. */
/* 2026-11-08 (operator): "during compactions the webui chat session shall show that
   the compaction is in progress running. sync with real compaction running".
   ONE wait is drawn, and only while the server really is compacting: a manual
   /api/context/compact request in flight, or a turn that starts OVER the auto-compact
   threshold — `over_threshold` from /api/context is the same condition
   `prepare_session_for_turn` uses. The provider call starting (`chat.phase`) and the
   first token (`chat.delta`), plus the compaction events, all close it. */
let _cbSince = 0, _cbTimer = null, _ctxOver = false;
function _cbPaint() {
  const el = $("compactBar"); if (!el || el.hidden) return;
  const s = Math.max(0, Math.round((Date.now() - _cbSince) / 1000));
  const txt = s < 60 ? (s + "s") : (Math.floor(s / 60) + "m" + (s % 60) + "s");
  const e = el.querySelector(".cb-el"); if (e) e.textContent = txt;
}
/* 22e1118435cf (IR-9): the SAME status bar (`#compactBar`, role=status + aria-live) carries
   every transient turn state, not only compaction — a cold-model LOAD is a bounded
   wait with the same anatomy (animated dot + label + elapsed). One bar, one painter,
   so the two states can never drift into two different lookalikes. */
function _statusBarShow(why) {
  const el = $("compactBar"); if (!el) return;
  _cbSince = Date.now();
  el.hidden = false;
  el.innerHTML = '<span class="cb-dot"></span><span>' + esc(why || "")
    + '</span><span class="cb-el"></span>';
  _cbPaint();
  if (!_cbTimer) _cbTimer = setInterval(_cbPaint, 1000);
  _actPaint();   // this state owns the strip while it is up: the activity line yields
}
function compactBarShow(sid, why) {
  if (sid && sid !== sessionId) return;   // another session's status is not on screen
  _statusBarShow(why || "compacting context");
}
function compactBarClear(sid) {
  if (sid && sid !== sessionId) return;
  const el = $("compactBar"); if (el) { el.hidden = true; el.innerHTML = ""; }
  if (_cbTimer) { clearInterval(_cbTimer); _cbTimer = null; }
  _cbSince = 0;
  _actPaint();   // the strip is free again: the activity line (if any) comes back
}
/* 2027-01-01 (operator, on the telegram session: a job.wait at 500+s with the
   chat showing ONLY the spinner + stop button): "sembra che il run sta andando
   ma e' fermo cosi', non sta facendo niente... e' il comando che sta andando
   e lui e' fermo? Non si capisce cosa sta facendo." The server KNEW the tool,
   the command and the elapsed seconds (/api/tools/running, the tool.progress
   heartbeat) — the chat surface rendered none of it for the OPEN session: the
   heartbeat went only into the (folded, scrolled-away) tool card, and a model
   wait rendered nothing at all. THE RULE: while the open session's turn runs,
   the chat answers "what are you doing RIGHT NOW and since when" in ONE slim
   line in the strip above the composer (#actBar — the #compactBar family, NOT
   a chat bubble and never inside the composer: the 2026-11-08 rejection was of
   a sentence inside the box; this is the status strip the operator accepted
   for compaction and model loading, extended to the whole turn by his
   2027-01-01 order). Phases: tool (its summary — the command for shell.exec),
   wait (job.wait / *.wait — WHAT job or peer, from the summary's identity),
   model (provider call in flight), reply/thinking (deltas streaming), work
   (between provider reply and next step), parked (drained by a restart).
   The line is fed by the turn's own event stream (08-slash-send) and SEEDED
   from /api/tools/running when a session is opened or reconciled — the
   registry's `started` anchors the ticker, which is a local 1s repaint like
   _cbPaint: no new polling. A phase with NO progress event for
   ACT_STUCK_SECS (3 missed 30s heartbeats) turns the line into its no-progress
   form — "no progress for Xm — last activity: ..." — it reports the ABSENCE
   of progress, never a death verdict: a slow provider call is a legitimate
   no-progress phase and reads exactly as what it is. */
const ACT_STUCK_SECS = 90;
let _act = null;        // {sid, phase, label, since, lastProg, parked}
let _actTimer = null;

function _actFmt(s) {
  s = Math.max(0, Math.round(s));
  return s < 60 ? (s + "s") : (Math.floor(s / 60) + "m" + (s % 60) + "s");
}
/* Mirror of toolrun.summary_of (same keys, same order, same 200-char bound):
   the two must never drift — the pin holds them to the same fixtures. */
function _actSummary(tool, args) {
  try {
    if (args && typeof args === "object") {
      for (const k of ["command", "path", "query", "url", "name", "action",
                       "job", "job_id", "session"]) {
        const v = args[k];
        if (typeof v === "string" && v.trim())
          return tool + ": " + v.split(/\s+/).join(" ").slice(0, 200);
      }
    }
  } catch (e) {}
  return String(tool);
}
function _actIsWait(tool) { return tool === "job.wait" || /\.wait$/.test(tool || ""); }
function _actWaitLabel(summary, tool) {
  const m = /:\s*(.+)$/.exec(summary || "");
  const what = m ? m[1] : (summary || tool);
  return "waiting for " + (tool === "job.wait" ? "job " : "") + what;
}
function _actIsStuck(st, now) {
  return st.phase !== "parked" && (now - st.lastProg) / 1000 >= ACT_STUCK_SECS;
}
function _actText(st, now) {
  const el = _actFmt((now - st.since) / 1000);
  if (_actIsStuck(st, now))
    return "\u26a0 no progress for " + _actFmt((now - st.lastProg) / 1000)
      + " \u2014 last activity: " + st.label + " \u00b7 " + el;
  return st.label + " \u00b7 " + el;
}
function _actTick() {
  if (_act && !_actTimer) _actTimer = setInterval(_actPaint, 1000);
  if (!_act && _actTimer) { clearInterval(_actTimer); _actTimer = null; }
}
function _actPaint() {
  const el = $("actBar"); if (!el) return;
  if (!_act) { el.hidden = true; _actTick(); return; }
  const cb = $("compactBar");
  // Another session's state is not on screen; #compactBar (compaction / model
  // load) owns the strip while it is visible — the line yields, and comes
  // back via compactBarClear the moment that state clears.
  if (_act.sid !== sessionId || (cb && !cb.hidden)) { el.hidden = true; return; }
  if (!el.firstChild)
    el.innerHTML = '<span class="cb-dot"></span><span class="act-tx"></span>';
  el.hidden = false;
  const now = Date.now();
  el.classList.toggle("stuck", _actIsStuck(_act, now));
  el.classList.toggle("parked", _act.phase === "parked");
  const tx = el.querySelector(".act-tx");
  if (tx) tx.textContent = _actText(_act, now);
}
/* A phase observation from the turn's event stream. `since` (ms epoch)
   re-anchors the phase clock — the tool.progress heartbeat passes
   now - elapsed_s*1000, the registry's own measure. A repeated observation
   of the SAME phase+label keeps the original anchor; only the seed passes
   prog=false (a correction is not progress). */
function _actSet(sid, phase, label, since, prog) {
  if (!sid || sid !== sessionId) return;
  const now = Date.now();
  const same = !!(_act && _act.sid === sid && _act.phase === phase && _act.label === label);
  _act = { sid, phase, label,
           since: same ? _act.since : (since || now),
           lastProg: (same && prog === false) ? _act.lastProg : now,
           parked: phase === "parked" };
  _actTick(); _actPaint();
}
function _actProgress(sid) {
  if (!_act || _act.sid !== sid) return;
  _act.lastProg = Date.now();
  _actPaint();
}
/* The provider replied (chat.phase idle): the harness is between the reply
   and the next visible step — a brief "working", replaced within the step
   by the tool.call / delta that follows. */
function _actIdle(sid) {
  if (_act && _act.sid === sid && _act.phase === "model")
    _actSet(sid, "work", "working");
  else _actProgress(sid);
}
/* Turn end. A PARKED line survives the end signals on purpose: the drain
   that parked the turn also ends its stream, and "parked — resumes when the
   service returns" is the truth the operator must keep seeing until the
   turn really resumes (the next chat.run replaces it) or he switches
   session (the seed resolves it). force=true is for chat.final/chat.error:
   the turn CONCLUDED, parked or not. */
function _actClear(sid, force) {
  if (!_act || _act.sid !== sid) return;
  if (_act.parked && !force) return;
  _act = null;
  _actTick(); _actPaint();
}
/* Seed/correct the line from the server registry — on session open
   (attachIfRunning), on the running-state reconcile, on stream re-attach.
   The registry is the truth a tab that never saw the tool.call (reload,
   another tab, a foreign turn) can still read: tool + summary + started.
   A state the live stream is actively feeding is never overridden. */
async function _actSeed() {
  const sid = sessionId; if (!sid) return;
  if (_act && _act.sid === sid && !_act.parked
      && (Date.now() - _act.lastProg) < ACT_STUCK_SECS * 1000) return;
  let tools = [];
  try { tools = ((await api("GET", "/api/tools/running")) || {}).running || []; }
  catch (e) { return; }
  if (sid !== sessionId) return;   // switched while fetching
  const t = tools.find(x => x.session === sid);
  if (t) {
    const since = t.started ? Math.round(t.started * 1000)
                            : (Date.now() - (t.seconds || 0) * 1000);
    const sum = t.command || t.tool;
    _actSet(sid, _actIsWait(t.tool) ? "wait" : "tool",
            _actIsWait(t.tool) ? _actWaitLabel(sum, t.tool) : sum, since, false);
  } else if (runningSessions[sid]) {
    if (!_act || _act.sid !== sid) _actSet(sid, "model", "waiting for the model");
  } else if (_act && _act.sid === sid && !_act.parked) {
    _actClear(sid, true);
  }
}

/* 2026-12-08 (operator: *"i send message in msg box while compacting and it disappeared"*):
   a COMPACTION makes the session busy, but it is NOT a turn — there is no `turnSSE`
   handle for it, so `send()` used to take the normal path: it cleared the box and
   opened a real turn on a session the compaction was about to rewrite, and what the
   operator had typed was destroyed. The state lives BESIDE the turn state it belongs
   with, and it is a COUNTER: two compactions can overlap (an auto one starting while a
   manual one runs) and a boolean would be cleared by the first to finish. */
let compactionBusy = {};   // sessionId -> count of compactions in flight
function compactionBegin(sid) {
  const s = sid || sessionId;
  if (!s) return;
  compactionBusy[s] = (compactionBusy[s] || 0) + 1;
  refreshSendBtn();
}
/* The ONE door a finished compaction leaves through, and the point where "first the
   compaction, THEN the message" happens: it also DRAINS this session's queue.
   It tolerates an end with no matching begin (clamped at zero) on purpose: a compaction
   started ANOTHER way — the Telegram channel, the `compact` tool, a job — reaches this
   page only through the feed event below, so no counter was ever set for it here, and
   its queue must still drain. */
function compactionEnd(sid) {
  const s = sid || sessionId;
  if (!s) return;
  const n = Math.max(0, (compactionBusy[s] || 0) - 1);
  if (n > 0) compactionBusy[s] = n; else delete compactionBusy[s];
  refreshSendBtn();
  if (!compactionBusy[s]) flushQueue(s);
}
function compactionActive(sid) { return !!compactionBusy[sid || sessionId]; }
function composerBusy() { return !!(sessionId && runningSessions[sessionId]); }
function composerDraft() {
  const el = $("inp");
  return el ? String(el.value || "").trim() : "";
}
function sendOrStop() { if (composerBusy() && !composerDraft()) stopRun(); else send(); }
/* 2026-12-20: sessions whose stop was requested but is not yet effective
   (see `_watchStopSettled` near stopRun). Declared here, above every painter
   that reads it, so no call path can meet it uninitialised. */
const _stopPending = {};
function refreshSendBtn() {
  const b = $("sendBtn"); if (!b) return;
  const busy = composerBusy();
  const draftText = composerDraft();
  const draft = !!draftText;
  b.disabled = _attachmentPending(sessionId) && !busy;
  // JAG-463: while a turn runs a green dot shows when the composer queue is
  // non-empty (something waits to be sent).
  const qn = sessionId ? _q(sessionId).length : 0;
  b.classList.toggle("stop", busy && !draft);
  b.classList.toggle("hasqueue", qn > 0);
  b.textContent = (busy && !draft) ? "■" : "↑";
  const mode = (localStorage.getItem("sf_qmode") || "queue");
  // 2026-11-21 (operator asked): what does a COMMAND do while a turn runs? A `/…`
  // is never STEERED (a running turn resolves no leading `/` — the send path always
  // queues it for the next turn), so the steer wording would lie. A pure UI command
  // (`/status`) has already RUN by now and is not in the box.
  const isCmd = draftText.startsWith("/");
  b.title = busy
    ? (draft
        ? (isCmd
            ? "this command waits for the next turn — a /command is never steered (Enter) · Esc stops the turn"
            : (mode === "steer"
                ? "steer into the running turn — applied at the next step, no interruption (Enter) · Esc stops the turn"
                : "queue this prompt — sent when the turn ends (Enter) · Esc stops the turn"))
        : ("stop agent / chat (■) · "
           + (qn ? qn + " queued — Enter adds another" : "type to queue or steer")))
    : "send (Enter — Shift+Enter for a newline)";
  b.setAttribute("aria-label", (busy && !draft) ? "stop" : "send");
  // 2026-12-20: a stop that was REQUESTED but is not yet EFFECTIVE paints as
  // pending — the abort is cooperative and can take ~20s to unwind a turn,
  // and a button that looks dead gets pressed again (or reported broken).
  // `_watchStopSettled` clears the flag when the server itself reports the
  // session idle in /api/chat/live; until then this paint wins.
  const stopping = !!_stopPending[sessionId];
  b.classList.toggle("stopping", stopping);
  if (stopping) {
    b.disabled = true;
    b.textContent = "…";
    b.title = "stop requested — waiting for the turn to end…";
    b.setAttribute("aria-label", "stopping");
  }
}
/* JAG-218: a turn that finished while you were NOT looking at that session gets
   a bell marker on its rail row + a toast, so a background job that completes is
   never missed. Cleared as soon as you open that session. */
function markDone(sid) {
  if (!sid) return;
  doneSessions[sid] = true;
  document.querySelectorAll('.sess[data-sid="' + sid + '"]').forEach(
    row => row.classList.add("done"));
  _saveUnread();   // JAG-479: the "unread" set outlives this page load
  renderRuns();
  showDoneToast(sid);
}
function clearDone(sid) {
  if (!sid) return;
  delete doneSessions[sid];
  document.querySelectorAll('.sess[data-sid="' + sid + '"]').forEach(
    row => row.classList.remove("done"));
  _saveUnread();   // JAG-479
  updateDoneTitle();
  renderRuns();
}
function updateDoneTitle() {
  const n = Object.keys(doneSessions).length;
  const base = "Longrun";
  document.title = n ? "(" + n + ") 🔔 " + base : base;
}
function showDoneToast(sid) {
  const row = document.querySelector('.sess[data-sid="' + sid + '"] .t');
  const name = row ? row.textContent : sid;
  let t = document.getElementById("doneToast");
  if (!t) {
    t = document.createElement("div");
    t.id = "doneToast";
    t.className = "done-toast";
    t.setAttribute("role", "status");
    document.body.appendChild(t);
  }
  t.innerHTML = '<span class="rb-pip" aria-hidden="true"></span> <b>' + esc(name || "session") +
    "</b> finished — click to open";
  t.hidden = false;
  t.onclick = () => { selectSession({ id: sid }); t.hidden = true; };
  clearTimeout(t._h);
  t._h = setTimeout(() => { t.hidden = true; }, 8000);
  updateDoneTitle();
}
/* JAG-479: the Sessions rail makes the two REAL signals countable and navigable.
   `runningSessions` and `doneSessions` are the live maps the rail already keeps —
   the bar mirrors their SIZE, the panel LISTS them (one hyperlink per session, so a
   click jumps straight to that chat and clears its bell). Nothing here is invented:
   the running set comes from the server flag / `chat.run`, the unread set from
   `chat.done` on a session this browser was not showing. */
function _runsData() {
  const list = _sessList || [];
  const byId = {}; list.forEach(s => { byId[s.id] = s; });
  const running = list.filter(s => runningSessions[s.id]);
  const unread = Object.keys(doneSessions)
    .filter(id => id !== sessionId && !runningSessions[id])
    .map(id => byId[id] || { id: id, title: _sessTitle[id] || id });
  return { running: running, unread: unread };
}
function renderRuns() {
  const bar = $("runsBar"); if (!bar) return;
  const d = _runsData();
  bar.classList.toggle("has-run", d.running.length > 0);
  bar.classList.toggle("has-done", d.unread.length > 0);
  $("runsBarRun").textContent = d.running.length;
  $("runsBarDone").textContent = d.unread.length;
  // axe (2026-11-07): the accessible name must CONTAIN the visible text, or a
  // speech-input user saying what they read ("0 run") cannot reach the control.
  bar.setAttribute("aria-label", d.running.length + " run · " + d.unread.length
                   + " done — agents in flight, sessions that finished while you were elsewhere");
  // 2026-12-03: the reset is the HEAD control, so it must follow the count: visible and
  // named only while something is unread (it used to be appended at the end of the body,
  // out of reach once the list scrolled).
  const mk = $("runsMarkAll");
  if (mk) {
    mk.hidden = d.unread.length === 0;
    mk.textContent = "mark all read";
    const lbl = "mark all " + d.unread.length + " finished session"
      + (d.unread.length === 1 ? "" : "s") + " as read";
    mk.setAttribute("aria-label", lbl);
    mk.title = lbl;
  }
  _renderRunsBody(d.running, d.unread);
}
function _runsRow(s, kind) {
  const a = document.createElement("a");
  a.className = "rp-row " + kind;
  a.href = "#session-" + s.id;          // a real hyperlink to the chat
  a.dataset.sid = s.id;
  a.title = (s.title || s.id) + " — open this chat";
  // 2026-11-16 (operator): the row names the AGENT, not the model it runs on.
  // "A54 · Head of Longrun Testing" is the same identity the rail's chip shows;
  // the model stays on the tooltip, where it does not compete with the name.
  const ag = (_agents && _agents[s.id]) || {};
  const _axid = ag.id || (_agentNum(s) ? ("A" + _agentNum(s)) : "");
  const _axnm = (ag.name && ag.name !== s.title) ? (" · " + ag.name) : "";
  const ax = _axid + _axnm;
  const meta = [ax, s.age,
                (s.messages ? s.messages + " msg" : "")].filter(Boolean).join(" · ");
  if (ax) a.title = (s.title || ag.name || s.id) + " — " + ax + " — open this chat";
  if (_sessModel[s.id]) a.title += " (model: " + _sessModel[s.id] + ")";
  a.innerHTML = `<span class="rp-ic" aria-hidden="true"></span>`
    + `<span class="rp-t">${esc(s.title || s.id)}</span>`
    + `<span class="rp-m">${esc(meta)}</span>`;
  a.onclick = e => {
    e.preventDefault();
    selectSession({ id: s.id });
    closeRunsPanel();
    // 2026-11-16 (operator): a row here must do the SAME work as the rail's 🎯 —
    // reveal that chat in the sessions panel, expand its group and centre it.
    // One gesture, so it calls the existing door instead of copying it.
    revealActiveSession();
  };
  // 2026-11-16: right-click is the same session ⋮ the rail row has, at the pointer.
  a.oncontextmenu = e => {
    e.preventDefault();
    openSessMenu(a, s, ag, e);
  };
  return a;
}
function _renderRunsBody(running, unread) {
  const body = $("runsPanelBody"); if (!body || $("runsPanel").hidden) return;
  body.innerHTML = "";
  const section = (label, items, kind, empty) => {
    const h = document.createElement("div"); h.className = "rp-sec"; h.textContent = label;
    body.appendChild(h);
    if (!items.length) {
      const e = document.createElement("div"); e.className = "rp-empty"; e.textContent = empty;
      body.appendChild(e); return;
    }
    items.forEach(s => body.appendChild(_runsRow(s, kind)));
  };
  // 2026-11-01: text labels only. The two section headers carried ⚡ and a bell emoji,
  // and the row carried the same bell again — three colour glyphs for two words.
  section("running (" + running.length + ")", running, "run", "no agent running");
  section("finished — unread (" + unread.length + ")", unread, "done", "nothing unread");
  // 2026-12-03: no reset button here — it lives in the panel HEAD (`#runsMarkAll`), the
  // one place that is visible whatever the count. The body holds rows only.
}
function _placeRunsPanel() {
  const p = $("runsPanel"), bar = $("runsBar");
  if (!p || !bar || p.hidden) return;
  // 2026-11-22: the panel is movable now. A place the operator dragged it to wins
  // over the bar anchor; only a panel that was never moved follows `runsBar`.
  let g = null;
  try { g = JSON.parse(localStorage.getItem("sf_win_runs") || "null"); } catch (_) {}
  if (g && isFinite(g.x) && isFinite(g.y)) {
    if (isFinite(g.w) && g.w > 120) p.style.width = Math.round(g.w) + "px";
    _winRestore(p, "sf_win_runs");
    return;
  }
  const r = bar.getBoundingClientRect();
  // 2027-01-01: the rect is in VISUAL px while `left`/`top` are layout px
  // inside the zoomed tree — divide by the page zoom (the `645eef0` trap that
  // `dragify` and `_winRestore` already guard) and clamp into the layout
  // viewport, so the panel — and its close button — can never land off the
  // edge at any zoom.
  let z = 1; try { z = _dpZoom(); } catch (_) { z = 1; }
  const w = Math.max(250, Math.min(420, r.width / z));
  const vw = window.innerWidth / z, vh = window.innerHeight / z;
  p.style.width = Math.round(w) + "px";
  p.style.left = Math.max(8, Math.min(r.left / z, Math.max(8, vw - w - 8))) + "px";
  p.style.top = Math.max(8, Math.min((r.bottom + 6) / z, Math.max(8, vh - 80))) + "px";
}
function openRunsPanel() {
  const p = $("runsPanel"), bar = $("runsBar");
  if (!p) return;
  p.hidden = false;
  if (bar) bar.setAttribute("aria-expanded", "true");
  renderRuns();
  _placeRunsPanel();
  try { p.focus(); } catch (e) {}
}
function closeRunsPanel() {
  const p = $("runsPanel"), bar = $("runsBar");
  if (!p) return;
  p.hidden = true;
  if (bar) bar.setAttribute("aria-expanded", "false");
}
function toggleRunsPanel() {
  const p = $("runsPanel");
  if (p && !p.hidden) closeRunsPanel(); else openRunsPanel();
}
/* JAG-479: the panel is a popover — it must never outlive the state it shows. It
   closes on Escape, on any click outside it, and it re-anchors when the rail is
   resized or the window scrolls behind it. */
function _wireRunsPanel() {
  const bar = $("runsBar"), p = $("runsPanel");
  if (!bar || !p) return;
  bar.onclick = e => { e.stopPropagation(); toggleRunsPanel(); };
  const x = $("runsPanelClose"); if (x) x.onclick = e => { e.stopPropagation(); closeRunsPanel(); };
  // 2026-12-03: the head's "mark all read" clears every unread marker (the same
  // `clearDone` the rows use), then repaints so the button hides itself.
  const mk = $("runsMarkAll");
  if (mk) mk.onclick = e => {
    e.stopPropagation();
    Object.keys(doneSessions).forEach(clearDone);
    renderRuns();
  };
  p.addEventListener("click", e => e.stopPropagation());
  // Capture phase, so a click ANYWHERE else closes the popover — but the bar and the
  // panel itself are "inside": opening the panel must not close it again.
  document.addEventListener("click", e => {
    if (p.hidden || p.contains(e.target) || bar.contains(e.target)) return;
    closeRunsPanel();
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !p.hidden) { closeRunsPanel(); bar.focus(); }
  });
  window.addEventListener("resize", _placeRunsPanel);
  if (window.ResizeObserver) {
    try { new ResizeObserver(_placeRunsPanel).observe(bar); } catch (e) {}
  }
  renderRuns();
}
/* JAG-181: after a page refresh or a session switch the browser loses the SSE
   channel of a chat turn that is STILL running server-side (the worker is not
   tied to the request). This re-attaches to it: the stream replays the turn's
   chat.delta text and then resumes live until `done`, so a reload no longer looks
   like an interrupted run. It renders ONLY the streaming text — tool cards / todo
   tree / injects are rebuilt by loadHistory, so replaying them would duplicate. */
/* RH-10 (2026-11-03): a re-attach with NO resume id replays the WHOLE turn
   (`chat_attach_gen`: `last = since or info.ev0`), and when the log already shows
   that turn the operator sees it twice — two identical chain-of-thought blocks,
   a doubled `🎲 best-of-N` notice. The id of the last frame the LOG already
   rendered is kept per session, and it is used only while the log was not rebuilt
   since (`_historySeq`): a rebuild paints the durable transcript, so a full replay
   is then the correct thing and the remembered id must be ignored. */
const _lastFrame = {};
function _resumeIdFor(sid) {
  const r = _lastFrame[sid];
  return (r && r.gen === _historySeq) ? r.id : "";
}
function attachTurn(sid, since) {
  if (!sid || turnSSE[sid]) return;
  // f961feac94bf: a re-followed turn is a CHANNEL on the page's feed, not a socket. The
  // turn's own past is replayed from the durable log (below), then followed live.
  let es = _turnChannel(sid, "");
  es._lrSid = sid;   // RH-10: the frame-id memory is keyed by the session
  turnSSE[sid] = es; setRunning(sid, true);
  const live = () => sessionId === sid;
  let _ended = false;
  const end = (reload) => {
    if (_ended) return;
    _ended = true;
    try { es.close(); } catch (e) {}
    if (turnSSE[sid] === es) { delete turnSSE[sid]; _streamedDone[sid] = true; }
    setRunning(sid, false);
    if (live() && reload) {
      endStream();
      $("log").innerHTML = ""; _resetChatTree();
      loadHistory(); loadPlan(); loadGraph(); loadCtx(); refreshEdits(); linkifyAll(); loadDocBar();
      // JAG-431r4b: drain the queue when an ATTACHED (re-followed) turn finishes.
      // Without this, a message queued while following a re-attached turn sat in the
      // bar forever (flushQueue only ran in send()'s own end()).
      flushQueue();
    }
  };
  // JAG-431r8: the re-attached stream now renders the SAME event set as a turn
  // started in this tab (tools, harness injects, todo nodes) — not just chat.delta.
  // On `done` the tree is rebuilt from the durable transcript (clear first), so the
  // live-rendered cards are replaced, never duplicated.
  _bindRenderStream(es, live);
  es.addEventListener("done", () => end(true));
  _resumeTurnFromFeed(sid, since).catch(() => {
    if (_ended) return;
    try { es.close(); } catch (e) {}
    if (turnSSE[sid] === es) delete turnSSE[sid];
    // a server that predates the shared-feed resume: keep the historical endpoint
    es = new EventSource("/api/chat/attach?session=" + encodeURIComponent(sid) +
      (since ? "&since=" + encodeURIComponent(since) : "") +
      (authQS() ? "&" + authQS() : ""));
    es._lrSid = sid; turnSSE[sid] = es; setRunning(sid, true);
    _bindRenderStream(es, live);
    es.addEventListener("done", () => end(true));
    es.addEventListener("error", () => { end(false); setTimeout(() => attachIfRunning(sid), 1500); });
  });
}
/* f961feac94bf: paint the turn's ALREADY-PRODUCED events from `/api/feed/replay` (bounded
   pages, filtered to this session), buffering anything that arrives live meanwhile
   so the transcript stays in id order. Throws when the server cannot name the turn's
   start — the caller then falls back to the historical attach endpoint. */
async function _resumeTurnFromFeed(sid, since) {
  const out = await api("GET", "/api/chat/live");
  const info = ((out && out.turns) || {})[sid] || {};
  // 2026-12-26: adopt the running turn's ORIGIN before replaying it, so the replayed
  // "Worked for" header shows the WHOLE-turn total (continuous across the restart),
  // not a clock restarting at the replay instant.
  _setTurnOrigin(sid, info.started_ts);
  const after = Number(since || 0) || Number(info.ev0 || 0) || 0;
  if (!after) throw new Error("no resume point");
  const ch = _turnChannels.get(sid);
  if (!ch || ch._lrClosed) return;
  ch._lrTurn = info.turn_id || ch._lrTurn || "";
  ch._lrReplaying = true;
  let cursor = after, guard = 0;
  try {
    while (!ch._lrClosed && guard++ < 50) {
      const page = await api("GET", "/api/feed/replay?after=" + cursor + "&limit=200");
      if (page && page.error) throw new Error(page.error);
      if (!page || !Array.isArray(page.events)) break;
      page.events.forEach(ev => {
        if (!ev || ev.session !== sid) return;
        _dispatchTurnEvent(ev.kind, ev, ev.id);
      });
      cursor = page.next || cursor;
      if (!page.has_more) break;
    }
  } finally {
    ch._flushReplay();
  }
}
async function attachIfRunning(sid, since) {
  _actSeed();   // 2027-01-01: the activity line reads the registry even when a stream is already attached
  if (!sid || turnSSE[sid]) return;
  try {
    const out = await api("GET", "/api/chat/live");
    // RH-10: resume where the log stopped instead of replaying the whole turn.
    if ((out.active || []).includes(sid)) attachTurn(sid, since || _resumeIdFor(sid));
    // 2026-11-21: the server says IDLE — a message queued while this page believed a
    // turn was live (a stale handle) must not sit here for ever: flush it now.
    else flushQueue(sid);
  } catch (e) {}
}
/* A tab can believe a turn is still running long after the server stopped: a
   service restart (or a proxy that keeps the socket half-open) closes the SSE
   WITHOUT firing `error`, so the composer sits in Stop mode forever and the
   operator reads it as "the LLM is stuck". The server is the owner of that fact,
   so the tab reconciles against `GET /api/chat/live`:
     - the server still runs the turn -> re-attach the stream;
     - it does not                  -> clear the busy state and SAY so.
   Returns true when it re-attached, false when there was nothing to do. */
async function reconcileTurn(sid, force) {
  if (!sid) return false;
  // 2026-11-01: a handle is NOT liveness. This used to be
  // `if (!sid || turnSSE[sid]) return false;` — a stream whose peer vanished
  // silently (no FIN → no `error`) then satisfied "a live stream is authoritative"
  // forever: the turn kept running server-side, the chat painted nothing, and only
  // a manual rebuild showed the result. A handle that is CLOSED, or that has seen
  // no `heartbeat` for SILENT_MS, is dropped here and the normal ask-the-server
  // path below takes over (it re-attaches and replays, so nothing is lost).
  const SILENT_MS = 20000;
  const es0 = turnSSE[sid];
  let resumeId = "";
  if (es0) {
    const silent = typeof es0._lrSeen === "number" && (Date.now() - es0._lrSeen) > SILENT_MS;
    if (es0.readyState !== 2 && !silent) return false;   // healthy -> authoritative
    resumeId = es0._lrId || "";                          // resume from the last frame
    try { es0.close(); } catch (e) {}
    delete turnSSE[sid];
  }
  if (!force && !runningSessions[sid]) return false;
  let active = null;
  try {
    const out = await api("GET", "/api/chat/live");
    active = out.active || [];
  } catch (e) { return false; }                // offline: never guess, keep waiting
  if (active.indexOf(sid) >= 0) { attachTurn(sid, resumeId); return true; }
  setRunning(sid, false);
  if (sid === sessionId) {
    endStream();
    who("ai", "⚠ this turn is no longer running on the server — the connection was lost. Send again when ready.");
  }
  // 2026-12-13 (operator: a message queued behind a phantom turn "remains unsent even
  // if i stop the llm"): the server just said this session is IDLE, so any message
  // waiting behind the turn it is no longer running must go now. Without this the
  // watchdog confirmed the turn was over but left the strip stuck for ever.
  flushQueue(sid);
  return false;
}
/* A stream that closed WITHOUT a terminal frame: drop the dead handle first (a
   live handle makes the reconciliation trust a socket nobody is writing to),
   then let the server say whether the turn survived. */
function settleLostStream(sid, es) {
  try { es.close(); } catch (e) {}
  if (sid && turnSSE[sid] === es) delete turnSSE[sid];
  reconcileTurn(sid, true).catch(() => {});
}
/* The watchdog: only while the tab actually believes something is busy. */
function reconcileAllTurns() {
  const ids = Object.keys(runningSessions || {});
  ids.forEach(id => { reconcileTurn(id).catch(() => {}); });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) reconcileAllTurns(); });
window.addEventListener("focus", reconcileAllTurns);
setInterval(reconcileAllTurns, 8000);
/* 2026-12-13 (operator: "message remain unsent even if i stop the llm — the stop
   shall send the queued message, I am stopping the CURRENT TURN ONLY"). Stop relied
   ENTIRELY on the aborted turn's `done` to drain the queue. When the page held a
   STALE handle for a turn the server had ALREADY ended (`turnSSE[sid]` set, nothing
   running), the abort found nothing (`chat.abort … terminal:false` in the log), no
   `done` ever fired, and a message queued behind that phantom sat in the strip for
   ever — the operator's exact report. Settle the stopped session against the server:
   still running -> follow it (its own `done` drains the queue); idle -> drop the
   stale handle and drain THIS session's queue now. */
async function _settleStoppedTurn(sid) {
  if (!sid) return;
  let active;
  try { active = (((await api("GET", "/api/chat/live")) || {}).active) || []; }
  catch (e) { return; }              // offline: never guess, keep waiting
  if (active.indexOf(sid) >= 0) {    // the abort is unwinding a real turn
    if (!turnSSE[sid]) attachTurn(sid, _resumeIdFor(sid));
    return;
  }
  const es = turnSSE[sid];           // server says idle: the local handle is a phantom
  if (es) { try { es.close(); } catch (e) {} delete turnSSE[sid]; }
  setRunning(sid, false);
  if (sid === sessionId) endStream();
  flushQueue(sid);
}
/* 2026-12-20: Stop was fire-and-forget — the abort is cooperative (honoured
   at the next step boundary; measured ~20s while a model call is in flight),
   so the button looked dead and the operator pressed it again, or concluded
   Stop was broken. The button now carries a PENDING state from the press
   until the SERVER reports the session idle in /api/chat/live: the feedback
   ends when the fact does, not when the request was sent. */
async function _watchStopSettled(sid) {
  for (let i = 0; i < 50; i++) {
    await new Promise(r => setTimeout(r, 1200));
    if (!_stopPending[sid]) return;          // superseded / already settled
    let active = null;
    try { active = (((await api("GET", "/api/chat/live")) || {}).active) || []; }
    catch (e) { continue; }                  // offline: keep waiting, never guess
    if (active.indexOf(sid) < 0) break;      // the server says the turn is over
  }
  delete _stopPending[sid];
  if (sid === sessionId) refreshSendBtn();
}
function stopRun() {
  // JAG-168/271: a chat turn is stopped SERVER-side; the live EventSource stays open so
  // the interruption is rendered, never lost.
  // JAG-431q: with agents running in parallel, aborting one session left the others
  // decoding, and on a single-slot local router the GPU stayed busy: "Stop" looked like
  // a no-op. The server can fan `all` out over its ACTIVE-turn registry.
  // 2026-12-05 (operator: "architect si è interrotto bruscamente … non deve fermarsi"):
  // sending `all` on EVERY press made this button a guillotine — a Stop meant for the
  // session on screen ALSO killed turns in other sessions (measured: `chat.abort
  // {session:null, all:2}` at 00:18:32 ended the architect turn while it was still
  // editing files, and the operator had to prod it to continue). Stop now targets the
  // session on screen; it escalates to `all` ONLY when that session is not running
  // (nothing on screen to stop), so the GPU is still freed and no turn the operator did
  // not point at can die.
  const ids = Object.keys(runningSessions || {});
  const onScreen = composerBusy();
  if (onScreen) api("POST", "/api/chat/abort", { session: sessionId }).catch(() => {});
  else api("POST", "/api/chat/abort", { all: true }).catch(() => {});
  // 2026-12-20: pending feedback for the scoped stop — the abort above is
  // cooperative and can take ~20s to unwind a turn, so the button stays
  // pending until the server reports this session idle (_watchStopSettled).
  if (onScreen) {
    _stopPending[sessionId] = true; refreshSendBtn();
    _watchStopSettled(sessionId).catch(() => {});
  }
  who("ai", (onScreen || ids.length < 2)
            ? "⏹ stop requested…"
            : ("⏹ stop requested — " + ids.length + " running turn(s)"));
  // 2026-12-13: never rely on the aborted turn's `done` alone — a phantom handle (a
  // turn the server already ended) made Stop a no-op and stranded the queue. Settle
  // against the server and drain this session's queue when it is idle.
  _settleStoppedTurn(sessionId).catch(() => {});
}
/* JAG-431o: the ⚡ "run agent" UI is REMOVED. It drove the legacy /api/agent/run loop
   (a separate, older agent loop with NO todo enforcement and a graph keyed by the RUN
   id, so its todos never showed in the session Plan panel). The normal chat turn
   already does everything it did, better: inline tools + model-authored todos + the
   keepgoing/JAG-402 close-todo enforcement. The /api/agent/run ENDPOINT stays (it is a
   documented headless entry point for the CLI, the MCP bridge and the benchmarks), it
   is simply no longer a chat-menu action. */

/* ---- feed ---- */
let _feedN = 0;   // JAG-403g: feed events seen (drives the Feed tab summary)
/* f961feac94bf: ONE EventSource per page. A turn is a CHANNEL on the shared feed, not a
   connection: the browser keeps one SSE socket per origin, so N parallel agents can
   no longer exhaust Chrome's six-per-origin HTTP/1 budget — which is what froze the
   WebUI (status requests queued behind idle chat streams) with many sessions running.
   The channel speaks the small slice of the EventSource API the renderers use
   (`addEventListener` + `close`), so `_bindRenderStream` is untouched. */
const _turnChannels = new Map();        // session id -> channel
const _pendingTurnChannels = new Set(); // a turn whose session the server has not named yet
function _turnChannel(sid, turnId) {
  if (sid && _turnChannels.has(sid)) {
    const old = _turnChannels.get(sid);
    if (turnId) old._lrTurn = turnId;
    return old;
  }
  const handlers = Object.create(null);
  const chan = {
    _lrSid: sid || "", _lrTurn: turnId || "", _lrSeen: Date.now(),
    _lrClosed: false, _lrDone: false, _lrDoneT: 0, _lrReplaying: false, _lrBuf: [],
    // 2026-12-12 (operator: "why made two identical edits? you are duplicating
    // every command"): the SAME tool frame reaches this channel TWICE — once from
    // the per-turn stream in 08-slash-send and once through the page's ONE feed
    // (`_TURN_FEED_KINDS` -> `_dispatchTurnEvent` -> `_emit`). Both land on the
    // same handlers, so `toolCard` painted every command, edit and observation a
    // second time. The frame's own id is the identity: once delivered, a repeat is
    // the same event and must be dropped. A frame with no id is still delivered
    // (an id-less producer has no identity to compare, and dropping it would lose
    // the event entirely).
    _lrSeenIds: Object.create(null),
    addEventListener(kind, fn) { (handlers[kind] = handlers[kind] || []).push(fn); },
    close() {
      chan._lrClosed = true;
      if (chan._lrDoneT) { clearTimeout(chan._lrDoneT); chan._lrDoneT = 0; }
      if (sid && _turnChannels.get(sid) === chan) _turnChannels.delete(sid);
      _pendingTurnChannels.delete(chan);
    },
    _emit(kind, data, id) {
      if (chan._lrClosed) return;
      const ev = { data: JSON.stringify(data || {}), lastEventId: id ? String(id) : "" };
      if (chan._lrReplaying) { chan._lrBuf.push({ kind, data, id: Number(id) || 0 }); return; }
      // ONE event, ONE delivery. The id is the frame's identity across BOTH paths
      // (the per-turn stream and the page feed), so a repeated id is the same event
      // arriving twice and is dropped here — the single place every consumer passes
      // through. Id-less frames are never deduped.
      // 2026-12-13: the key is kind + id, not id alone. A terminal frame is
      // PROJECTED into a second kind (`chat.stream.end` -> `done`, same id) and an
      // id-only key dropped the projection — the turn never left run mode on the
      // feed path (f961feac94bf: 0 `done` for `chat.done` + `chat.stream.end`).
      // A repeat is the same KIND with the same id; a projection is a new kind.
      const fid = id ? (kind + ":" + String(id)) : "";
      if (fid) {
        if (chan._lrSeenIds[fid]) return;
        chan._lrSeenIds[fid] = 1;
      }
      chan._lrSeen = Date.now();
      (handlers[kind] || []).forEach(fn => { try { fn(ev); } catch (e) {} });
    },
    /* a resume renders the turn's PAST from the durable log; events that arrived
       while those pages were being read are replayed in id order, never twice. */
    _flushReplay() {
      chan._lrReplaying = false;
      const buf = chan._lrBuf.slice().sort((a, b) => a.id - b.id);
      chan._lrBuf = [];
      buf.forEach(x => chan._emit(x.kind, x.data, x.id));
    }
  };
  if (sid) _turnChannels.set(sid, chan); else _pendingTurnChannels.add(chan);
  return chan;
}
function _adoptTurnChannel(chan, sid) {
  if (!chan || !sid) return;
  _pendingTurnChannels.delete(chan);
  chan._lrSid = sid;
  _turnChannels.set(sid, chan);
  // frames that arrived BEFORE the start request named the session: deliver only
  // the ones that belong to it, in arrival (= durable id) order.
  const held = chan._lrPending || [];
  chan._lrPending = [];
  held.forEach(x => { if (x.data && x.data.session === sid) chan._emit(x.kind, x.data, x.id); });
}
function _dispatchTurnEvent(kind, d, id) {
  const sid = d && d.session;
  if (!sid) return;
  const chan = _turnChannels.get(sid);
  if (!chan || chan._lrClosed) {
    // a brand-new chat has no id until POST /api/chat/start answers: HOLD its
    // frames instead of guessing which pending turn they belong to.
    if (_pendingTurnChannels.size === 1) {
      const pending = _pendingTurnChannels.values().next().value;
      (pending._lrPending = pending._lrPending || []).push({ kind, data: d, id });
      if (pending._lrPending.length > 500) pending._lrPending.shift();
    }
    return;
  }
  // a second turn on the same session may be queued server-side: its frames must
  // never paint into the transcript of the turn this tab is rendering.
  //
  // 2026-12-12 (operator: "you never exit from an end goal session ... i had to
  // reload window to fix"): a TERMINAL frame is not a transcript row. Dropping it
  // cannot prevent a mis-paint — it can only strand the page in run mode, because
  // `done` is emitted from exactly these kinds. Exempt them from the turn guard.
  if (chan._lrTurn && d.turn_id && d.turn_id !== chan._lrTurn
      && !_TURN_TERMINAL.has(kind)) return;
  chan._emit(kind, d, id);
  if (kind === "chat.stream.end") {
    // the explicit terminal: it is published AFTER the reply is persisted, so the
    // rebuild on `done` always finds the final answer.
    if (!chan._lrDone) { chan._lrDone = true; chan._emit("done", d, id); }
  } else if (kind === "chat.done" && !chan._lrDone && !chan._lrDoneT) {
    // `chat.done` can reach the feed before the reply is flushed to disk. Keep it
    // as a safety net for turns with no `chat.stream.end`, never as the fast path.
    chan._lrDoneT = setTimeout(() => {
      chan._lrDoneT = 0;
      if (!chan._lrDone && !chan._lrClosed) { chan._lrDone = true; chan._emit("done", d, id); }
    }, 1200);
  }
}
/* A turn's TERMINAL kinds: exactly the frames that emit `done` below. The turn
   guard must not drop them (2026-12-12: a dropped `chat.stream.end` left the page
   in run mode with no `done`, cleared only by a manual reload). */
const _TURN_TERMINAL = new Set(["chat.done", "chat.stream.end", "chat.error"]);
const _TURN_FEED_KINDS = ["chat.run", "chat.phase", "chat.parked", "chat.delta", "chat.user", "chat.steer",
  "chat.final", "chat.stream.end", "chat.done", "chat.error", "model.loading", "model.load_failed",
  "tool.call", "tool.result", "tool.output", "tool.progress", "tool.blocked", "harness.inject",
  "harness.drop", "cost.usage", "plan.incomplete", "plan.continuing", "hitl.request",
  /* 2026-12-06: a subagent's own frames carry `subagent_id`; they paint NESTED
     under the card that spawned it, never as another top-level row. */
  "agent.thought", "agent.think", "agent.finish", "subagent.start", "subagent.done",
  "verify.run", "run.metrics", "bestofn.chosen", "graph.node.added", "graph.node.updated"];
/* JAG-500: the feed's `chat.done` used to clear #log and re-render the whole
   transcript. loadHistory() blanks #log before it rebuilds, so on a turn THIS tab
   streamed the chat visibly "switched off" for a moment at the very end of the
   reply — a rebuild racing its own live render. The rebuild is only needed for a
   turn this tab did NOT render (a job / another tab), so it is deferred briefly
   and skipped when this tab already streamed that turn to `done`. The delay makes
   the decision independent of which of the two channels (turn SSE vs feed) wins
   the race, since both are published by the same server event. */
/* The dropdown must follow the session RECORD, not the browser's memory: a
   turn run from another route (CLI, API, a job) can end on a model this tab
   never chose, and `chat.done` carries that model. When it differs from the
   cached one, re-read the server list — the event value itself is never
   written into the cache, so a pin changed mid-turn (which the server list
   resolves by its own precedence) still wins. No mismatch, no reload. */
function _syncModelOnDone(d) {
  if (!d || !d.session || !d.model) return;
  if ((_sessModel[d.session] || "") === d.model) return;
  loadSessions();
}
function _rebuildOnFeedDone(sid) {
  if (!sid || sid !== sessionId) return;
  setTimeout(() => {
    if (_streamedDone[sid] || turnSSE[sid] || sid !== sessionId) return;
    // 2026-12-12 (operator: self-improvement notice blanks the chat, then it
    // reappears — no graphical continuity). The old code emptied #log HERE, so
    // the chat sat blank for the whole history round-trip. loadHistory() clears
    // at paint time instead (_paintHistoryStart, after the fetch), so the old
    // transcript stays readable until the new one is ready — no blank frame.
    loadHistory(); loadPlan();
  }, 500);
}
/* JAG-465: ONE place that applies a feed event to the UI. The same handler serves a
   LIVE event and a REPLAYED backlog event after a reconnect, so a disconnect no
   longer silently drops graph/todo updates — the reason the Plan panel and chat rows
   kept a stale `doing`/status and only corrected themselves after a manual reload. */
/* 2026-12-30 (operator, after "Reset all chats and yours": the OLD chat threads stayed in
   the chat pane — only the rail refreshed). ONE door for a clear, LIVE or REPLAYED:
     - forget that session's folded todo state and saved scroll offset, so a later switch
       starts from a clean pane instead of a remembered old position;
     - when the cleared session IS the one on screen — or the pane has NO session at all,
       which is exactly what `sessions.reset_all` leaves behind — wipe #log AND the chat
       tree, then reload. A bare `loadHistory()` returns at its FIRST line when
       `sessionId` is falsy, so the old thread stayed painted forever;
     - always refresh the rail.
   Before, the live listener wiped only on `d.session === sessionId` (so the ~30 events of
   a bulk reset left the visible thread untouched while loadSessions() refreshed the rail),
   and the replay table called loadHistory() alone — no wipe, and no session means no run. */
/* review (ai:0:1): a bulk reset-all publishes ONE `session.cleared` PER SESSION (~30 in
   one burst), and each one used to run the whole repaint. The visible work is coalesced
   into ONE trailing repaint — the burst collapses to a single history reload, so the
   console no longer races 30 of them. */
let _clearRepaintT = 0;
let _clearRepaintSid = null;
function _clearRepaintRun() {
  _clearRepaintT = 0;
  const sid = _clearRepaintSid; _clearRepaintSid = null;
  // the ONE wipe owner (10-session-actions.js): empties #log, drops the chat tree and
  // the turn counters — never a second hand-written copy that could drift from it.
  _paintHistoryStart(); loadHistory(); loadPlan();
  if (sid) _forgetTodoOpenState(sid);
}
function _repaintClearedSession(sid) {
  if (sid) { _forgetTodoOpenState(sid); _forgetChatScrollState(sid); }
  // review (ai:0:0): a clear event that NAMES no session is not the open transcript's
  // clear — wipe only when it names THIS one, or when the pane has no session at all
  // (the reset-all case, where `loadHistory()` would bail on its falsy sessionId and
  // leave the old thread painted).
  // No active session at all -> the pane may still hold a stale thread, so any clear
  // wipes it. With a session OPEN, only a clear that NAMES it may touch the transcript.
  const hitsPane = !sessionId || (!!sid && sid === sessionId);
  if (hitsPane) {
    _clearRepaintSid = sid || null;
    if (!_clearRepaintT) _clearRepaintT = setTimeout(_clearRepaintRun, 120);
  }
  loadSessions();
}
/* JAG-532: every MUTATING event re-reads the panel it invalidates. The WebUI, a CLI
   batch and an agent all write through the SAME layer-2 routes, so a panel must
   follow the EVENT — not the click that happened to cause it — or the other writers
   leave it stale until F5. One table, used by BOTH the replay dispatcher and the
   live EventSource subscriptions, so a kind can never be half-wired. */
const _FEED_REFRESH = {
  "mcp.clients": () => loadMcpClients(),
  "skills.install": () => loadSkills(),
  "skills.remove": () => loadSkills(),
  "memory.forget": () => loadMemories(),
  "memory.purge": () => loadMemories(),
  // 2026-12-30: loadRemainsPill too — it re-reads /api/tools and repaints the topbar pill, so a toggle from another tab or the Settings card is mirrored here at once (it returns immediately when the element does not exist yet).
  "tools.update": () => { loadRuntime(); loadVerifier(); loadBestofn(); loadGoalVerify(); loadDifficulty(); loadRemainsPill(); },
  "edits.recorded": () => { loadEdits(); _artIfOpen(); },
  "edits.undone": () => loadEdits(),
  "edits.approved": () => loadEdits(),
  "knowledge.docs": () => loadIndexCfg(),
  "workspace.update": () => loadIndexCfg(),
  "graph.reset": () => { loadPlan(); loadGraph(); },
  "graph.plan_dropped": () => loadPlan(),
  "docs.created": () => loadDocBar(),
  "docs.approved": () => loadDocBar(),
  "docs.rejected": () => loadDocBar(),
  "docs.unlocked": () => loadDocBar(),
  "subagent.start": () => loadPlan(),
  "subagent.done": () => loadPlan(),
  "sj.created": () => loadPlan(),
  "sj.running": () => loadPlan(),
  "sj.subjob.start": () => loadPlan(),
  "sj.subjob.done": () => loadPlan(),
  // 7c3f1a90b2d4: a job's TERMINAL event re-reads the sheet a card already
  // mounted — the first paint carried the CREATED record (no status/ended), so
  // without this the card froze on 'created' while the feed said 'finished'.
  "job.finished": ev => { _refreshJobSheet(ev && ev.job); },
  "bgjob.finished": ev => { _refreshJobSheet(ev && ev.job); },
  "sj.done": ev => { loadPlan(); _refreshJobSheet(ev && ev.job); },
  // JAG-666: a landed merge changes the Source panel's durable view (the unmerged
  // branch is gone). The git module owns the refresh AND the 500 ms debounce
  // (`_gitMergeRefresh`), so a burst of merges repaints once, only when open.
  "evolve.merge": () => _gitMergeRefresh(),
  "session.updated": () => { loadSessions(); loadAgents(); loadSettingsForms(); },
  // 2026-12-30: the table entry used to be `loadSessions(); if (sessionId) loadHistory()` —
  // no wipe, and nothing at all when no session was active. Both paths now share ONE door.
  "session.cleared": ev => _repaintClearedSession(ev && ev.session),
  // 09c53a1285a2: every rename/re-designate/release must repaint BOTH lists at once —
  // a team renamed in Control left the Sessions rail stale (teams.updated only
  // reloaded agents), and an agent renamed in Control never reached Sessions
  // at all (agent.updated / session.renamed were not wired).
  "agent.updated": () => { loadSessions(); loadAgents(); },
  "agent.released": () => { loadSessions(); loadAgents(); },
  "session.renamed": () => { loadSessions(); loadAgents(); },
  "session.created": () => { loadSessions(); loadAgents(); },
  "session.deleted": () => { loadSessions(); loadAgents(); },
  "teams.updated": () => { loadSessions(); loadAgents(); },
  "sidebar.order.updated": ev => {
    if (Number(ev && ev.revision || 0) > _sidebarOrder.revision) loadSessions();
  },
  "roles.update": () => { loadRulesPanel(); loadSessions(); },
  // RH-22: these two used to schedule ONLY the diagnostics refresh. The Subagents
  // panel is a view of `config/subagents.yaml`, and the backend can write that file
  // without the panel (A1's `webui.configure target='subagents'`, the CLI, the Orbit
  // deck). Without a reload here the panel kept a copy the server no longer had —
  // exactly the "the frontend must follow the backend" contract.
  "settings.changed": ev => { scheduleDiagnosticsRefresh(); subagentsSyncFromBackend(ev); settingsSyncFromBackend(ev); },
  "config.saved": ev => { scheduleDiagnosticsRefresh(); subagentsSyncFromBackend(ev); settingsSyncFromBackend(ev); },
  // 2026-12-05: an operator policy write (`POST /api/settings` / `/api/tools`, the
  // CLI, another agent) names the change here; the VISIBLE Settings panel re-reads it.
  "policy.changed": ev => { settingsSyncFromBackend(ev); },
  "architect.done": () => { loadSessions(); loadAgents(); loadSettingsForms(); loadRulesPanel(); loadRules(); subagentsSyncFromBackend({}); },
  "home.move": () => loadHome()
};
function _feedReplay(ev) {
  const kind = ev && ev.kind, d = ev || {};
  if (!kind) return;
  if (["providers.update", "rules.update", "settings.diagnostic"].includes(kind)) {
    scheduleDiagnosticsRefresh();
    return;
  }
  if (kind === "index.progress" || kind === "index.done" || kind === "index.error") {
    _applyCodebaseEvent(ev);
    return;
  }
  if (kind === "graph.node.added" || kind === "graph.node.updated") { applyGraphEvent(d); return; }
  if (kind === "chat.run") { if (d.session) { _streamedDone[d.session] = false; setRunning(d.session, true); _setTurnOrigin(d.session, d.started_ts); } return; }
  if (kind === "chat.done") {
    if (d.session) setRunning(d.session, false);
    _syncModelOnDone(d);
    _rebuildOnFeedDone(d.session);
    return;
  }
  if (kind === "context.auto_compact" || kind === "context.compact") {
    if (!d.session || d.session === sessionId) loadCtx();
    return;
  }
  if (kind === "threads.updated") {
    if (!d.session || d.session === sessionId) loadThreadTitles(d.session || sessionId).then(applyThreadTitles);
    return;
  }
  if (kind === "session.created" || kind === "session.deleted" || kind === "session.renamed") loadSessions();
  // JAG-2.8: agent metadata changes (reports_to, role, etc.) must re-sort the rail
  if (kind === "agent.updated" || kind === "agent.released") loadSessions();
  // JAG-532: every other MUTATING event re-reads the panel it invalidates (see the
  // table above). Addressed through ONE table so live and replayed events agree.
  const _hit = _FEED_REFRESH[kind];
  if (_hit) { try { _hit(ev); } catch (e) {} }
}
/* JAG-465: after a feed gap the DURABLE stores are the truth — re-read them so the
   UI cannot stay stale until the operator hits reload. */
function _resyncDurable() {
  try { loadPlan(); } catch (e) {}
  try { loadCtx(); } catch (e) {}
  try { loadSessions(); } catch (e) {}
}
/* JAG-536: what is RUNNING right now. Two real registries, one surface:
   `/api/tools/running` (sandbox jobs, cancellable) and `/api/agent/runs`
   (background agent runs, pausable/resumable/abortable). Both routes existed with
   NO UI door. Polls only while the Feed rail is actually visible. */
async function loadRunning() {
  const box = $("runningNowList"), cnt = $("runningNowCount");
  if (!box || box.offsetParent === null) return;   // panel collapsed — do not poll
  let tools = [], runs = [];
  try { tools = ((await api("GET", "/api/tools/running")) || {}).running || []; } catch (e) {}
  try { runs = ((await api("GET", "/api/agent/runs")) || {}).runs || []; } catch (e) {}
  // 11470fa4b9b7: "N active" counted EVERY run in the store, finished ones included, so
  // the rail claimed activity from old `done`/`aborted` turns and could never be
  // cleared (operator: "non si annulla mai"). Active is active; the finished ones
  // live in a collapsed group with their own delete.
  const _isDone = r => ["done", "aborted", "error"].includes(String(r.status));
  const activeRuns = runs.filter(r => !_isDone(r));
  const doneRuns = runs.filter(_isDone);
  if (cnt) cnt.textContent = (tools.length + activeRuns.length) + " active";
  box.innerHTML = "";
  if (!tools.length && !runs.length) { box.textContent = "nothing running"; return; }
  const mkRow = (label, title, actions) => {
    const row = document.createElement("div");
    row.className = "u-df u-g6 u-aic u-mt6";
    const s = document.createElement("span");
    s.style.cssText = "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
    s.textContent = label; s.title = title || label;
    row.append(s);
    (actions || []).forEach(a => {
      const b = document.createElement("button");
      b.className = "ghost"; b.textContent = a.t; b.title = a.title || "";
      b.onclick = a.fn;
      row.append(b);
    });
    return row;
  };
  tools.forEach(t => box.appendChild(mkRow(
    "▶ " + t.job + " · pid " + t.pid + " · " + t.seconds + "s · " + t.command, t.command,
    [{ t: "cancel", title: "terminate this tool job and its children (POST /api/tools/cancel)",
       fn: async () => {
         if (!(await confirmDelete("cancel the tool job " + t.job + "?"))) return;
         await api("POST", "/api/tools/cancel", { job: t.job });
         toast("cancel requested: " + t.job); loadRunning();
       } }])));
  activeRuns.forEach(r => {
    const id = r.id || r.run_id;
    const acts = [{
      t: r.status === "paused" ? "resume" : "pause",
      title: "POST /api/agent/control",
      fn: async () => {
        await api("POST", "/api/agent/control",
                  { runId: id, action: r.status === "paused" ? "resume" : "pause" });
        loadRunning();
      } }, {
      t: "abort", title: "stop this background run (POST /api/agent/control)",
      fn: async () => {
        if (!(await confirmDelete("abort the background run " + id + "?"))) return;
        await api("POST", "/api/agent/control", { runId: id, action: "abort" });
        loadRunning();
      } }];
    box.appendChild(mkRow(
      "⚙ " + id + " · " + (r.status || "?") + " · " + String(r.goal || "").slice(0, 60),
      r.goal, acts));
  });
  if (doneRuns.length) {
    // 11470fa4b9b7: the exit sits ABOVE the collapsed list (same rule as `clear decided`),
    // so a finished run is droppable without expanding anything first.
    const hd = document.createElement("div");
    hd.className = "hdrow"; hd.style.marginTop = "8px";
    hd.innerHTML = '<span class="remaining">finished (' + doneRuns.length + ')</span>';
    const clr = document.createElement("button");
    clr.className = "ghost"; clr.textContent = "clear finished";
    clr.title = "drop the finished runs from the list (DELETE /api/agent/runs) — active ones are never touched";
    clr.onclick = async () => {
      if (!(await confirmDelete("clear the " + doneRuns.length + " finished run(s)?"))) return;
      await api("DELETE", "/api/agent/runs");
      loadRunning();
    };
    hd.appendChild(clr); box.appendChild(hd);
    const det = document.createElement("details");
    det.innerHTML = '<summary class="remaining" style="cursor:pointer">show the finished runs</summary>';
    doneRuns.forEach(r => det.appendChild(mkRow(
      "· " + (r.id || "") + " · " + (r.status || "?") + " · " +
      String(r.goal || "").slice(0, 60), r.goal, [])));
    box.appendChild(det);
  }
  if (!tools.length && !activeRuns.length && !doneRuns.length) box.textContent = "nothing running";
}

let _feedWatch = 0;   // 2026-11-01: the feed liveness timer (one at a time)
let _buildWatchStarted = false;
let _feedOpenedOnce = false;   // 2026-12-13: first `open` is boot; a later one is a reconnect
let _diagOnFocus = false;      // 2026-12-13: the one focus/visibility hook is installed once
const _orbitFeedSubscribers = new Set();
let _orbitFeedConnected = false;
function _isOrbitFrame(source) {
  return ["controlFrame", "panelFrame"].some(id => {
    const frame = document.getElementById(id);
    return frame && frame.contentWindow === source;
  });
}
function _orbitFeedBroadcast(message) {
  for (const target of _orbitFeedSubscribers) {
    if (!_isOrbitFrame(target)) { _orbitFeedSubscribers.delete(target); continue; }
    try { target.postMessage(message, location.origin); } catch (_) {}
  }
}
window.addEventListener("message", e => {
  if (e.origin !== location.origin || !_isOrbitFrame(e.source) ||
      !e.data || e.data.type !== "longrun-feed-subscribe") return;
  _orbitFeedSubscribers.add(e.source);
  e.source.postMessage({type: "longrun-feed-ack", connected: _orbitFeedConnected}, location.origin);
});
function _bridgeOrbitFeed(es) {
  const kinds = ["backlog", "chat.run", "chat.user", "tool.call", "tool.result",
    "graph.node.added", "graph.node.updated", "graph.plan_dropped", "plan.update",
    "chat.done", "error", "agent.updated", "agent.released", "teams.updated",
    "roles.update", "session.updated", "session.renamed", "session.created",
    "session.deleted", "architect.done"];
  kinds.forEach(kind => es.addEventListener(kind, e => {
    if (typeof e.data !== "string") return;
    _orbitFeedBroadcast({type: "longrun-feed-event", kind, data: e.data});
  }));
  es.addEventListener("open", () => {
    _orbitFeedConnected = true;
    _orbitFeedBroadcast({type: "longrun-feed-ack", connected: true});
  });
  es.addEventListener("error", e => {
    if (typeof e.data !== "string") {
      _orbitFeedConnected = false;
      _orbitFeedBroadcast({type: "longrun-feed-disconnected"});
    }
  });
}
function _startBuildWatch() {
  if (_buildWatchStarted) return;
  // 09c53a1285a2: the /api/build fingerprint covers index.html AND orbit.html, but no
  // client polled it — a pinned tab or phone PWA silently ran yesterday's UI.
  // Poll it here too (the deck watches it itself); a chip beats an auto
  // reload, which could eat an in-progress edit.
  try {
    const _bc = $("buildChip");
    if (_bc) _bc.onclick = () => location.reload();
    let _seen = null;        // "build|started_at" — the answerING PROCESS identity
    let _seenBuild = null;   // the shell fingerprint alone (drives the reload chip)
    const _check = async () => {
      try {
        const d = await api("GET", "/api/build");
        const b = d && d.build;
        if (!b) return;
        // 2026-12-14 (operator: "why i get always the issue icon ... is diag
        // rerun each restart?"): `d.build` is the SHELL fingerprint (`shell_build`
        // = mtime+size of the webui files), so a restart that changed ONLY Python
        // under `src/…` leaves it IDENTICAL — and THAT is exactly the restart that
        // flips `service.stale` ("the running service is older than the code on
        // disk"). The badge then kept the pre-restart count until the feed
        // happened to reconnect. `/api/build` also returns `started_at` (the same
        // epoch `/api/health` counts uptime from), so watching it makes ANY
        // restart seen on this poll. `_seen` MUST be reassigned on change — it
        // used to stay at the boot value, so every later poll re-fired the
        // refresh forever.
        const seen = b + "|" + String(d.started_at == null ? "" : d.started_at);
        if (_seen === null) { _seen = seen; _seenBuild = b; return; }
        if (_seen !== seen) {
          // The reload chip is about the SHELL (webui files): a pure-Python
          // restart re-runs the diagnostics but needs no page reload.
          if (b !== _seenBuild && _bc) _bc.hidden = false;
          _seen = seen;
          _seenBuild = b;
        }
        // 2026-12-26 (operator, live): the badge kept "1 issue" after the SERVER
        // already read 0 — the diagnostics state can clear with NO build/feed/
        // focus signal (an MCP client reconnects, `service.stale` clears), so a
        // signal-only contract left the badge stale. This tick runs every 60 s;
        // refreshing the diagnostics here makes the surface MIRROR the running
        // truth, bounded and cheap (the endpoint answers ~1 ms from cache).
        scheduleDiagnosticsRefresh();
      } catch (_) {}
    };
    _check();
    setInterval(_check, 60000);
    _buildWatchStarted = true;
  } catch (_) {}
}
/* 2026-12-13 (operator: "why i get always the issue icon? ... it disappears
   with diag run": the top-bar diagnostics badge is a SNAPSHOT from boot, so it
   kept a stale issue after the service was restarted — nothing re-ran
   /api/diagnostics. The badge must follow the RUNNING build. Re-triggers, all
   debounced by `scheduleDiagnosticsRefresh`: the served build changes (above),
   the feed reconnects (a restart drops and re-opens it), the tab regains focus
   (the operator returns after restarting from a terminal), and — since
   2026-12-26 — the 60 s build-watch tick itself, so a state that clears with NO
   other signal still clears the badge. That tick is the ONE schedule; it is
   bounded and cheap. */
function _installDiagOnFocus() {
  if (_diagOnFocus) return;
  _diagOnFocus = true;
  try {
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") scheduleDiagnosticsRefresh();
    });
    window.addEventListener("focus", scheduleDiagnosticsRefresh);
  } catch (_) {}
}
/* 2026-12-13 (operator: "i can't see the string goal passed beneath ... and goal
   not achieved beneath when the goal is not achieved", then "goal verified
   disappears changing session and returning … shall remain, also colored green"):
   the turn FOOTER must state the GOAL's verdict — LIVE and after a reload/session
   switch. The keepgoing stop token carries it ONLY when the LOOP stopped, so a goal
   turn that simply answered showed no verdict line at all. ONE renderer, used by the
   goal's own events (live) AND by the persisted message meta (reload, see `_turnFoot`
   in 05-transcript.js), so the two surfaces can never disagree. Green when the
   independent check passed, amber when it did not. MODULE-level: 05-transcript.js
   imports it for the reload path. */
function _renderGoalVerdict(el, verdict) {
  if (!el || !el.appendChild || !verdict) return;
  let g = el.querySelector(":scope > .goalverdict");
  if (!g) { g = document.createElement("div"); g.className = "goalverdict"; el.appendChild(g); }
  const ok = (verdict === "verified");
  g.className = "goalverdict " + (ok ? "ok" : "warn");
  g.textContent = ok
    ? "\u2713 goal verified \u2014 the independent check passed"
    : "\u26a0 goal not verified \u2014 the independent check did not pass";
}
function _goalVerdictFoot(ok) {
  _renderGoalVerdict([...document.querySelectorAll("#log .msg.ai")].pop(),
                     ok ? "verified" : "unverified");
}
function connectFeed() {
  _startBuildWatch();
  const _qs = (authQS() ? "?" + authQS() + "&" : "?") + "since=" + feedSince;
  const es = new EventSource("/api/feed" + _qs);
  _bridgeOrbitFeed(es);
  // 2026-11-01: the feed is the page's only source of "a turn ended / a session
  // changed". It used to react to `error` ONLY — a half-open socket never fires
  // one, so the rail, the plan panel and `chat.done` (which reconciles the
  // transcript) all went silent together until F5/↻. The server's named
  // `heartbeat` is the proof of life; when it stops, re-open the feed.
  es._lrSeen = Date.now();
  // 2026-12-13: a RE-open means the service came back (a restart drops the feed
  // and `connectFeed` re-runs). The running build is new, so re-run the settings
  // diagnostics — the freshness verdict may have flipped, and the top-bar badge
  // must not keep the pre-restart count. The FIRST open is the page boot; the
  // boot fan-out already loads it, so only a later open refreshes.
  es.addEventListener("open", () => {
    if (_feedOpenedOnce) scheduleDiagnosticsRefresh();
    _feedOpenedOnce = true;
  });
  _installDiagOnFocus();
  es.addEventListener("heartbeat", () => {
    es._lrSeen = Date.now();
    // a turn is silent while the model thinks: the feed's own heartbeat is the
    // proof its channel is alive, so the stuck-turn watchdog cannot re-attach it.
    _turnChannels.forEach(ch => { ch._lrSeen = Date.now(); });
  });
  // f961feac94bf: this ONE feed also carries every turn's frames. Each open turn channel
  // receives its own session's events, and the resume cursor advances on them so a
  // reconnect continues from the last frame actually seen.
  _TURN_FEED_KINDS.forEach(kind => es.addEventListener(kind, e => {
    const n = Number(e.lastEventId);
    if (n > feedSince) setFeedSince(n);
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    _dispatchTurnEvent(kind, d, e.lastEventId);
  }));
  if (_feedWatch) clearInterval(_feedWatch);
  _feedWatch = setInterval(() => {
    if (Date.now() - (es._lrSeen || 0) < 20000) return;
    clearInterval(_feedWatch); _feedWatch = 0;
    _orbitFeedConnected = false;
    _orbitFeedBroadcast({type: "longrun-feed-disconnected"});
    try { es.close(); } catch (e) {}
    connectFeed();
  }, 10000);
  es.addEventListener("error", () => {
    if (_feedWatch) { clearInterval(_feedWatch); _feedWatch = 0; }
    es.close(); setTimeout(connectFeed, 5000);
  });
  ["providers.update", "rules.update",
   "settings.diagnostic"].forEach(kind =>
    es.addEventListener(kind, scheduleDiagnosticsRefresh));
  // JAG-532: subscribe to EVERY kind in the refresh table. The feed sends named SSE
  // events, so an unregistered kind is silently dropped no matter what
  // _feedReplay knows how to do with it.
  Object.keys(_FEED_REFRESH).forEach(kind =>
    es.addEventListener(kind, e => {
      let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
      d.kind = kind;
      _feedReplay(d);
    }));
  const push = line => {
    const f = $("feed"); const d = document.createElement("div");
    d.textContent = line; f.appendChild(d); f.scrollTop = f.scrollHeight;
    while (f.children.length > 60) f.removeChild(f.firstChild);
    _feedN++; _isum("sFeed", _feedN + " events", "");   // JAG-403g: live feed counter
  };
  // 2026-12-13: the agent's `webui.reload` tool asks the page to refresh itself (a new
  // build, or a tool registered since this tab loaded). A server cannot reach into a
  // browser tab, so the tool publishes this kind and the page obeys. LIVE-ONLY on
  // purpose: the `backlog` handler replays missed events through `_feedReplay`, and a
  // replayed reload would reload on every reconnect (an endless loop).
  es.addEventListener("webui.reload", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    push("reloading — " + (d.note || "the agent asked"));
    setTimeout(function () { location.reload(); }, 300);
  });
  ["index.progress", "index.done", "index.error"].forEach(kind =>
    es.addEventListener(kind, e => {
      let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
      d.kind = kind;
      _feedReplay(d);
      if (kind === "index.done")
        push("codebase build complete · " + (d.files || 0) + " files · " + (d.chunks || 0) + " chunks");
      else if (kind === "index.error") push("codebase build failed · " + (d.error || "unknown error"));
    }));
  es.addEventListener("backlog", e => {
    let arr = []; try { arr = JSON.parse(e.data) || []; } catch (_) {}
    // v0.8.2: iterate instead of Math.max(...arr) — the spread overflows the
    // stack when the feed backlog is large ("Maximum call stack size exceeded").
    arr.forEach(x => { if (x && typeof x.id === "number" && x.id > feedSince) setFeedSince(x.id); });
    arr.slice(-15).forEach(x => push(`${x.kind}`));
    // JAG-465: APPLY the events we missed while disconnected, then re-sync from the
    // durable stores so a missed (or out-of-window) update is repaired without F5.
    try { arr.forEach(_feedReplay); } catch (_) {}
    _resyncDurable();
  });
  // JAG-323: a turn STARTING on ANY session (including a headless job/routine turn
  // this browser did not begin) must mark that session busy in the left panel.
  // Before, such a run showed NO graphical signal while it burned GPU/tokens — a
  // "phantom run". `chat.done` already reached this feed; `chat.run` did not.
  es.addEventListener("chat.run", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session) { _streamedDone[d.session] = false; setRunning(d.session, true); }
    // 2026-12-26 (operator: "the turn time … resets at restart … shall be continuous"):
    // record the turn's ORIGIN before opening the fold, so a clock that opens now — or
    // one the own-send path already opened — is re-based to the WHOLE-turn total.
    if (d.session) _setTurnOrigin(d.session, d.started_ts);
    // 2026-12-14: the feed is the ONE page-wide turn boundary (the per-turn stream is
    // no longer one, f961feac94bf). A turn this tab did not begin — a verifier/job/
    // teammate CONTINUE — must get its OWN "Worked for" fold here, or it would re-time
    // the PREVIOUS turn's frozen header. Idempotent: the own-send path already opened it.
    if (d.session && d.session === sessionId) _turnBegin();
  });
  // JAG-310: a turn can START on the open session WITHOUT this browser beginning
  // it — a headless JOB turn (the coordinator's "Team results" synthesis) or a
  // routine. Before, the transcript never followed it: the feed printed only a
  // one-line "user" note, ignored the answer deltas, and nothing re-attached, so
  // the user was stuck on the injected prompt with NO reply until a manual reload
  // ("the coordinator received a report but never replied"). Follow it like a turn
  // we started: attachIfRunning replays the turn from the durable feed and tails it.
  // 2026-11-11 (operator: "il messaggio non appare nella sessione, l'agente lo
  // vede"): `chat.user` is the DURABLE announcement of every user turn — the one
  // event the turn's OWN stream never carries (the generator publishes it to the
  // feed only). It used to do nothing but re-attach a running stream, so a message
  // that reached the agent and not this transcript stayed invisible until a manual
  // reload. Render it here, deduped: a bubble that already CONTAINS the text (the
  // local echo, a steer with its "🎯" label) is not drawn twice.
  es.addEventListener("chat.user", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    push("💬 user: " + (d.text || "").slice(0, 60));
    if (!d.session || d.session !== sessionId) return;
    if (!d.steer) {
      // 2026-12-09: the live bubble must be the SAME shape a reload builds: clean
      // text + the clickable attachment chips. A caption-less media message has
      // empty text, so it must NOT fall back to the raw "- file: /path" preamble.
      const _sp = _splitAttBlock(String(d.text || ""));
      const clean = (_sp.rest || "").trim();
      const already = _sp.atts.length
        ? (clean ? _userBubblePresent(clean) : _userAttachmentsPresent(_sp.atts))
        : _userBubblePresent(clean || d.text);
      if (!already) {
        const _un = who("user", clean, null, d.sender, d.subjob, null, d.sender_session);
        if (_sp.atts.length && _un) {
          const _ub = _un.querySelector && _un.querySelector(".bubble");
          if (_ub) {
            _ub.insertAdjacentHTML("beforeend", _attachmentChips(_sp.atts));
            _bindAttachmentChips(_ub);
          }
        }
      }
    }
    attachIfRunning(sessionId);
  });
  // The steer half of the same rule: its own event carries the "delivered into the
  // running turn" label, so `chat.user` (steer=True, sent right after) skips it.
  es.addEventListener("chat.steer", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (!d.session || d.session !== sessionId) return;
    const t = String(d.text || "").trim();
    if (!t || _userBubblePresent(t)) return;
    // 2026-12-27: a steer queued by ANOTHER session carries its sender (the
    // drain-time `chat.steer` names it), so the bubble is attributed to that
    // sender instead of the operator's "YOU".
    who("user", "🎯 steer: " + t, null, d.sender, null, null, d.sender_session);
  });
  // 2026-11-11: the canonical reply of a turn this tab does not stream itself (a job,
  // a routine, another tab). When this tab owns the turn stream, that stream's
  // `chat.final` handler applies it — the same text once, never twice.
  es.addEventListener("chat.final", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (!d.session || d.session !== sessionId) return;
    if (turnSSE[sessionId]) return;   // the turn's own stream owns its bubble
    _applyFinalReply(d);
  });
  es.addEventListener("chat.done", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && d.session === sessionId) _turnEnd(d.duration_s);
    setRunning(d.session, false);   // JAG-323: any session's turn ended -> clear its busy marker
    _syncModelOnDone(d);
    // G-1: a goal turn may have completed (the plan decides) — re-read the bar.
    if (d.session && d.session === sessionId) { loadGoal(); _loadBgJobs(); }
    // JAG-415: a turn that ended while the user was on ANOTHER session gets the
    // "finished" bell + toast (same mechanism as in-tab turns), so a background
    // agent/team turn is never silently missed.
    if (d.session && d.session !== sessionId) markDone(d.session);
    push("💬 chat done");
    // JAG-465: only re-measure THIS session. Re-rendering the Context panel because
    // some OTHER agent's turn ended rebuilt the inspector under the operator's cursor
    // (the "it jumps back to the top" report) for no reason.
    // Q2: when THIS tab's session finished, rebuild the chat automatically — the
    // same reloadChat() the ↻ button runs — so the transcript is chronological
    // without a manual refresh. Other sessions only re-measure context.
    // 2026-11-01: a turn THIS tab streamed to `done` is already the transcript on
    // screen. Rebuilding it re-parsed the whole (700 KB-) log for nothing and
    // blanked the chat at the end of EVERY turn. Only a turn whose live render
    // this tab missed (a job / another tab / a dead stream) needs the rebuild.
    if (d.session && d.session === sessionId) {
      if (_streamedDone[d.session] || turnSSE[d.session]) { loadPlan(); loadCtx(); }
      else reloadChat();
    }
    else if (!d.session) loadCtx();
    // JAG-500: pull the persisted reply ONLY for a turn this tab did not render
    // (see _rebuildOnFeedDone — a deferred, race-proof check).
    _rebuildOnFeedDone(d.session);
  });
  // 2026-12-13: `chat.error` and `chat.stream.end` are TERMINAL frames for a turn
  // exactly like `chat.done` — the Telegram channel already treats them so
  // (telegram/channel.py: "a FAILED turn publishes `chat.error`, never `chat.done`
  // … the live reply … stayed alive forever"). This feed listened ONLY for
  // `chat.done`, and the agent's `chat.done` is reached only on the SUCCESS path:
  // every streaming worker ends its turn with `turn_end(publish_done=False)` +
  // `chat.stream.end`, so a turn that FAILED (a provider error, an empty reply)
  // published `chat.error`+`chat.stream.end` and NO `chat.done`. The session was
  // then left marked RUNNING here for ever — the rail chip and the composer in
  // Stop mode with nothing running (measured 2026-12-13, session `architect`: a
  // goal auto-continue turn errored after 17 min, only `chat.error`+
  // `chat.stream.end` reached the log). Clear the marker on EVERY terminal frame,
  // so no view and no queue can be stranded.
  const _feedTerminal = e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (!d.session) return;
    setRunning(d.session, false);   // JAG-323: any session's turn ended -> clear its busy marker
    // 2026-12-16 (operator: "worked for … continues timing after end of turn"): this
    // frame IS the turn's terminal event, but only the running marker was cleared —
    // the 1s header interval kept counting for ever. Freeze at the TOTAL the turn
    // ran (server duration_s when the frame carries it, else the wall clock).
    if (d.session === sessionId) _turnEnd(d.duration_s);
    // a turn that ended while the user was on ANOTHER session gets the bell, like chat.done.
    if (d.session !== sessionId) { markDone(d.session); return; }
    // the persisted reply/error is what a reload shows: pull it when this tab did
    // not stream the turn itself (deferred + race-proof, see _rebuildOnFeedDone).
    _rebuildOnFeedDone(d.session);
  };
  es.addEventListener("chat.error", _feedTerminal);
  es.addEventListener("chat.stream.end", _feedTerminal);
  // 2026-12-12: the server SWEPT a turn that stopped publishing past the stale
  // bound — it is OVER (no worker, no flow). Clear its running marker and SAY
  // so, instead of leaving a spinner nobody can explain.
  es.addEventListener("turn.stalled", e => { let d = {};
    try { d = JSON.parse(e.data) || {}; } catch (_) { d = {}; }
    if (!d.session) return;
    setRunning(d.session, false);
    // 2026-12-16: the server SWEPT this turn — it is OVER, so its header must stop
    // counting like any other terminal frame (see `_feedTerminal` above).
    if (d.session === sessionId) _turnEnd();
    const _m = Math.max(1, Math.round((d.age_s || 0) / 60));
    push("\u26a0 session " + String(d.session).slice(0, 10) + " stalled — no activity for ~"
      + _m + "m; marked idle (the turn never ended)"); });
  es.addEventListener("job.finished", e => {
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    const _mode = String(d.mode || "");
    const _how = _mode === "steer" ? "queued/steered into the running turn"
      : _mode === "turn" ? "started a new turn"
      : _mode === "self" ? "kept in the worker's own turn" : "delivered";
    push("\U0001F4E6 job " + (d.job || "?") + " finished (" + (d.status || "?") + ") \u00b7 " + _how);
  });
  es.addEventListener("graph.node.added", e => applyGraphEvent(JSON.parse(e.data)));
  es.addEventListener("graph.node.updated", e => applyGraphEvent(JSON.parse(e.data)));
  es.addEventListener("graph.generated", e => { const d = JSON.parse(e.data);
    push("🧩 task graph: " + (d.nodes || 0) + " nodes (" + (d.model || "") + ")"); loadGraph(); });
  es.addEventListener("graph.finalized", e => { const d = JSON.parse(e.data);
    push("🏁 graph finalized: " + (d.closed || 0) + " node(s) closed with evidence"); loadGraph(); });
  // JAG-274: a re-plan (sidebar or external) refreshes the Plan panel + feed. The
  // sidebar path draws the new steps into the chat itself (replanGraph); here we
  // only keep the panel in sync so it never needs a manual refresh.
  es.addEventListener("graph.replanned", e => { const d = JSON.parse(e.data);
    if (d.session && sessionId && d.session !== sessionId) return;
    push("↻ re-plan: +" + ((d.added || []).length) + " step(s)"); loadGraph(); });
  // G-1: the durable goal changed (started / paused / resumed / completed).
  es.addEventListener("goal.updated", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (!d.session || d.session === sessionId) loadGoal(); });
  // The outer goal supervisor records why it re-entered (or why a safety cap
  // paused it), separately from ordinary per-turn verification events.
  es.addEventListener("goal.loop", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && sessionId && d.session !== sessionId) return;
    const reasons = {
      budget: "turn budget reached",
      no_progress: "the run made no progress",
      /* 2026-12-12 (operator): keep this in step with STOP_LABEL — a goal turn
         that reached keepgoing_max × goal_round_mult rounds stops as goal_budget. */
      goal_budget: "the goal round budget was reached",
      manual_goal_verification: "manual goal check did not pass",
      max_auto_rounds: "automatic retry cap reached",
      blocked: "blocked, waiting for operator",
      user_stop: "stopped by operator",
      error: "run failed",
      no_verifier: "no independent goal verifier is configured",
      retry_start_failed: "the next goal run could not start",
      supervisor_error: "goal supervisor failed",
    };
    const details = [];
    if (d.reason) details.push(reasons[d.reason] || String(d.reason).replace(/_/g, " "));
    const missing = (d.missing || []).slice(0, 3).join("; ");
    if (missing) details.push("missing: " + missing);
    const why = details.join(" — ") || "goal verification incomplete";
    const round = d.round ? (" · retry " + d.round + "/" + (d.max_rounds || "?")) : "";
    push((d.status === "continuing" ? "↻ goal continues" : "⏸ goal paused")
      + round + ": " + String(why).slice(0, 240)); });
  // 2026-12-30 (operator: the REMAINS loop must never run silently to its bound):
  // say every stop in the feed — either the open items were proven already done,
  // or the auto-continuation cap was reached. Without this the loop just ended.
  es.addEventListener("remains.loop", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && sessionId && d.session !== sessionId) return;
    if (d.status !== "stopped") return;
    const why = {
      remains_resolved: "the open items were already done",
      remains_max_rounds: "the auto-continuation cap was reached",
    }[d.reason] || String(d.reason || "").replace(/_/g, " ");
    const rd = d.rounds ? (" (round " + d.rounds + "/" + (d.max_rounds || "?") + ")") : "";
    push("⏹ remains loop stopped" + (d.reason === "remains_max_rounds" ? rd : "")
      + " — " + why); });
  // G-1: a `/goal` turn was refused (a paused goal) — say why, and re-read the bar.
  es.addEventListener("goal.refused", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    toast("goal: " + (d.reason || "refused"), "warn"); loadGoal(); });
  // F (2026-12-13): a VERIFIED goal used to vanish without a word (`goalVisible()` hides
  // a `completed` goal); the chat said NOTHING. Say it in one line, and re-read the bar.
  // (`_renderGoalVerdict` / `_goalVerdictFoot` are MODULE-level, above `connectFeed`, so
  // 05-transcript.js can import the one renderer for the reload path.)
  es.addEventListener("goal.verified", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && sessionId && d.session !== sessionId) return;
    push("✓ goal verified — the independent check passed"); loadGoal(); _goalVerdictFoot(true);
    // 2026-12-13 (operator: the goal verdict belongs in the chat thread too, as an
    // expandable verifier row): the live row carries the event's detail.
    _goalVerdictRow([...document.querySelectorAll("#log .msg.ai")].pop(), true, d); });
  // F (2026-12-13): the NOT-verified end — the plan is complete but the check failed.
  // Say it in the chat (the goal bar carries the detail); a silent pause is unreadable.
  es.addEventListener("goal.unverified", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && sessionId && d.session !== sessionId) return;
    // 2026-12-13 (operator: "the coherence of the message given w.r.t. goal
    // annulment"): say WHAT the independent check could not confirm, in the same
    // line — the missing items are exactly where the agent must continue.
    const miss = (d.missing || []).filter(Boolean);
    push("⚠ goal NOT verified — " + (miss.length
      ? "the check could not confirm: " + miss.slice(0, 3).join(" · ")
        + (miss.length > 3 ? " · +" + (miss.length - 3) + " more" : "")
      : "the plan is complete, the check failed (see the goal bar)"));
    loadGoal(); _goalVerdictFoot(false);
    // 2026-12-13: the NOT-verified expandable row, with WHAT the check could not confirm.
    _goalVerdictRow([...document.querySelectorAll("#log .msg.ai")].pop(), false, d); });
  es.addEventListener("model.runaway", e => { const d = JSON.parse(e.data);
    push(`⚠ runaway: model repetition stopped (${d.model || "?"})`); });
  es.addEventListener("agent.control", e => { const d = JSON.parse(e.data);
    if (d.action) push(`🎛 run ${d.run || ""} → ${d.action} (${d.status || ""})`); });
  es.addEventListener("context.compact", e => { const d = JSON.parse(e.data);
    if (d.session && sessionId && d.session !== sessionId) return;
    compactBarClear(d.session);
    const kind = d.summary === "llm" ? ("llm:" + (d.summarizer || "?")) : (d.summary || "—");
    const org = d.origin ? (" · " + d.origin) : "";
    const _sz = (typeof d.tokens_before === "number")
      ? (" · " + _shortTok(d.tokens_before) + " \u2192 " + _shortTok(d.tokens_after) + " tok")
      : (" · " + d.tokens_after + " tok");
    push(`🗜 compact (${d.origin || "auto"}): ${d.compacted} msgs · ${kind}${_sz}${org}`);
    // JAG-431q: loadHistory APPENDS to #log — clear first or the whole chat doubles.
    $("log").innerHTML = ""; _resetChatTree(); loadHistory(); loadCtx();
    // 2026-12-08: the compaction is OVER and the transcript has been repainted — the one
    // safe moment to release the session and let a message typed meanwhile go out.
    compactionEnd(d.session); });
  es.addEventListener("context.auto_compact", e => { const d = JSON.parse(e.data);
    if (d.session && sessionId && d.session !== sessionId) return;
    compactBarClear(d.session);
    const _sz = (typeof d.before === "number")
      ? (" · " + _shortTok(d.before) + " \u2192 " + _shortTok(d.after) + " tok") : "";
    push(`🗜 auto-compact: trigger ${d.pct}% (target ${d.target_pct}%) · ${d.compacted} msgs${_sz}`);
    // JAG-431q: same — an AUTO-compaction used to duplicate the rendered chat.
    $("log").innerHTML = ""; _resetChatTree(); loadHistory(); loadCtx();
    // 2026-12-08: same door as the manual one. During an auto-compaction a TURN is
    // already live (turnSSE is set by the send that started it), so the flush is a
    // no-op there by its own guard — this is for a compaction nobody in this tab began.
    compactionEnd(d.session); });
  es.addEventListener("session.cleared", e => { const d = JSON.parse(e.data);
    push("🧹 session cleared"); _repaintClearedSession(d && d.session); });
  es.addEventListener("session.renamed", e => { loadSessions(); });
  // JAG-431r8: a Turn.N title/summary written by the agent (the `chapters` tool)
  // now repaints the group labels/summaries LIVE — it used to need a reload.
  es.addEventListener("threads.updated", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    if (d.session && sessionId && d.session !== sessionId) return;
    loadThreadTitles(d.session || sessionId).then(applyThreadTitles); });
  // The background 🏷 run closes here: totals (or the honest "the model summarised
  // nothing" — a copy of the prompt is never stored).
  es.addEventListener("threads.naming", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    setNaming(d.session || sessionId, true); });
  es.addEventListener("threads.named", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    setNaming(d.session || sessionId, false);
    if (d.session && sessionId && d.session !== sessionId) return;
    loadThreadTitles(d.session || sessionId).then(applyThreadTitles);
    if (d.error) { toast("🏷 naming failed: " + d.error, "err"); return; }
    if (d.remaining > 0) {
      toast("🏷 named " + (d.titled || 0) + " · " + d.remaining
            + " still untitled (the model returned no summary)", "warn"); return;
    }
    toast("🏷 named " + (d.titled || 0) + " Turn.* group(s)"
          + (d.model ? " · " + String(d.model).split("/").pop() : ""), "ok"); });
  es.addEventListener("context.built", e => { const d = JSON.parse(e.data);
    push(`📊 context: ${d.final_tokens}/${d.budget_tokens} tok`); loadCtxSoon(); });
  es.addEventListener("session.created", e => { const d = JSON.parse(e.data); push("🗂 session created"); loadSessions(); });
  es.addEventListener("session.deleted", e => { const d = JSON.parse(e.data);
    if (d.session) _forgetTodoOpenState(d.session);
    if (d.session) _forgetChatScrollState(d.session);
    push("🗂 session deleted"); loadSessions(); });
  // JAG-2.8: agent metadata changes (reports_to, role, model, etc.) hot-reload the rail
  es.addEventListener("agent.updated", e => { loadSessions(); });
  es.addEventListener("agent.released", e => { const d = JSON.parse(e.data); push("🔓 agent released"); loadSessions(); });
  // Q1: a scaffolded/promoted/removed Matrix tool changes the tool catalogue —
  // re-render Settings > Tools live instead of waiting for a manual reopen.
  // configPanel shows the tools panel iff renderTools ran on it (marker flag).
  es.addEventListener("tools.changed", () => { const p = $("configPanel"); if (p && p._approvalMode !== undefined) api("GET", "/api/tools").then(d => renderTools(p, d)).catch(() => {}); });
  // JAG-465: a suspended/backgrounded tab receives no feed events at all. Re-read the
  // durable state when it becomes visible again, so returning to the tab shows the
  // real state without a manual reload.
  document.addEventListener("visibilitychange", () => { if (!document.hidden) _resyncDurable(); });
  es.addEventListener("plan.update", () => { push("🗺 plan updated"); loadPlan(); });
  es.addEventListener("tasks.update", () => push("✓ legacy tasks board updated"));
  es.addEventListener("agent.start", e => { const d = JSON.parse(e.data || "{}"); push("⚡ agent: " + (d.goal || "").slice(0, 60)); });
  es.addEventListener("agent.finish", () => push("🏁 agent finished"));
  es.addEventListener("prm.feedback", e => { const d = JSON.parse(e.data || "{}"); push("📉 verify: score " + d.score + " — " + (d.feedback || "").slice(0, 90)); });
  es.addEventListener("approval.request", e => { const d = JSON.parse(e.data); loadApprovals(); const _s = d.session || d.run; if (!_s || _s === sessionId) approvalCard(d); });
  es.addEventListener("approval.auto", e => { const d = JSON.parse(e.data); push("✓ auto-approved: " + (d.summary || "").slice(0, 50)); });
  es.addEventListener("chat.steer", e => { const d = JSON.parse(e.data); push("🎯 steer: " + (d.text || "").slice(0, 60)); });
  es.addEventListener("tool.result", e => { const d = JSON.parse(e.data);
    const bits = [d.tool, (d.exit_code != null ? "exit=" + d.exit_code : ""), (d.backend ? "backend=" + d.backend : ""), (d.ok === false ? "FAILED" : "")].filter(Boolean);
    push("🛠 " + bits.join(" ")); });
  es.addEventListener("tool.blocked", e => { const d = JSON.parse(e.data); push("✕ blocked " + d.tool + ": " + (d.reason || "").slice(0, 50)); });
  // JAG-128B finalfix: the `improve` tool's publish carries NO `session`, so the
  // fan-out reaches ONLY /api/feed subscribers. The card must be wired HERE, or it
  // stays unreachable (the chat listener never sees it).
  es.addEventListener("improve.proposal", e => { const d = JSON.parse(e.data); loadApprovals(); if (!d.session || d.session === sessionId) improveCard(d); loadImprovement(); });
  // JAG-449: the nudge no longer prints a chat bubble — the operator could not ACT
  // on it there ("I can't do anything with that"). It is a global artifact view,
  // so it now refreshes the Settings ▸ Improvement panel and shows a short toast
  // that points there instead of cluttering the transcript.
  es.addEventListener("improve.nudge", e => {
    const d = JSON.parse(e.data); if (d.session && d.session !== sessionId) return;
    loadImprovement();
    const n = (d.wrote || []).length;
    if (n) toast("self-improvement: " + n + " artifact(s) written — see Settings ▸ Improvement");
  });
  es.addEventListener("agent.paused", () => push("⏸ run paused"));
  es.addEventListener("agent.aborted", () => push("✕ run aborted"));
  // JAG-431r4b: the duplicate agent.control listener removed — connectFeed already
  // registered one at the top; every event printed TWO feed rows (and this copy
  // printed "🎛 undefined → undefined" when action/status were absent).
}
let _ctxT;
function loadCtxSoon() { clearTimeout(_ctxT); _ctxT = setTimeout(loadCtx, 300); }

/* ---- mobile tabs / drawer ----
   JAG-381: the bottom tab bar must drive the SAME mechanism the desktop panel
   toggles use (`body.show-left` / `body.show-right`) — NOT the legacy `#aside.open`.
   Before this, tapping "sessions" only added `#aside.open` + `#backdrop.show`: the
   backdrop dimmed the screen, but `[data-col="sessions"]{display:none}` (mobile base)
   still won because only `body.show-left #aside` re-shows the drawer — so the drawer
   never appeared and the resize grip (also gated on `body.show-left`) never existed.
   `sessions` -> left drawer; `tasks`/`context`/`git`/`feed` -> right inspector drawer with
   the matching section focused; a second tap on the active tab (or `chat`) closes. */
const _MOBILE_TABS = {
  sessions: { side: "left" },
  tasks:    { side: "right", insp: "plan" },
  context:  { side: "right", insp: "context" },
  // 2026-12-10 (operator): the phone bar carries Source Control too — `git`
  // passes through focusInsp unchanged, no inspector change needed.
  git:      { side: "right", insp: "git" },
  feed:     { side: "right", insp: "feed" },
  // 2026-12-16 (operator: "how to open the editor? it's not intuitive"): the editor
  // is a DOCK, not a drawer — it has no inspector section, so the tab drives the ONE
  // existing toggle (SparkEditorToggle) instead of opening a side panel.
  editor:   { dock: true },
};
function _setTabbarActive(name) {
  document.querySelectorAll("#tabbar button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
}
function _closeDrawers() {
  document.body.classList.remove("show-left", "show-right");
  const bd = $("backdrop"); if (bd) bd.classList.remove("show");
}
function openTab(name) {
  // 2026-12-21 (operator, phone screenshots): a panel opened from the strip
  // above the message box (tasks/files/queue/background/goal) stayed painted
  // over the next sheet — the borrowed #csBody is an absolute dropup (z70)
  // inside the chat column, so the inspector drawer slid under it and the
  // panel could only be closed by returning to chat and re-tapping its icon.
  // A sheet switch IS a page switch: drop the sessions chrome through the ONE
  // existing closer (the same helper showControl/showMarket/showArtifacts
  // use), so the panel is CLOSED (borrowed node returned home), not hidden.
  try { _closeSessionsChrome(); } catch (_) {}
  // 2026-12-30 (operator: on mobile the 'sessions' bottom tab "does not work and does not
  // show sessions when you are NOT inside a chat thread — after 'Reset all chats', or while
  // the Control/Artifacts/Market page is up"). #tabbar is body chrome now (index.html), so
  // the bar itself is reachable on every page — but those three pages own the row and keep
  // #app out of reach (`inert` on Control, `display:none` on Artifacts/Market), so a drawer
  // opened from here had nowhere to paint. Tapping a tab IS a page switch: come back to the
  // Sessions page through the ONE existing door first.
  if (document.body.classList.contains("control-on")
      || document.body.classList.contains("artifacts-on")
      || document.body.classList.contains("market-on")) {
    try { showSessions(); } catch (_) {}
  }
  const btn = document.querySelector('#tabbar button[data-tab="' + name + '"]');
  const wasActive = !!btn && btn.classList.contains("active");
  // 2026-12-27: capture the drawer state BEFORE `_closeDrawers()` hides both, so the
  // fold reset below is driven by a real hidden->shown transition and never by a
  // same-state repaint.
  const leftWasShown = document.body.classList.contains("show-left");
  _closeDrawers();
  if (name === "chat" || wasActive) { _setTabbarActive("chat"); _settleHandles(); return; }
  _setTabbarActive(name);
  const t = _MOBILE_TABS[name];
  if (t && t.dock) {
    // the editor tab: the ONE existing hand-off (SparkEditorToggle), drawers stay closed
    if (typeof window.SparkEditorToggle === "function") window.SparkEditorToggle();
    _setTabbarActive("chat");
    _settleHandles();
    return;
  }
  if (t) {
    // 2026-12-27: the phone tab bar is a second door onto the sessions rail — a
    // stepped fold left from an earlier gesture must not blank the drawer it opens.
    if (t.side === "left" && !leftWasShown) _railLevelReset();
    // 2026-12-30 (same report): the rail may have been rendered while the session list was
    // emptied by a reset-all — re-read it as the drawer opens so the tab shows the CURRENT
    // list instead of the one painted before the wipe.
    if (t.side === "left") loadSessions();
    document.body.classList.add(t.side === "left" ? "show-left" : "show-right");
    const bd = $("backdrop"); if (bd) bd.classList.add("show");
    if (t.insp) focusInsp(t.insp);
  }
  _settleHandles();
}
function closeAside() { _closeDrawers(); _setTabbarActive("chat"); }

// M3: module exports
export { turnSSE, _streamedDone, runningSessions, _runningEpoch, _runningSeen, namingSessions, _namingEpoch, _namingSeen, setNaming, _namingBtn, UNREAD_KEY, _loadUnread, _saveUnread, doneSessions, setRunning, reconcileRunning, _cbSince, _cbTimer, _ctxOver, _cbPaint, _statusBarShow, compactBarShow, compactBarClear, _actSet, _actProgress, _actIdle, _actClear, _actSeed, _actSummary, _actIsWait, _actWaitLabel, _actText, _actIsStuck, compactionBegin, compactionEnd, compactionActive, composerBusy, composerDraft, sendOrStop, refreshSendBtn, markDone, clearDone, updateDoneTitle, showDoneToast, _runsData, renderRuns, _runsRow, _renderRunsBody, _placeRunsPanel, openRunsPanel, closeRunsPanel, toggleRunsPanel, _wireRunsPanel, _lastFrame, _resumeIdFor, attachTurn, _resumeTurnFromFeed, attachIfRunning, reconcileTurn, settleLostStream, reconcileAllTurns, stopRun, _feedN, _turnChannels, _pendingTurnChannels, _turnChannel, _adoptTurnChannel, _dispatchTurnEvent, _TURN_FEED_KINDS, _rebuildOnFeedDone, _FEED_REFRESH, _feedReplay, _resyncDurable, loadRunning, _feedWatch, _buildWatchStarted, _orbitFeedSubscribers, _orbitFeedConnected, _isOrbitFrame, _orbitFeedBroadcast, _bridgeOrbitFeed, _startBuildWatch, connectFeed, _ctxT, loadCtxSoon, _MOBILE_TABS, _setTabbarActive, _closeDrawers, openTab, closeAside, _setCtxOver, _renderGoalVerdict};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setCtxOver(v) { _ctxOver = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { closeAside, loadRunning, openTab, sendOrStop });
