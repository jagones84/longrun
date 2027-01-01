/* 2026-11-16: tool labels/icons — the Trae-shaped rows. Keys are the CANONICAL
   names the dispatcher hands the UI (`web.search`, not `web`), plus the legacy
   namespace spellings so an old card still renders. An unknown tool falls back
   to its raw name and a dot, so a new Matrix tool never breaks the row. */

// M3: cross-module imports
import { $, _fullJ, curAns, curThink, sessionId, setCurThink, setCurAns, _linkJobs, _linkJobsIn, _wireJobChips } from './01-core.js';
import { _activeScope, _logAppend, _nowLast, _openSessionAt, _placeWork, _updateNowBar, _xlinkBtn, cursorEl, _setNowLast, setCursorEl, _setActiveScope, _turnGroup } from './02-chat-todos.js';
import { _nearBottom, _pinLogBottom, _setStick, _stick, itemCopyBtn, scroll, updateJump, who } from './03-pwa.js';
import { _turnDurLabel, flushThink } from './05-transcript.js';
import { api, send } from './08-slash-send.js';
import { loadHistory } from './10-session-actions.js';
import { graph, _showJobThread } from './13-plan-goal.js';
import { refreshSendBtn } from './15-feed.js';
import { esc } from './19-knowledge-docs.js';
import { _attr, _toolFilePath, showDiff, _setDiffScope } from './20-git.js';
import { _mdRaf, _readable, appendAnswer, openInEditor, renderAnswerBubble, _setMdRaf} from './21-diff-markdown.js';
import { _growInp, _renderCmdChips } from './23-layout-boot.js';

const TOOL_SVG = {
  read: '<svg viewBox="0 0 20 20"><path d="M11.5 2.75H5.75a1 1 0 0 0-1 1v12.5a1 1 0 0 0 1 1h8.5a1 1 0 0 0 1-1V6.5z"/><path d="M11.5 2.75V6.5h3.75"/></svg>',
  edit: '<svg viewBox="0 0 20 20"><path d="M11.5 2.75H5.75a1 1 0 0 0-1 1v12.5a1 1 0 0 0 1 1h8.5a1 1 0 0 0 1-1V6.5z"/><path d="M11.5 2.75V6.5h3.75M9 14.5l4.5-4.5 1.75 1.75-4.5 4.5L8.5 17z"/></svg>',
  folder: '<svg viewBox="0 0 20 20"><path d="M2.75 5.75h5l1.5 2h7.5v7.5a1 1 0 0 1-1 1h-12a1 1 0 0 1-1-1z"/></svg>',
  search: '<svg viewBox="0 0 20 20"><circle cx="9" cy="9" r="5.25"/><path d="M12.75 12.75L17 17"/></svg>',
  globe: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M3 10h14M10 3c2.2 2.2 2.2 11.8 0 14M10 3c-2.2 2.2-2.2 11.8 0 14"/></svg>',
  page: '<svg viewBox="0 0 20 20"><path d="M11.5 2.75H5.75a1 1 0 0 0-1 1v12.5a1 1 0 0 0 1 1h8.5a1 1 0 0 0 1-1V6.5z"/><path d="M11.5 2.75V6.5h3.75M7.5 10.5h5M7.5 13.5h5"/></svg>',
  term: '<svg viewBox="0 0 20 20"><rect x="2.75" y="3.75" width="14.5" height="12.5" rx="1.5"/><path d="M6 8l2.25 2L6 12M10 12.5h4"/></svg>',
  branch: '<svg viewBox="0 0 20 20"><circle cx="5.5" cy="4.5" r="1.75"/><circle cx="5.5" cy="15.5" r="1.75"/><circle cx="14.5" cy="7.5" r="1.75"/><path d="M5.5 6.25v7.5M14.5 9.25c0 3-3 2.5-6 4"/></svg>',
  grid: '<svg viewBox="0 0 20 20"><rect x="3" y="3" width="5.5" height="5.5" rx="1"/><rect x="11.5" y="3" width="5.5" height="5.5" rx="1"/><rect x="3" y="11.5" width="5.5" height="5.5" rx="1"/><rect x="11.5" y="11.5" width="5.5" height="5.5" rx="1"/></svg>',
  task: '<svg viewBox="0 0 20 20"><path d="M4 10.5l3 3 9-8"/></svg>',
  alert: '<svg viewBox="0 0 20 20"><path d="M10 3l7 13H3z"/><path d="M10 8v3.5M10 13.5v.5"/></svg>',
  dot: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="3.25"/></svg>',
  // 2026-11-22 round 169: the two row glyphs TRAE gives every line a transcript needs.
  thought: '<svg viewBox="0 0 20 20"><path d="M4 4.75h12v7.5H9.5L6.25 15.5v-3.25H4z"/><path d="M7.25 8.5h.5M9.75 8.5h.5M12.25 8.5h.5"/></svg>',
  inbox: '<svg viewBox="0 0 20 20"><path d="M3.25 11.5h3l1.5 2h4.5l1.5-2h3v4a1 1 0 0 1-1 1h-11.5a1 1 0 0 1-1-1z"/><path d="M4.25 11.5 6.5 3.75h7l2.25 7.75"/></svg>'
};
function _baseName(p) {
  p = String(p || "").replace(/\\/g, "/");
  return p.split("/").filter(Boolean).pop() || p;
}
function _hostOf(u) {
  try { return new URL(String(u || "")).hostname.replace(/^www\./, ""); }
  catch (e) { return String(u || "").replace(/^https?:\/\//, "").split("/")[0].replace(/^www\./, ""); }
}
function _argsObj(args) {
  if (typeof args === "string") { try { return JSON.parse(args) || {}; } catch (e) { return {}; } }
  return (args && typeof args === "object") ? args : {};
}
/* 2026-12-03: the card body is READ, not parsed. A delegation used to print as one
   escaped JSON line; the writer, the job and the brief are what a human checks, so they
   are shown as text — the full brief VERBATIM (nothing dropped, only moved behind the
   click that opens the card). Every other tool keeps the plain input line. */
function _toolArgsText(tool, args) {
  const t = String(tool || "");
  const a = _argsObj(args);
  // 2026-12-09 (operator: a batched delegation rendered as ONE escaped
  // `input: {"calls":[…]}` blob): a `batch` card had NO branch here, so every
  // delegation inside it was invisible. The batch payload IS a list of the SAME
  // items the `dispatch`/`subagent` branch already knows how to read, so each
  // member is rendered by that ONE formatter — never a second one.
  if (t === "batch") {
    const items = Array.isArray(a.calls) ? a.calls : (Array.isArray(a.tool_calls) ? a.tool_calls : []);
    const rows = items.map((it, i) => {
      const o = _argsObj(it);
      const sub = String(o.tool || o.action || "call").trim();
      const inner = _toolArgsText(sub, o.args != null ? o.args : o);
      return (i + 1) + ". " + sub + "\n" + inner;
    });
    return rows.length ? rows.join("\n\n") : "input: " + JSON.stringify(args);
  }
  if (t === "dispatch" || t === "subagent") {
    const rows = [];
    const to = String(a.agent || a.name || a.role || "").trim();
    if (to) rows.push("to: " + to + (a.job ? "  \u00b7  job " + a.job : ""));
    const brief = String(a.aim || a.goal || "");
    if (brief) rows.push("brief:\n" + brief);
    return rows.length ? rows.join("\n\n") : "input: " + JSON.stringify(args);
  }
  // AgentCall args read like the verbs they fuse: launch shows workers first
  // (a list, not one name), steer shows the target + message, read/stop the
  // agent, wait the job or message id. New branches, shared look.
  if (t === "graph.agentcall" || t === "agentcall.launch") {
    const rows = [];
    const ws = Array.isArray(a.agents) ? a.agents.filter(Boolean).map(String)
      : (a.agent ? [String(a.agent)] : []);
    if (ws.length) rows.push("to: " + ws.join(", ") + (a.job ? "  \u00b7  job " + a.job : ""));
    const brief = String(a.aim || a.goal || "");
    if (brief) rows.push("brief:\n" + brief);
    return rows.length ? rows.join("\n\n") : "input: " + JSON.stringify(args);
  }
  if (t === "agentcall.steer") {
    const rows = ["to: " + String(a.agent || a.to || "?")];
    if (a.message || a.text) rows.push("message:\n" + String(a.message || a.text));
    return rows.join("\n\n");
  }
  if (t === "agentcall.read" || t === "agentcall.stop") {
    return "agent: " + String(a.agent || a.to || "?");
  }
  if (t === "agentcall.wait") {
    return "wait: " + String(a.job || a.message_id || "?");
  }
  return "input: " + (typeof args === "string" ? args : JSON.stringify(args));
}
function _toolUI(tool, args) {
  const t = String(tool || "tool");
  const a = _argsObj(args);
  if (t === "web" || t.startsWith("web.")) {
    const isOpen = t === "web.fetch" || a.action === "fetch" || a.url || a.urls;
    if (isOpen) {
      const u = a.url || (Array.isArray(a.urls) ? a.urls[0] : "");
      return { icon: TOOL_SVG.page, label: "Opened " + (_hostOf(u) || "page") };
    }
    const q = a.query || (Array.isArray(a.queries) ? a.queries[0] : "");
    const n = Array.isArray(a.queries) ? a.queries.length : 0;
    return { icon: TOOL_SVG.globe,
             label: "Searched Web" + (q ? ' "' + q + '"' : "") + (n > 1 ? " (+" + (n - 1) + ")" : "") };
  }
  // 2026-11-22 (operator): only the FILE NAME is italic — the verb stays normal text.
  if (t === "fs.read") return { icon: TOOL_SVG.read, verb: "Read", file: _baseName(a.path) };
  if (t === "fs.write") return { icon: TOOL_SVG.edit, verb: "Wrote", file: _baseName(a.path) };
  if (t === "fs.edit") return { icon: TOOL_SVG.edit, verb: "Edited", file: _baseName(a.path) };
  if (t === "glob" || t === "glob.list") return { icon: TOOL_SVG.folder, label: "Listed " + (_baseName(a.path || a.pattern) || ".") };
  if (/^(grep|search)/.test(t)) return { icon: TOOL_SVG.search, label: "Searched files" + (a.query || a.pattern ? ' "' + (a.query || a.pattern) + '"' : "") };
  if (t === "shell" || t === "shell.exec") return { icon: TOOL_SVG.term, label: "Command executed" };
  // 3e8386539bc2: a subagent carries its brief as `aim` (a dispatch carries the target
  // `agent`), so the delegated step names WHO or WHAT it handed off.
  // 2026-12-03 (operator, screenshot: "the dispatch tool shall not show all of that …
  // only clicking on it as other tools will show"): the WHOLE aim used to be the row
  // label, so one delegation wrapped into a wall of text in the transcript. A row is ONE
  // line in every harness: name the target + the brief's first line (≤ 64 chars); the
  // complete brief stays in the card body, behind the same click as any other tool.
  if (t === "dispatch" || t === "subagent") {
    const _who = String(a.agent || a.name || a.role || "").trim();
    const _b = String(a.aim || a.goal || "").split("\n")[0].trim();
    const _brief = _b.length > 64 ? _b.slice(0, 63).trimEnd() + "\u2026" : _b;
    // One-line anatomy (599a3c26c04d): `Delegated to <AGENT> · <brief…>` — the job
    // rides at the END so the row still opens with agent + brief; the teammate
    // session stays one click away (the ↗ open cross-link), never in the row.
    const _job = String(a.job || "").trim();
    return { icon: TOOL_SVG.branch,
      label: (t === "dispatch" ? "Delegated" : "Subagent")
        + (_who ? " to " + _who : "")
        + (_brief ? " \u00b7 " + _brief : "")
        + (_job ? " \u00b7 " + _job : "") };
  }
  if (t === "sessions.reset") return { icon: TOOL_SVG.alert, label: "Reset session" + (a.session || a.to ? " " + (a.session || a.to) : "") + " \u00b7 new topic only, aborts running turn" };
  if (t === "sessions.stop") return { icon: TOOL_SVG.alert, label: "Stopped " + (a.session || a.to || "session") + " \u00b7 halt, transcript kept" };
  if (t === "sessions.send") return { icon: TOOL_SVG.inbox, label: "Sent to " + (a.session || a.to || "?") + " \u00b7 steer if busy, new turn if idle" };
  if (t === "sessions.compact") return { icon: TOOL_SVG.task, label: "Compacted " + (a.session || a.to || "session") };
  if (t === "job.get" || t === "job.create" || t === "job.dispatch") return { icon: TOOL_SVG.task, label: t + (a.job ? " " + a.job : "") };
  if (t === "graph.dispatch") return { icon: TOOL_SVG.branch, label: "Graph run" + (a.id ? " " + a.id : "") + (a.job ? " · " + a.job : "") + " · queued/steer if busy, new turn if idle" };
  // AgentCall (graph.agentcall): the top rendering fuses the best of every launch card —
  // the one-line anatomy of dispatch (who + first brief line ≤ 64 chars, job at the END),
  // the delivery mode of graph.dispatch, the worker COUNT up front. Nothing else touched.
  if (t === "graph.agentcall" || t === "agentcall.launch") {
    const _ws = Array.isArray(a.agents) ? a.agents.filter(Boolean).map(String)
      : (a.agent ? [String(a.agent)] : []);
    const _b = String(a.aim || a.goal || "").split("\n")[0].trim();
    const _brief = _b.length > 64 ? _b.slice(0, 63).trimEnd() + "\u2026" : _b;
    const _job = String(a.job || "").trim();
    return { icon: TOOL_SVG.branch,
      label: "AgentCall \u00b7 " + _ws.length + " worker" + (_ws.length === 1 ? "" : "s")
        + (_ws.length ? " (" + _ws.slice(0, 4).join(", ") + (_ws.length > 4 ? ", \u2026" : "") + ")" : "")
        + (_brief ? " \u00b7 " + _brief : "")
        + (_job ? " \u00b7 " + _job : "")
        + " \u00b7 queued/steer if busy, new turn if idle" };
  }
  // AgentCall lifecycle verbs: same one-line shapes as the verbs they fuse —
  // steer reads like a send, stop like a stop, read/wait name their target.
  if (t === "agentcall.steer") return { icon: TOOL_SVG.inbox, label: "Sent to " + (a.agent || a.to || "?") + " \u00b7 steer if busy, new turn if idle" };
  if (t === "agentcall.read") return { icon: TOOL_SVG.search, label: "AgentCall read \u00b7 " + (a.agent || "?") };
  if (t === "agentcall.wait") return { icon: TOOL_SVG.search, label: "AgentCall wait \u00b7 " + (a.job || a.message_id || "?") };
  if (t === "agentcall.stop") return { icon: TOOL_SVG.alert, label: "AgentCall stop " + (a.agent || a.to || "") + " \u00b7 halt, transcript kept" };
  if (t === "graph.start") return { icon: TOOL_SVG.branch, label: "Graph start" + (a.id ? " " + a.id : "") + " · founds agents, dispatches nothing" };
  if (t === "graph.plan") return { icon: TOOL_SVG.task, label: "Graph plan" + (a.id ? " " + a.id : "") };
  if (t === "graph.status") return { icon: TOOL_SVG.search, label: "Graph status" + (a.id ? " " + a.id : "") };
  if (t === "graph.cleanup" || t === "graph.cancel") return { icon: TOOL_SVG.task, label: (t === "graph.cleanup" ? "Graph cleanup " : "Graph cancel ") + (a.id || "") };
  if (t === "model.attempt") return { icon: TOOL_SVG.alert,
    label: "Model attempt · " + (a.mode || "no answer")
      + (a.model ? " · " + String(a.model).split("/").pop() : "") };
  if (t.startsWith("matrix")) return { icon: TOOL_SVG.grid, label: "Matrix · " + t.split(".").pop() };
  if (t.startsWith("todo.")) return { icon: TOOL_SVG.task, label: t };
  return { icon: TOOL_SVG.dot, label: t };
}
/* The row label: a file operation puts its verb in normal text and ONLY the file name
   in the tool tint + italic; every other tool keeps its plain label. */
function _toolNameHTML(ui) {
  if (ui && ui.file !== undefined) {
    const file = String(ui.file || "");
    // A live card can exist for one frame before its args arrive (no path yet): show the
    // verb alone rather than a dangling italic gap.
    return esc(ui.verb || "") + (file ? ' <i class="tc-file">' + esc(file) + "</i>" : "");
  }
  return esc((ui && ui.label) || "tool");
}
/* --- turn header, tally, sources, citations (2026-11-16) -------------------- */
let _turnT0 = 0, _turnElapsed = 0, _turnTimer = null, _turnHeadEl = null;
let _turnCounts = {}, _turnCards = [], _citeIndex = {};
/* 2026-12-26 (operator: "the turn time … resets at restart … shall be continuous"):
   the turn's ORIGINAL start instant, published by the server (`chat.run.started_ts`
   and `/api/chat/live`), keyed by session. Without it the clock could only open at
   the page-load instant, so a restarted+resumed turn read "Worked for 3s". Seconds
   (server `time.time()`), converted to ms when it becomes `_turnT0`. */
let _turnOrigins = {};
const _TALLY_LABEL = {
  read: ["file read", "files read"], edit: ["file edited", "files edited"],
  list: ["folder listed", "folders listed"], search: ["search", "searches"],
  cmd: ["command", "commands"], web: ["web search", "web searches"],
  open: ["page opened", "pages opened"], delegate: ["delegation", "delegations"],
  other: ["step", "steps"]
};
function _toolClass(t) {
  t = String(t || "");
  if (t === "fs.read") return "read";
  if (t === "fs.write" || t === "fs.edit") return "edit";
  if (t === "glob" || t === "glob.list") return "list";
  if (/^(grep|search)/.test(t)) return "search";
  if (t === "shell" || t === "shell.exec") return "cmd";
  if (t === "web" || t === "web.search") return "web";
  if (t.startsWith("web.")) return "open";
  if (t === "dispatch" || t === "subagent") return "delegate";
  return "other";
}
function _turnStart(anchor) {
  // 2026-12-16 (operator: "it seems it resets also"): a turn that is ALREADY open
  // owns its clock. A mid-turn bubble (a steer/echo, a duplicate `chat.run`) used to
  // zero `_turnT0`/`_turnElapsed`/`_turnCounts` under a header that kept painting —
  // the observed mid-turn RESET. Only a replay rebuilds its own per-turn clocks:
  // `_historyReplaySession === sessionId` marks the replay's own turn boundary.
  if (_turnT0 && _historyReplaySession !== sessionId) return false;
  if (_historyReplaySession !== sessionId) _turnHold = null;   // a real new turn: no stale hold
  // 2026-12-26: open the clock at the turn's KNOWN origin when the server published
  // one (a restart-resumed turn, or a re-attached mid-turn): the header shows the
  // WHOLE-turn total instead of restarting at the page-load instant. No known
  // origin (a fresh own-send turn) keeps the wall-clock origin.
  const _o = _turnOrigins[sessionId];
  _turnT0 = _o ? _o * 1000 : Date.now();
  _turnElapsed = 0; _turnCounts = {}; _turnCards = [];
  _liveTurnSid = sessionId;   // 2026-12-17: the open clock belongs to THIS session
  // Citations are resolved per TURN: a turn's cards are rendered before its
  // answer, and reusing one session-wide index would let an old answer resolve
  // `[w1]` to a newer hit after a process restart (the tool counter restarts too).
  _citeIndex = {};
  _turnHeadEl = null; _turnAnchor = anchor || null;
  // 2026-12-14 (operator: a finished turn must never be re-timed — a NEW turn
  // object per turn): tag the anchor bubble so this turn OWNS it. `_turnBegin`
  // gives a later continuation turn its own turn only at an UNOWNED user bubble,
  // so a stray `chat.run` echoing the SAME message can never re-anchor a bubble
  // that already started a turn.
  if (_turnAnchor && _turnAnchor.dataset) _turnAnchor.dataset.turnAnchored = "1";
  if (_turnTimer) { clearInterval(_turnTimer); _turnTimer = null; }
  return true;
}
/* 2026-12-14 (operator: "reset means another session turn has started … a NEW
   'worked for' object shall be created in chat session!!! not remain the same and
   reset time"): every turn gets its OWN turn group. The operator's own send calls
   `_turnStart` at the user message (`who`), but a turn this tab did NOT begin — a
   verifier, a job, a teammate, a harness CONTINUE — has no such call. Before, such
   a turn adopted the PREVIOUS turn's frozen header: `_turnEnd` then wrote the new
   duration into it, so the row's "Worked for" RESET instead of a second row
   appearing. `chat.run` is THE turn boundary (exactly one per turn) and is handled
   by both the attached turn stream and the page feed, so `_turnBegin` is the ONE
   door that gives a foreign/continuation turn its own turn group, anchored at its OWN
   user bubble (created by the `chat.user` echo published just before `chat.run`).
   Idempotent: a turn already open (the own-send path) is left alone, and a bubble
   that already started a turn is never re-anchored. */
function _turnBegin() {
  if (_historyReplaySession === sessionId) return;  // replay rebuilds its own groups
  if (_turnT0) return;                              // a turn is already open — idempotent
  let bub = null;
  document.querySelectorAll("#log .msg.user").forEach(b => { bub = b; });  // newest wins
  if (!bub || (bub.dataset && bub.dataset.turnAnchored)) return;           // no fresh boundary
  _turnStart(bub);
  _turnHeadPing();
}
/* 2026-12-26 (operator: "the turn time … resets at restart … shall be continuous"):
   record the turn origin the server published (`chat.run.started_ts` / `/api/chat/live`),
   so a clock that opens later — a replay, a re-attach — starts at the WHOLE turn. */
function _setTurnOrigin(sid, ts) {
  const n = Number(ts);
  if (!sid || !isFinite(n) || n <= 0) return null;
  // 2026-12-27 (turn timer): keep the EARLIEST origin per session — a later
  // chat.run (a mid-turn re-begin) must never move the clock start forward
  // (a 240s turn repainted as 20.0s). _turnEnd deletes the origin, so the
  // next turn still starts fresh.
  const existing = _turnOrigins[sid];
  _turnOrigins[sid] = existing ? Math.min(existing, n) : n;
  _turnRebase(sid);   // the `chat.run` carrying the origin can land AFTER the clock opened
  return _turnOrigins[sid];
}
/* Re-base the OPEN clock of `sid` onto its known origin. Used when the origin lands
   AFTER the clock opened (a mid-turn `chat.run`, a feed resume). No-op without a
   known origin or an open clock. */
function _turnRebase(sid) {
  const o = _turnOrigins[sid];
  if (!o || !_turnT0) return false;
  if ((_liveTurnSid || sessionId) !== sid) return false;   // never re-base another session
  if (o * 1000 >= _turnT0) return false;   // never move the clock start forward (2026-12-27)
  _turnT0 = o * 1000; _turnElapsed = 0;
  if (_turnHeadEl && _turnHeadEl.isConnected) _turnHeadPing(); else _turnPaint();
  return true;
}
let _turnAnchor = null;
/* 2026-12-17 (operator: "the worked for resets mid-turn, and the turn is the SAME"):
   a transcript REBUILD — a mid-turn compaction republishes the whole chat — throws
   the running turn's clock away with the tree it lived in (`_resetChatTree` zeroes
   `_turnT0`) and the replay then re-arms `_turnStart` at the running turn's own
   prompt, so the header restarted at 0s. The clock is HELD here, before the tree
   goes, and handed back to the rebuilt header by `loadHistory` — never to another
   session's rebuild, and only when a real turn was open (no replay in progress). */
let _turnHold = null;
let _liveTurnSid = null;
function _turnClockHold() {
  // Nothing to keep when no turn is open, or when this IS a replay (the replay's
  // own per-turn clocks are what is being built). A second `_resetChatTree` of the
  // SAME rebuild must not clobber the hold the first one took.
  if (!_turnT0 || _historyReplaySession === sessionId) return;
  _turnHold = { sid: _liveTurnSid || sessionId, t0: _turnT0, elapsed: _turnElapsed,
                counts: Object.assign({}, _turnCounts) };
}
function _turnClockRelease(sid) {
  const h = _turnHold;
  // A hold is consumed ONLY by the session that took it: a rebuild for another
  // session must not destroy (or adopt) the clock of a turn still running here.
  if (!h || h.sid !== sid) return false;
  _turnHold = null;
  if (!_turnT0 || !_turnHeadEl) return false;  // no rebuilt header to hand it to
  _turnT0 = h.t0; _turnElapsed = h.elapsed; _turnCounts = h.counts;
  _turnHeadPing();                             // re-arm the 1s clock and repaint the total
  return true;
}
/* A hold left behind by a rebuild that moved to ANOTHER session is stale: the tree
   it measured is gone, so a later replay of the old session must not adopt it. */
function _turnClockDrop() { _turnHold = null; }
function _turnHeadPing() {
  if (!_turnT0) return;
  // 2026-12-14 (operator: one header per turn — the Turn.N group IS the turn, the
  // "Worked for" timer lives IN its header): bind the timer to the turn's OWN
  // group, never the compacted-history head (no timer slots there, no running
  // clock on a summary of the past). The spans ride the group summary (see
  // `_turnGroupNew`); the header row is painted by `_turnPaint`, frozen by `_turnEnd`.
  if (_turnGroup && _turnGroup.isConnected && !_turnGroup.classList.contains("head")) _turnHeadEl = _turnGroup;
  if (!_turnHeadEl || !_turnHeadEl.isConnected) return;
  if (_turnTimer) clearInterval(_turnTimer);
  _turnTimer = setInterval(_turnPaint, 1000);
  _turnPaint();
}
/* The body of the turn: everything the turn emits nests in its OWN group's
   `.tg-kids` — thoughts, tool cards, harness rows, narration, the todo sections
   the turn worked — in time order. The FINAL answer is the one exception: it is
   appended to the group directly (see `_logAppend`), so the reply stays readable
   when the turn is collapsed. `null` once the turn ended or its group left the
   DOM, so a trailing row can never leak into a finished turn. */
function _turnKids() {
  if (!_turnT0 || !_turnHeadEl || !_turnHeadEl.isConnected) return null;
  return _turnHeadEl.querySelector(".tg-kids");
}
/* 2026-12-13 (operator: "gli stream non stanno piu in mezzo ai tool call e thought"). The
   model's NARRATION — the prose it writes to explain a step, painted just before a tool
   card — is agent WORK, not the reply. `_logAppend` sends a non-think `.msg.ai` OUTSIDE the
   fold (that is the answer rule), which clumped every narration row BELOW the work instead
   of interleaving it. So the narration call sites set this ONE-SHOT mark immediately before
   their `who("ai", …)`; `_logAppend` consumes it at the TOP (before any early return, so it
   can never leak to the next append) and folds the row IN with the cards and thoughts. */
let _sayWork = false;
function _markSayWork() { _sayWork = true; }
function _takeSayWork() { const v = _sayWork; _sayWork = false; return v; }
function _turnTallyText() {
  return Object.keys(_turnCounts).map(k => {
    const n = _turnCounts[k], L = _TALLY_LABEL[k] || _TALLY_LABEL.other;
    return n + " " + (n === 1 ? L[0] : L[1]);
  }).join(" · ");
}
function _turnPaint() {
  if (!_turnHeadEl) return;
  const secs = _turnT0 ? ((_turnElapsed || (Date.now() - _turnT0) / 1000)) : _turnElapsed;
  const tw = _turnHeadEl.querySelector(".twork");
  if (tw) tw.textContent = "Worked for " + (_turnDurLabel(secs) || "0s");
  const tl = _turnHeadEl.querySelector(".tally");
  const txt = _turnTallyText();
  if (tl) tl.textContent = txt ? "· " + txt : "";
}
function _turnBump(tool) {
  if (!tool) return;
  const t = String(tool);
  if (t.startsWith("todo.") || t === "model.attempt") return;   // plan bookkeeping / a record, not work
  const k = _toolClass(t);
  _turnCounts[k] = (_turnCounts[k] || 0) + 1;
  if (_turnHeadEl) _turnPaint();
}
function _turnEnd(seconds, fromClock) {
  // 2026-12-15 (operator: "worked for resets mid-turn"): a history/replay fill
  // must never kill a LIVE timer. The replay path passes fromClock=false while
  // a turn is open (_turnT0 set); skipping the global wipe keeps the live clock
  // total for the whole turn. The footers were already painted element-local
  // by _turnFoot before this call, so nothing is lost.
  // 2026-12-16: the guard protects a turn this tab is RUNNING. A replay
  // (`_historyReplaySession === sessionId`) freezes its OWN replayed turn like any
  // other terminal frame — otherwise the last replayed header ticked for ever.
  if (fromClock === false && _turnT0 && _historyReplaySession !== sessionId) return;
  if (_turnTimer) { clearInterval(_turnTimer); _turnTimer = null; }
  const n = Number(seconds);
  if (isFinite(n) && n > 0) _turnElapsed = n;
  else if (fromClock !== false && _turnT0) _turnElapsed = (Date.now() - _turnT0) / 1000;
  // A turn we cannot time AND that ran no counted tool shows no clock — clear
  // the timer spans instead of printing "Worked for 0s" on an old replay. The
  // group itself always stays: it holds the prompt and everything the turn did.
  _turnPaint();
  if (_turnHeadEl) {
    _turnHeadEl.classList.add("frozen");
    if (!(_turnElapsed > 0) && !_turnTallyText()) {
      _turnHeadEl.querySelectorAll(".twork,.tally").forEach(s => { s.textContent = ""; });
    }
  }
  // 2026-12-14 (operator: "the 'worked for XX seconds' … shall not once run cannot
  // reset … a NEW 'worked for' object shall be created … not remain the same and
  // reset time"): the finished turn is FROZEN and DETACHED here. Before, the module
  // kept pointing at the finished fold (`_turnHeadEl`/`_turnAnchor`) and its per-turn
  // counters, so the NEXT turn — a continuation with no user message that never
  // called `_turnStart` — re-used that same fold: `_turnEnd` wrote the new duration
  // into the OLD header (the row the operator saw "reset" from 30s to 5s). Detaching
  // makes the invariant hold: a later turn can never adopt, re-anchor or re-time a
  // finished turn; it must create its own (see `_turnBegin`).
  _turnHeadEl = null; _turnAnchor = null;
  _turnCounts = {}; _turnCards = []; _citeIndex = {};
  _turnT0 = 0; _liveTurnSid = null;
  // 2026-12-26: a finished turn keeps no origin — the NEXT turn must start fresh,
  // never inherit the previous turn's start instant (the "reset" the operator saw).
  delete _turnOrigins[sessionId];
  // a finished turn leaves no clock to hand to a later rebuild (a replay's own
  // per-turn freeze must NOT drop the hold taken before the tree was rebuilt)
  if (_historyReplaySession !== sessionId) _turnHold = null;
}
function _turnAddPayload(payload) {
  if (!payload || typeof payload !== "object") return;
  if (_turnCards.indexOf(payload) < 0) _turnCards.push(payload);
}
function _fav(host) {
  const h = String(host || "").replace(/^www\./, "");
  const ch = (h[0] || "?").toUpperCase();
  let hue = 7;
  for (const c of h) hue = (hue * 31 + c.charCodeAt(0)) % 360;
  const style = "background:hsl(" + hue + ",35%,22%);color:hsl(" + hue + ",70%,78%)";
  return '<span class="fav" style="' + style + '">' + esc(ch) +
    (h ? '<img loading="lazy" referrerpolicy="no-referrer" alt="" src="https://icons.duckduckgo.com/ip3/' +
         encodeURIComponent(h) + '.ico" onerror="this.remove()">' : "") + '</span>';
}
function _webBody(card, payload) {
  const box = card && card.querySelector(".webhits");
  if (!box || !payload) return;
  const rows = [];
  (payload.groups || []).forEach(g => (g.results || []).forEach(r => rows.push(r)));
  (payload.pages || []).forEach(pg => { if (pg && pg.ok) rows.push(pg); });
  if (!rows.length) return;
  box.innerHTML = "";
  rows.forEach((r, i) => {
    const host = r.host || _hostOf(r.url);
    if (r.id) _citeIndex[r.id] = { title: r.title || r.url, url: r.url, host: host };
    const a = document.createElement("a");
    a.className = "webhit"; a.href = String(r.url || ""); a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.title = String(r.snippet || r.url || "");
    a.innerHTML = _fav(host) + "<span>" +
      '<span class="wtitle">' + esc(r.title || r.url || "") + "</span>" +
      '<span class="whost">' + esc(host) + (r.id ? ' <span class="wid">' + esc(r.id) + "</span>" : "") +
        (r.via ? " · " + esc(r.via) : "") + "</span>" +
      (r.snippet ? '<span class="wsnip">' + esc(r.snippet) + "</span>" : "") + "</span>";
    if (i >= 5) a.hidden = true;
    box.appendChild(a);
  });
  if (rows.length > 5) {
    const more = document.createElement("button");
    more.type = "button"; more.className = "webmore";
    more.textContent = "show all " + rows.length + " results";
    more.onclick = (e) => {
      e.stopPropagation();
      const hid = [...box.querySelectorAll(".webhit")].some(x => x.hidden);
      box.querySelectorAll(".webhit").forEach(x => { x.hidden = !hid; });
      more.textContent = hid ? "show fewer" : "show all " + rows.length + " results";
    };
    box.appendChild(more);
  }
}
function _sourcesRows(payloads) {
  const seen = {}, rows = [];
  (payloads || []).forEach(p => {
    if (!p) return;
    (p.pages || []).forEach(pg => {
      if (!pg || !pg.ok || !pg.url || seen[pg.url]) return;
      seen[pg.url] = 1;
      rows.push({ id: "", title: pg.url, url: pg.url,
                  host: pg.host || _hostOf(pg.url), weight: 2 });
    });
    (p.groups || []).forEach(g => (g.results || []).forEach(r => {
      if (!r || !r.url || seen[r.url]) return;
      seen[r.url] = 1;
      rows.push({ id: r.id || "", title: r.title || r.url, url: r.url,
                  host: r.host || _hostOf(r.url), weight: 1 });
    }));
  });
  return rows;
}
function _sourcesEl(rows, answerText) {
  if (!rows || !rows.length) return null;
  const cited = {};
  String(answerText || "").replace(/\[(w\d+)\]/g, (_, id) => { cited[id] = 1; return ""; });
  rows.forEach(r => { r.cited = !!(r.id && cited[r.id]); });
  rows.sort((a, b) => (b.cited - a.cited) || (b.weight - a.weight));
  const det = document.createElement("details");
  det.className = "sources";
  det.innerHTML = "<summary>Sources · " + rows.length + "</summary><div class=\"srclist\"></div>";
  const list = det.querySelector(".srclist");
  rows.slice(0, 8).forEach(r => {
    const row = document.createElement("div");
    row.className = "srcrow" + (r.cited ? " cited" : "");
    row.innerHTML = '<span class="sid">' + esc(r.id || "\u00b7") + "</span>" +
      '<a href="' + esc(r.url) + '" target="_blank" rel="noopener noreferrer">' +
      esc(r.title || r.url) + "</a>" +
      '<span class="shost">' + esc(r.host || "") + "</span>";
    list.appendChild(row);
  });
  if (rows.length > 8) {
    const m = document.createElement("div");
    m.className = "webmore"; m.textContent = "+" + (rows.length - 8) + " more";
    list.appendChild(m);
  }
  return det;
}
function _attachSources(msgEl, answerText) {
  if (!msgEl || msgEl.querySelector(":scope > .sources")) return;
  // Only the turn this tab actually watched owns `_turnCards`; a feed echo of a
  // turn streamed elsewhere must not borrow the previous turn's hits (its own
  // reload rebuilds the block from the persisted cards).
  if (!_turnT0 && !_turnHeadEl) return;
  const el = _sourcesEl(_sourcesRows(_turnCards), answerText);
  if (!el) return;
  const foot = msgEl.querySelector(":scope > .turnfoot");
  if (foot) msgEl.insertBefore(el, foot); else msgEl.appendChild(el);
}
function _resolveCitations(root) {
  if (!root || !Object.keys(_citeIndex).length) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      const p = n.parentElement;
      if (p && p.closest("a, pre, code")) return NodeFilter.FILTER_REJECT;
      return /\[w\d+\]/.test(n.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
    }
  });
  const nodes = []; let n;
  while ((n = walker.nextNode())) nodes.push(n);
  nodes.forEach(node => {
    const txt = node.nodeValue, frag = document.createDocumentFragment();
    const re = /\[(w\d+)\]/g; let m, last = 0;
    while ((m = re.exec(txt))) {
      const hit = _citeIndex[m[1]];
      if (!hit) continue;
      frag.appendChild(document.createTextNode(txt.slice(last, m.index)));
      const a = document.createElement("a");
      a.className = "cite"; a.href = hit.url; a.target = "_blank";
      a.rel = "noopener noreferrer"; a.textContent = m[1];
      a.title = hit.title || hit.url;
      frag.appendChild(a);
      last = m.index + m[0].length;
    }
    if (!last) return;
    frag.appendChild(document.createTextNode(txt.slice(last)));
    node.parentNode.replaceChild(frag, node);
  });
}
/* v1.6.3 (JAG-55): inline tool-call mini-card, coherent with the run graph nodes */
/* v0.8: expandable card (head + args/output body) */
/* 2026-11-22 ROUND 169 (operator: *"basta cliccare sul nome del file nel thread per aprire"*):
   the FILE NAME is the control that opens the thing — the file itself for a read, the diff
   window for an edit/write — while the rest of the row expands the tool's args/output. The
   name is a span inside the disclosure button, so it is a pointer shortcut, never a second
   interactive control (the sibling icon buttons stay the keyboard/AT path — axe rule). */
function _wireToolName(card, tool, args) {
  const nm = card.querySelector(".tc-name");
  const p = _argsObj(args).path || "";
  if (!nm || !p) return;
  nm.dataset.path = p;
  nm.classList.add("tc-link");
  // ROUND 174 (operator: *"se clicco sul file si apre file normale nell'editor. Se clicco sui
  // numeri di linee modificati a destra si apre il pannello diff ok?"*): the NAME is the plain
  // reading of the file — the editor dock, for every tool (read, write, edit) and for a path
  // outside the workspace too. The diff is the STAT's affordance (`+A −D`, right); the two
  // readings no longer share one gesture.
  nm.title = "open " + p;
  if (nm.dataset.wired) return;
  nm.dataset.wired = "1";
  nm.addEventListener("click", e => {
    const path = nm.dataset.path; if (!path) return;
    e.preventDefault(); e.stopPropagation();
    openInEditor(path);
  });
  // 2026-11-22 (operator): *"se clicco proprio dove dice +48 −5 deve aprirsi il diff, non
  // vale più l'espansione"*. The stat is the diff's own affordance, so it opens the SAME
  // window and never toggles the row.
  const st = card.querySelector(".tc-stat");
  if (st && !st.dataset.wired) {
    st.dataset.wired = "1";
    st.classList.add("tc-link");
    st.title = "show the diff for " + p;
    st.addEventListener("click", e => {
      // The EXACT path the tool RECORDED (absolute for a worktree edit), bound on
      // the result; `nm.dataset.path` (the call's args) stays the editor's target.
      // A relative path made the journal resolve by a tail match and open a
      // context-only, zero-change diff (operator, 2026-12-13).
      const path = card.dataset.recpath || nm.dataset.path; if (!path) return;
      e.preventDefault(); e.stopPropagation();
      // `data.ts` is the journal ts of THIS call's entry (set when the result
      // arrives): the card opens its own edit, never the file's whole change.
      // 2026-12-13 (subagent diff parity): a CHILD card's journal lives under
      // the child run id, not the parent session — the SAME `showDiff` is
      // reused, the scope handed over out of band (`_setDiffScope`) so this
      // pinned call keeps its shape.
      _setDiffScope(card.dataset.journal);
      showDiff(path, st.dataset.ts || undefined);
    });
  }
}
const _editStatSeen = new Map();
/* The journal ref the tool result carries (`data.edit`): the ts of THAT write's
   entry, so the card's diff and its +A −D describe one call, not the file. */
function _editRef(data) {
  const e = data && data.data && data.data.edit;
  if (e && typeof e === "object" && e.ts != null) return e;
  // 2026-12-13 (subagent diff parity): replayed child frames carry the ref as
  // a flat `edit` (the persisted trace slice), not under `data`.
  const f = data && data.edit;
  return (f && typeof f === "object" && f.ts != null) ? f : null;
}
/* One diff read per scope+path feeds the row's +A −D (TRAE's edit row), and the SAME
   numbers the diff window shows. A call that reported its own entry paints from it
   and never guesses. Silent on failure: a stat is a bonus, not a gate.
   The journal scope is the parent session by default, the CHILD run id for a
   nested card (`card.dataset.journal`; child edits are journaled under the
   child run). The SAME `showDiff` panel is opened either way — no duplicate. */
function _fillEditStat(card, path, er) {
  const slot = card.querySelector(".tc-stat"); if (!slot || !path) return;
  const scope = card.dataset.journal || sessionId || "";
  if (scope && scope !== sessionId) slot.dataset.scope = scope;
  if (er) {
    slot.dataset.ts = er.ts;
    if (scope) slot.dataset.scope = scope;
    slot.innerHTML = '<span class="add">+' + (er.add || 0)
      + '</span> <span class="del">−' + (er.del || 0) + "</span>";
    return;
  }
  const key = scope + "\u0000" + path;
  const paint = d => {
    if (!d || d.error) return;
    if (d.ts != null) slot.dataset.ts = d.ts;
    slot.innerHTML = '<span class="add">+' + (d.add || 0) + '</span> <span class="del">−' + (d.del || 0) + "</span>";
  };
  if (_editStatSeen.has(key)) return paint(_editStatSeen.get(key));
  if (slot.dataset.pending) return;
  slot.dataset.pending = "1";
  api("GET", "/api/edits/diff?session=" + encodeURIComponent(scope) + "&path=" + encodeURIComponent(path))
    .then(d => { _editStatSeen.set(key, d); paint(d); })
    .catch(() => {})
    .finally(() => { delete slot.dataset.pending; });
}
/* ── nested subagent activity (2026-12-06) ───────────────────────────────────
   Operator (TRAE screenshots): a subagent call is a nested, collapsible block that
   shows WHAT the child is doing — prose/thoughts plus grouped activity lines such as
   "Read 15 files · Searched files 5 times · Ran 1 command". Before this the child
   published `tool.call`/`agent.thought` with only `run=<child>` and no session, so
   the transcript dropped every frame and the parent saw one flat "Subagent" row.
   The backend now tags each child frame with `subagent_id` and sends it through the
   parent's emitter; this block paints it under the card that spawned the child. */
const SUB_STATE = Object.create(null);   // subagent_id -> state
const _SUB_LABEL = {
  read: n => "Read " + n + " file" + (n === 1 ? "" : "s"),
  search: n => "Searched files " + n + " time" + (n === 1 ? "" : "s"),
  web: n => "Searched " + n + " web page" + (n === 1 ? "" : "s"),
  open: n => "Opened " + n + " page" + (n === 1 ? "" : "s"),
  cmd: n => "Ran " + n + " command" + (n === 1 ? "" : "s"),
  edit: n => "Edited " + n + " file" + (n === 1 ? "" : "s"),
  list: n => "Listed " + n + " folder" + (n === 1 ? "" : "s"),
  delegate: n => "Delegated " + n + " task" + (n === 1 ? "" : "s"),
  other: n => "Ran " + n + " step" + (n === 1 ? "" : "s")
};
function _subBind(card, sid, expand) {
  if (!card || !sid) return null;
  // 2026-12-11 (operator: *"nella scheda dei sottogenti non posso collassare i tools
  // degli agenti che usano e espandere/collassare, quindi viene un casino"*): the
  // default was `true`, so EVERY bind forced the card open and `toggleTool` had
  // nothing left to fold. A bind is not a decision to expand — the caller states it
  // (the live path passes true, the reload path passes whether this card owned the child).
  if (expand === undefined) expand = false;
  const body = card.querySelector(".toolcard-body");
  if (!body) return null;
  let kids = body.querySelector(".subagent-kids");
  if (!kids) {
    kids = document.createElement("div");
    kids.className = "subagent-kids";
    // 2026-12-13 (operator: *"output of the subagent is NOT SHOWN … outputs shall go
    // higher just after the arguments, [but] it's put at the bottom"* — measured):
    // the nested rail used to be inserted BEFORE the output fold, so a subagent's
    // ANSWER sat BELOW its whole activity thread — buried at the bottom of a long run
    // (and a NESTED subagent card was born with that fold closed → "not shown").
    // The card now reads brief → answer → activity: `arguments` then `output` keep
    // their order and the child rail comes LAST, below the answer.
    // 2026-12-13 (operator: *"i shall be able to collapse also all the working part,
    // think tools etc"* — measured): the rail is wrapped in ONE disclosure, so the
    // WHOLE child work (Thoughts, tool rows, observations) folds to a single line
    // while the ANSWER above stays in view. The `.subfold` button only closed the
    // inner folds and left every row on screen — exactly what the operator rejected.
    // `appendChild` (never `insertBefore`) also retires the old anchor hazard that
    // killed the bind (pinned by `ac20602bcf9d`): appending can never throw.
    const work = document.createElement("details");
    work.className = "subwork";
    work.open = true;
    work.innerHTML = '<summary class="subwork-h"><span class="subwork-chev" aria-hidden="true">\u25b8</span>'
      + '<span class="subwork-t">work</span></summary>';
    body.appendChild(work);
    work.appendChild(kids);
    // The subagent's ANSWER is what the operator reads FIRST (just under the brief).
    // Its own output fold is never born closed — a nested subagent card used to be —
    // and it is labelled as the answer rather than a raw tool `output`. The accent
    // class lets CSS set it apart from the activity rows that stream below.
    const _ans = body.querySelector(":scope > .tcout-fold");
    if (_ans) {
      _ans.classList.add("tc-answer");
      _ans.open = true;
      const _sm = _ans.querySelector(":scope > summary");
      if (_sm) _sm.textContent = "answer";
    }
  }
  card.dataset.sub = sid;
  card.classList.add("subagent");
  if (expand) card.classList.add("expanded");
  const tg = card.querySelector(".tc-toggle");
  if (tg) tg.setAttribute("aria-expanded", String(!!expand));
  let chip = card.querySelector(".tc-substat");
  if (!chip) {
    chip = document.createElement("span");
    chip.className = "tc-substat live";
    chip.textContent = "working";
    const head = card.querySelector(".toolcard-head");
    if (head) head.appendChild(chip);
  }
  // 2026-12-11: ONE fold control per CARD (never per bind — `_subBind` runs again on
  // every child frame), scoped to this card's own subtree so it can never fold a
  // sibling card in the transcript.
  if (!card.querySelector(".subfold")) {
    const fold = document.createElement("button");
    fold.type = "button";
    fold.className = "ghost tc-action subfold";
    fold.textContent = "\u229f";
    fold.title = "collapse or expand everything inside this subagent card";
    const _h = card.querySelector(".toolcard-head");
    if (_h) _h.appendChild(fold);
    fold.onclick = (e) => {
      e.stopPropagation();
      const collapse = card.dataset.folded !== "1";
      card.dataset.folded = collapse ? "1" : "0";
      fold.textContent = collapse ? "\u229e" : "\u229f";
      // 2026-12-13 (operator: one thread style): the child's prose folds ARE
      // `details.think` now (same builder as the main chat), so the fold-all
      // reaches them by that class — `.subprose-fold` no longer exists. The WHOLE
      // work rail (`.subwork`) folds with them, so "collapse everything inside"
      // really means everything.
      card.querySelectorAll(".subwork, .subgroup, .subtrace, .tcfold, details.think")
        .forEach(d => { if ("open" in d) d.open = !collapse; });
    };
  }
  const st = SUB_STATE[sid] || { sid: sid, seq: 0, done: false };
  st.card = card; st.kids = kids; st.chip = chip;
  SUB_STATE[sid] = st;
  // 2026-12-16: this card is NEW and so is its chip (`working`); a rebuilt
  // transcript must show the verdict the child already got, so replay it through
  // the ONE label writer instead of leaving the chip frozen on `working`.
  if (st.done && st.verdict) {
    const v = st.verdict;
    st.done = false;
    _subDone(st, v.ok, v.steps, v.why);
  }
  return st;
}
function _subEnsure(sid) {
  sid = String(sid || "");
  if (!sid) return null;
  const st = SUB_STATE[sid];
  if (st && st.card && st.card.isConnected) return st;
  if (st && st.card && !st.card.isConnected) delete SUB_STATE[sid];
  let card = null;
  try { card = document.querySelector('#log .toolcard[data-sub="' + CSS.escape(sid) + '"]'); }
  catch (e) { card = null; }
  return card ? _subBind(card, sid) : null;
}
function _subGroup(st) {
  if (st.group) return st.group;
  const det = document.createElement("details");
  det.className = "subgroup";
  // The RUNNING activity stays open (it is what the operator is watching); earlier
  // runs are already folded by `_subDone` and the card-level fold-all below.
  det.open = !st.done;
  det.innerHTML = '<summary class="subgroup-h"><span class="subgroup-chev" aria-hidden="true">▸</span>'
    + '<span class="subgroup-t">Activity</span></summary><div class="subgroup-b"></div>';
  if (st.lastGroup) st.lastGroup.open = false;
  st.kids.appendChild(det);
  st.lastGroup = det;
  st.group = { det: det, body: det.querySelector(".subgroup-b"), counts: {} };
  return st.group;
}
function _subBump(st, tool) {
  const g = _subGroup(st), k = _toolClass(tool);
  g.counts[k] = (g.counts[k] || 0) + 1;
  // 2026-12-13 (operator: collapse the WHOLE working part): the rail's own summary
  // aggregates EVERY child tool call (the same `_SUB_LABEL` vocabulary as a group
  // line), so the folded work still SAYS what it did — "Read 3 files · Ran 1 command".
  st.totals = st.totals || {};
  st.totals[k] = (st.totals[k] || 0) + 1;
  const txt = Object.keys(g.counts)
    .map(x => (_SUB_LABEL[x] || _SUB_LABEL.other)(g.counts[x])).join(" · ");
  const t = g.det.querySelector(".subgroup-t");
  if (t) {
    t.textContent = txt || "Activity";
    const s = g.det.querySelector(".subgroup-h");
    if (s) s.title = txt || "Activity";
  }
  const wt = st.card && st.card.querySelector(".subwork-t");
  if (wt) {
    const all = Object.keys(st.totals)
      .map(x => (_SUB_LABEL[x] || _SUB_LABEL.other)(st.totals[x])).join(" · ");
    wt.textContent = all || "work";
  }
}
function _subStatus(st, kind, text) {
  if (!st || !st.chip) return;
  st.chip.className = "tc-substat " + (kind || "");
  st.chip.textContent = text || kind || "";
}
/* 2026-12-31 (operator screenshot, session bfd5e48fdc50): the failure REASON is the
   one line the operator needs, and it used to live only in a hover `title` on a
   nowrap chip. Paint it as its own WRAPPING row in the card body — one row per
   card (the verdict can be replayed by `_subBind` on every rebuild), never a
   second copy (`_subBind` replays `st.verdict` through `_subDone`). */
function _subFailLine(st, why) {
  if (!st || !st.card) return;
  const body = st.card.querySelector(".toolcard-body");
  if (!body) return;
  let row = body.querySelector(":scope > .sub-fail");
  if (!why) { if (row) row.remove(); return; }
  if (!row) {
    row = document.createElement("div");
    row.className = "sub-fail";
    body.insertBefore(row, body.firstChild);
  }
  row.textContent = "failed: " + why;
  row.title = why;
}
function _subDone(st, ok, steps, reason) {
  if (!st || st.done) return;
  st.done = true;
  // 2026-12-12 (operator: a failed subagent card *"tells me nothing, it just says
  // failed"*): the chip painted the literal word 'failed' while the backend had
  // ALREADY computed the real verdict (`subagent truncated: termination=max_steps`,
  // `subagent reported NOT DONE: ...`). The reason now rides the chip: ~140 chars
  // of it in the label (ellipsis when clipped) and the full text in `title`, so a
  // hover names the cause.
  // 'failed' survives ONLY as the fallback for a frame that carries no reason.
  const why = String(reason || "").replace(/\s+/g, " ").trim();
  // 2026-12-16 (operator screenshot, session `architect`: two subagent cards sat
  // on WORKING for a child the backend had already REFUSED): the chip label was
  // written ONLY here, while `_subBind` REUSES the sticky `SUB_STATE[sid]` (so a
  // late frame cannot re-open a finished child) on a FRESH card with a FRESH chip
  // reading `working` — and this function then early-returns on `st.done`. Every
  // transcript rebuild (`loadHistory` -> `_paintHistoryStart` empties `#log`) left
  // every finished child frozen on `working`. The verdict is kept on the state so
  // `_subBind` can replay it through THIS one label writer.
  st.verdict = { ok: !!ok, steps: steps || 0, why: why };
  if (ok) {
    _subStatus(st, "done", "done" + (steps ? " · " + steps + " steps" : ""));
    if (st.chip) st.chip.title = "subagent finished";
    _subFailLine(st, "");   // a replayed/retried card never keeps a stale fail row
  } else {
    // 2026-12-31 (operator screenshot, session bfd5e48fdc50): the chip clipped the
    // reason to `FAILED: SUBAGENT INTERRUPTED BY HAF…` (nowrap, 9.5px) and kept the
    // full text ONLY in `title` — unreachable on a phone (no hover). The chip stays
    // the short status word; the WHOLE reason now rides a wrapping line in the card
    // body, open and readable without hovering.
    _subStatus(st, "err", "failed");
    if (st.chip) st.chip.title = why || "subagent failed (no reason reported)";
    _subFailLine(st, why);
  }
  if (st.kids) {
    Array.from(st.kids.querySelectorAll("details.subgroup")).forEach(d => { d.open = false; });
  }
}
function _subProse(st, text, cls) {
  const t = String(text || "").trim();
  if (!st || !t) return;
  st.group = null;                 // prose ends the current activity run
  // 2026-12-13 (operator: one thread style): the SAME folded-prose row as the
  // main chat (`details.think`) — the child's Thought/observation/result ride
  // it with the obs/done tone. One builder (`_proseFold`), never two markups.
  st.kids.appendChild(_proseFold(
    cls === "obs" ? "observation" : (cls === "done" ? "result" : "Thought"),
    t, { cls: cls || "", maxLen: 1400 }));
}
/* 2026-12-13 (operator: one thread style — the subagent thread merged into the
   normal chat): ONE folded-prose builder for every reasoning row — the main
   `details.think` (live, reload, persisted CoT) and the child's
   Thought/observation/result. Same markup, same CSS, no doubles: `live` keeps
   the pulsing dot while it streams, `cls` carries the obs/done tone, `maxLen`
   caps a replayed prose. Returns the <details> element. */
function _proseFold(label, text, opts) {
  opts = opts || {};
  const det = document.createElement("details");
  det.className = "think" + (opts.live ? " live" : "") + (opts.cls ? " " + opts.cls : "");
  let t = String(text == null ? "" : text);
  const _full = t;   // the copy source: the FULL prose, never the capped preview
  if (opts.maxLen && t.length > opts.maxLen) t = t.slice(0, opts.maxLen) + "…";
  det.innerHTML = '<summary><span class="tc-ic" aria-hidden="true">' + TOOL_SVG.thought + "</span>"
    + esc(label || "Thought") + (opts.live ? '<span class="tdot"></span>' : "") + "</summary>";
  const body = document.createElement("div");
  body.className = "t";
  body.textContent = t;
  det.appendChild(body);
  // 2026-12-28 (operator TURN.3): copy at the right end of the fold. A LIVE fold
  // streams into `body`, so the getter prefers dataset.full, then the live body
  // text — the copy always carries everything the fold holds right now.
  det.dataset.full = _full;
  det.querySelector("summary").appendChild(itemCopyBtn(() => det.dataset.full || body.textContent || "", "copy this thought"));
  return det;
}
/* A REFRESH rebuilds the parent card from the durable transcript and the child's
   live frames are gone. The card kept the child run id, so its activity is one
   authenticated GET away; load it on first open, never on every render. */
async function _subRunRecord(runId, sid) {
  // The live run answers while the process lives; the durable subagent record
  // answers after a restart (its `trace` is the capped transcript). Either
  // shape is normalised to {trace, ok, steps, error, summary, run_id} —
  // `run_id` is the journal scope for child edits (they are journaled under
  // the CHILD run, not the parent session), so the replay opens the SAME
  // diff panel as a top-level card.
  try {
    if (runId) {
      const d = await api("GET", "/api/agent/runs/" + encodeURIComponent(runId));
      if (d && Array.isArray(d.trace) && d.trace.length) {
      const term = d.termination || "";
      return { trace: d.trace,
        ok: d.status === "done" && (term === "" || term === "completed"),
        steps: d.steps || d.trace.length,
        error: term && term !== "completed" ? "subagent truncated: termination=" + term : "",
        summary: d.summary || "", run_id: runId };
      }
    }
  } catch (e) {}
  try {
    const s = await api("GET", "/api/subagent?id=" + encodeURIComponent(sid));
    if (s && !s.error) {
      const term = s.termination || "";
      const tr = Array.isArray(s.trace) ? s.trace : [];
      return { trace: tr,
        ok: (s.state === "done" || s.done === true) && (term === "" || term === "completed"),
        steps: s.steps || tr.length,
        error: term && term !== "completed" ? "subagent truncated: termination=" + term : "",
        summary: s.summary || "", run_id: s.run_id || runId };
    }
  } catch (e) {}
  return null;
}
/* 2026-12-12 (Trae parity): the replay paints the SAME nested thread the live
   path paints — Thought folds, grouped activity lines ("Read 15 files ·
   Searched files 5 times"), one collapsible card per tool call, grandchild
   delegations nested inside — by replaying the trace through the live
   builders (`_subCall`/`_subResult`/`_subProse`), never flat rows.
   2026-12-13 (operator: one thread style): the replay normalises args through
   the SAME `_argsObj` as the live path — `_subArgsObj` was its duplicate. */
function _subReplay(st, trace, depth, runId) {
  (trace || []).forEach(step => {
    if (!step || typeof step !== "object") return;
    const tool = step.tool || "";
    if (step.action === "finish" || step.action === "abort") {
      if (step.thought) _subProse(st, step.thought);
      if (step.summary) _subProse(st, step.summary, "done");
      return;
    }
    if (step.action === "batch") {
      if (step.thought) _subProse(st, step.thought);
      (step.calls || []).forEach(c => {
        const cn = (c && (c.tool || c.action)) || "call";
        const ca = (c && c.args) || {};
        const ao = _argsObj(typeof ca === "string" ? ca : JSON.stringify(ca));
        const aa = (ao && Object.keys(ao).length) ? ao : ca;
        // 2026-12-13 (subagent diff parity): a batched edit replays its own
        // journal ref (`calls[i].edit`) through the SAME card path — stat and
        // diff identical to a top-level edit card. `c.path` is the RECORDED path
        // the entry was keyed by, so the diff opens THAT entry (2026-12-13).
        const ce = (c && c.edit && c.edit.ts != null)
          ? { edit: c.edit, path: c.path }
          : (c && c.path ? { path: c.path } : null);
        _subCall({ subagent_id: st.sid, tool: cn, args: aa, run: runId });
        _subResult({ subagent_id: st.sid, tool: cn, args: aa, ok: true,
                     run: runId, data: ce, edit: ce && ce.edit });
      });
      if (step.observation) _subProse(st, step.observation, "obs");
      return;
    }
    if (tool) {
      if (step.thought) _subProse(st, step.thought);
      const ao = _argsObj(step.args);
      const hasArgs = ao && typeof ao === "object" && Object.keys(ao).length;
      const args = hasArgs ? ao : (step.args || {});
      const gsid = (tool === "subagent" && args && args.subagent_id)
        ? String(args.subagent_id) : "";
      if (gsid && (depth || 0) < 2) { _subNest(st, step, args, gsid, depth || 0, runId); return; }
      // 2026-12-13 (subagent diff parity): `step.edit` is the persisted
      // journal ref — forward it (and the child-run scope) so the replayed
      // card paints the SAME +A −D and opens the SAME diff panel. `step.path`
      // is the RECORDED path the entry was keyed by (2026-12-13).
      const se = (step.edit && step.edit.ts != null)
        ? { edit: step.edit, path: step.path }
        : (step.path ? { path: step.path } : null);
      _subCall({ subagent_id: st.sid, tool: tool, args: args, run: runId });
      _subResult({ subagent_id: st.sid, tool: tool, args: args,
                   ok: step.ok !== false, output: step.observation || "",
                   run: runId, data: se, edit: se && se.edit });
      return;
    }
    if (step.thought) _subProse(st, step.thought);
    else if (step.observation) _subProse(st, step.observation, "obs");
    else if (step.summary) _subProse(st, step.summary, "done");
  });
}
async function _subNest(st, step, args, gsid, depth, runId) {
  // A delegation INSIDE the child: the grandchild's own run is one fetch away.
  // Paint its call card now (it binds the grandchild state), fill the thread
  // when the record answers, close with the REAL verdict — the digest the
  // parent already holds (`step.observation`) is only the fallback.
  _subCall({ subagent_id: st.sid, tool: "subagent", args: args, run: runId });
  let rec = null;
  try { rec = await api("GET", "/api/subagent?id=" + encodeURIComponent(gsid)); }
  catch (e) { rec = null; }
  const kid = _subEnsure(gsid);
  if (rec && kid && !rec.error && Array.isArray(rec.trace) && rec.trace.length) {
    const term = rec.termination || "";
    _subReplay(kid, rec.trace, depth + 1, rec.run_id || undefined);
    _subDone(kid, (rec.state === "done" || rec.done === true)
      && (term === "" || term === "completed"),
      rec.steps || rec.trace.length,
      term && term !== "completed"
        ? "subagent truncated: termination=" + term : (rec.summary || ""));
  } else if (kid) {
    _subResult({ subagent_id: st.sid, tool: "subagent", args: args,
                 ok: step.ok !== false, output: step.observation || "" });
  }
}
function _subTrace(card, runId) {
  if (!card) return;
  const sid = card.dataset.sub;
  if (!sid) return;
  // 2026-12-13 (harness-launched child): the done frame may carry no run id
  // (older records, registry-less spawn) — the durable record is still one
  // fetch away by subagent id (`_subRunRecord` falls back to it).
  const kids = card.querySelector(".subagent-kids");
  if (!kids || kids.querySelector(".subtrace")) return;
  if (kids.querySelector(".toolcard, details.subgroup")) return; // live tool rows exist
  // 2026-12-13 (measured regression from the one-thread-style merge): prose
  // rows (`details.think` — Thought/observation/result via the shared
  // `_proseFold`) are NOT tool rows, so they must not block the replay. The
  // old guard also matched `details.think`, and a child that had only emitted
  // a Thought never got its "Subagent activity" loader — the whole nested
  // journal (Listed, Command executed, Wrote +A −D, Read, self.tools) stayed
  // invisible. Tool rows (`.toolcard`, `details.subgroup`) still skip it.
  const det = document.createElement("details");
  det.className = "subtrace";
  det.innerHTML = '<summary class="subtrace-h">Subagent activity</summary>'
    + '<div class="subtrace-b">open to load what the child did</div>';
  det.addEventListener("toggle", async () => {
    if (!det.open || det.dataset.loaded) return;
    det.dataset.loaded = "1";
    const box = det.querySelector(".subtrace-b");
    box.textContent = "loading…";
    const st = _subEnsure(sid) || _subBind(card, sid);
    if (!st) { box.textContent = "subagent card is gone"; return; }
    const rec = await _subRunRecord(runId, sid);
    const trace = (rec && rec.trace) || [];
    if (!trace.length) {
      box.textContent = (rec && (rec.error || rec.summary)) || "no trace recorded for this child";
      return;
    }
    box.innerHTML = "";
    // Replay straight into the card's own kid rail (not into the loader box),
    // so the thread keeps the house structure — groups, child cards, folds —
    // and the loader row just names what was replayed.
    _subReplay(st, trace, 0, (rec && rec.run_id) || runId);
    _subDone(st, !rec || rec.ok !== false, (rec && rec.steps) || trace.length,
             (rec && (rec.error || rec.summary)) || "");
    // The loader row served its purpose: the replayed thread (groups, child
    // cards, Thought/result folds) lives in the card's own kid rail now.
    det.remove();
  });
  kids.appendChild(det);
  // 2026-12-13 (operator: opening a reloaded subagent card must SHOW the tools it
  // ran — "one click", like the live turn): expanding the card auto-opens this
  // loader, whose `toggle` handler fetches + replays the child journal into the
  // card's own kid rail. Without it the nested "session within the session" sat a
  // SECOND click away ("Subagent activity" was itself folded), so the operator saw
  // a bare card. The load stays LAZY — a fresh history paint fires no fetch until
  // the operator opens the card.
  const _ct = card.querySelector(".tc-toggle");
  if (_ct) _ct.addEventListener("click", () => {
    if (card.classList.contains("expanded") && !det.open) det.open = true;
  });
  if (card.classList.contains("expanded")) det.open = true;
}
function _subCall(d) {
  const st = _subEnsure(d.subagent_id);
  if (!st) return false;
  const g = _subGroup(st);
  const card = toolCard(d.tool, d.args, { container: g.body, child: true });
  card.dataset.subcall = String(++st.seq);
  // 2026-12-13 (subagent diff parity): the journal scope rides the card — a
  // child edit is journaled under the CHILD run (`d.run`), never the parent
  // session. The SAME `_fillEditStat`/`showDiff` read it, no duplicate panel.
  if (d.run) card.dataset.journal = String(d.run);
  if (d.tool === "subagent" && d.args && d.args.subagent_id) {
    const kid = _subBind(card, d.args.subagent_id);
    if (kid) _subStatus(kid, "starting", "starting");
  }
  _subBump(st, d.tool);
  return true;
}
function _subResult(d) {
  const st = _subEnsure(d.subagent_id);
  if (!st) return false;
  updateToolCard(d, st.kids);
  if (d.tool === "subagent" && d.args && d.args.subagent_id) {
    const kid = _subEnsure(d.args.subagent_id);
    // The frame's `error` is the backend's real verdict; `summary` is the fallback
    // for a producer that only filled that field. Never synthesise a reason.
    if (kid) _subDone(kid, d.ok !== false, 0, d.error || d.summary || "");
  }
  return true;
}
function _subOutput(d) {
  const st = _subEnsure(d.subagent_id);
  if (!st) return false;
  liveToolOutput(d, st.kids);
  return true;
}
/* A frame belongs INSIDE a child when it names a child state. The parent's own
   subagent call/result name the same id at top level and in args — they stay the
   top-level card that HOLDS the child. */
function _isChildFrame(d) {
  const sid = d && d.subagent_id;
  if (!sid || !SUB_STATE[sid]) return false;
  const args = (d && d.args) || {};
  if (d.tool === "subagent" && args.subagent_id === sid) return false;
  return true;
}
/* JAG-669: the STRUCTURED JOB SHEET — values READ from the job record, layout written
   in CODE (never by the model). Accepts whatever the server returned for a
   dispatch/create: the record itself, or a payload that carries it under `job`.
   Returns null when no job id can be found, so a failed card adds nothing. */
function _jobSheet(payload) {
  let j = payload;
  if (typeof j === "string") { try { j = JSON.parse(j); } catch (e) { return null; } }
  if (!j || typeof j !== "object") return null;
  const rec = (j.job && typeof j.job === "object") ? j.job : j;
  // A failed fetch answers `{error: "job not found"}` (404) — not a record.
  if (!rec || rec.error) return null;
  const jid = String(rec.id || rec.job || rec.job_id || j.job_id || j.job || "");
  if (!/^J\d+/i.test(jid)) return null;
  const full = _fullJ(jid);
  const val = (x) => Array.isArray(x) ? x.join(", ") : (x == null ? "" : String(x));
  const line = (k, v) => {
    const s = val(v);
    return s ? `<div class="jsrow"><b>${esc(k)}</b> ${esc(s)}</div>` : "";
  };
  const el = document.createElement("div");
  el.className = "jobsheet";
  el.innerHTML =
    `<div class="jshead">job ` +
    `<span class="jt jt-job" data-job="${_attr(full)}" ` +
    `style="color:var(--acc2);font-size:10px;cursor:pointer;text-decoration:underline dotted" ` +
    `title="${_attr("job " + full + " — click to open the job thread")}">${esc(full)}</span>` +
    ` · ${esc(val(rec.status) || "created")}</div>` +
    line("aim", rec.aim || rec.goal) + line("coordinator", rec.coordinator) +
    line("workers", rec.agents || rec.workers) + line("created", rec.created) +
    line("ended", rec.ended) + line("deps", rec.deps) +
    line("blocked_by", rec.blocked_by) + line("labels", rec.labels) +
    line("priority", rec.priority);
  el.querySelectorAll(".jt-job").forEach(c => {
    c.onclick = (e) => { e.stopPropagation(); _showJobThread(c.dataset.job); };
  });
  return el;
}
/* JAG-669b: a `dispatch` card carries NO job RECORD. Measured on disk — 53 dispatch
   cards, 0 with a `data` key — and `data.result` is the banner PROSE ("Dispatched to
   A91 … as job J140 — …"), which `_jobSheet` cannot parse, so the sheet never
   rendered although its branch always fired. The id IS on the card, in
   `data.args.job` (detached path, agent.py:3137), so the record comes from the SAME
   `GET /api/jobs/<id>` `_showJobThread` renders: one payload shape, one renderer.
   `card.dataset.jsheet` is the PERMANENT binding — which job this card belongs to —
   and `card.dataset.jsflight` is the in-flight guard, so the two events of ONE
   dispatch (tool.call, then tool.result) never fetch twice, while the TERMINAL event
   (`job.finished` / `sj.done` / `bgjob.finished`) can still re-read the record
   through `_refreshJobSheet` below. */
function _jobSheetInto(card, jid) {
  const full = _fullJ(jid);
  if (!card || !full || !/^J\d+/i.test(full)) return;
  card.dataset.jsheet = full;
  if (card.dataset.jsflight === full) return;
  card.dataset.jsflight = full;
  api("GET", "/api/jobs/" + encodeURIComponent(full)).then(rec => {
    delete card.dataset.jsflight;
    const sh = _jobSheet(rec);
    if (!sh) return;
    const body = card.querySelector(".toolcard-body");
    if (!body) return;
    // A refresh REPLACES the painted sheet in place. Bailing on an existing
    // `.jobsheet` (or appending a second one) is what left the card frozen on
    // `created` while the feed had already printed `job J141 finished (done)`:
    // `status`, `ended` and `notified` only exist on the LATER record.
    const prev = body.querySelector(".jobsheet");
    if (prev) prev.replaceWith(sh); else body.appendChild(sh);
    // JAG-670: the sheet's OWN text (aim, coordinator, comments) can name OTHER
    // jobs — linkify the whole sheet so those ids get the same chip, wired in the
    // same call (a chip is dead unless _wireJobChips touches its box).
    try { sh.innerHTML = _linkJobs(sh.innerHTML, true); _wireJobChips(sh); } catch (e) {}
  }).catch(err => {
    // Never a silent hole: release the in-flight marker so a later event retries.
    delete card.dataset.jsflight;
    console.debug("jobsheet " + full + " not rendered: " + err);
  });
}
/* 7c3f1a90b2d4: a job's sheet must follow its TERMINAL event. The first paint is
   `tool.result` (`_jobSheetInto` above), and the record it carries is the one the
   job was CREATED with; `status`/`ended`/`notified` only exist once the job ends.
   The feed calls HERE with the id it already has, and the bound cards are found
   from the DOM (`data-jsheet`), never from a registry that a reload would empty. */
function _refreshJobSheet(jid) {
  const full = _fullJ(jid);
  if (!/^J\d+/i.test(full)) return;
  document.querySelectorAll(".toolcard[data-jsheet]").forEach(card => {
    if (_fullJ(card.dataset.jsheet) === full) _jobSheetInto(card, full);
  });
}
/* 2026-12-13 (operator: *"no interactive hyperlink on jobs and AGENTS"*): the tools
   whose text names a job and/or the worker agents. Their ARGUMENTS and OUTPUT folds
   are linkified (`_linkJobs(..., true)`), so every `J…`/`A…` token becomes a live
   chip. ONE predicate serves both folds — never a second list. */
function _refTool(tool) {
  const t = String(tool || "");
  return t === "subagent" || t === "dispatch"
    || t.startsWith("job") || t.startsWith("sj")
    || t.startsWith("agentcall") || t === "graph.agentcall";
}
function toolCard(tool, args, opts) {
  opts = opts || {};
  const name = tool || "tool";
  const ui = _toolUI(name, args);
  if (!opts.child) _turnBump(name);
  const id = "tc" + Math.random().toString(36).slice(2, 8);
  const wrap = document.createElement("div");
  wrap.innerHTML = `<div class="toolcard" data-tool="${esc(name)}">` +
    `<div class="toolcard-head"><button type="button" class="tc-toggle" aria-expanded="false" aria-controls="${id}">` +
    `<span class="tc-ic" aria-hidden="true">${ui.icon}</span>` +
    `<span class="tc-name">${_toolNameHTML(ui)}</span><span class="tc-stat"></span></button></div>` +
    `<div class="toolcard-body" id="${id}"><div class="webhits"></div>` +
    // 2026-12-13 (operator: one thread style): EVERY card — top-level and
    // nested — carries the SAME arguments/output folds. A top-level card keeps
    // them OPEN (the main chat reads expanded, as before); a child card keeps
    // them CLOSED (2026-12-11: N children must not paint one wall of text).
    // Same components, same CSS, one default each — never two markups.
    `<details class="tcfold tcargs-fold"${opts.child ? "" : " open"}><summary class="tcfold-h">arguments</summary><pre class="tc-args"></pre></details>` +
    `<details class="tcfold tcout-fold"${opts.child ? "" : " open"}><summary class="tcfold-h">output</summary><pre class="tc-out"></pre></details>` +
    `</div></div>`;
  const d = wrap.firstElementChild;
  // 2026-12-28 (operator TURN.3): copy icon at the right end of the tool-call row.
  // Read at CLICK time from the live folds — name + FULL arguments + FULL output,
  // never the truncated preview and never a render-time snapshot (output streams
  // in after the card is born).
  const _head = d.querySelector(".toolcard-head");
  if (_head) _head.appendChild(itemCopyBtn(() => {
    const parts = [name];
    const a = d.querySelector(".tc-args"); if (a && a.textContent) parts.push("arguments:\n" + a.textContent);
    const o = d.querySelector(".tc-out"); if (o && o.textContent) parts.push("output:\n" + o.textContent);
    return parts.join("\n\n");
  }, "copy this tool call"));
  _wireToolName(d, name, args);
  // JAG-425 (#1): the header toggles the card — make it a real keyboard-accessible
  // disclosure (Enter/Space) instead of a click-only <div>.
  // axe (2026-11-07): `role="button"` on the head made it a button CONTAINING the
  // diff/open buttons (nested-interactive). The disclosure is now a native <button>
  // that flexes over the row, so the action buttons are its SIBLINGS, not children.
  const _toggle = d.querySelector(".tc-toggle");
  _toggle.addEventListener("click", () => toggleTool(id));
  if (args) {
    const a = d.querySelector(".tc-args");
    if (a) {
      a.textContent = _toolArgsText(name, args);
      // 2026-12-13 (operator: jobs AND agents shall be live links everywhere): a
      // launch/job card's ARGUMENTS name the job and the agents too, so the fold is
      // linkified in place — the SAME `_linkJobsIn` (link + wire, one call) as the
      // output. The fold stays a copyable `pre`; only the ids become chips.
      if (_refTool(name)) { try { _linkJobsIn(a, true); } catch (e) {} }
    }
  }
  d._toolArgs = args;
  d.classList.add("pending");
  if (opts.container) {
    opts.container.appendChild(d);
  } else {
    _setNowLast("→ " + name);
    _logAppend(d);
    _updateNowBar();
  }
  // JAG-163: start a FRESH reasoning block after each tool card, so the model's
  // next `thought` renders BETWEEN this tool call and the next one (previously
  // every think delta piled into the first block, hiding the reasoning).
  // JAG-513: the block just ENDED, so it is CLOSED, never re-opened — a CoT is
  // collapsed by default and only the user may open one. A CHILD tool belongs to
  // the subagent's own block; it must never close the parent's live reasoning.
  if (!opts.child) {
    if (curThink) { const _t = curThink.querySelector("details"); if (_t) { _t.open = false; _t.classList.remove("live"); } }
    setCurThink(null);
  }
  // A subagent card is the ANCHOR of the child's nested transcript. The id is on
  // the call args (the backend creates it before emitting the call), so the card
  // exists before the first child frame arrives.
  if (!opts.child && name === "subagent" && args && args.subagent_id) {
    _subBind(d, args.subagent_id);
  }
  if (!opts.child) scroll();
  return d;
}
function toggleTool(id) {
  const el = document.getElementById(id); if (!el) return;
  const card = el.parentElement;
  const open = card.classList.toggle("expanded");
  // JAG-425 (#1): keep the disclosure state in sync for assistive tech.
  const head = card.querySelector(".tc-toggle");
  if (head) head.setAttribute("aria-expanded", String(open));
  /* 2026-12-14: expanding/collapsing the body grows the transcript; while the
     reader is stuck to the bottom, keep it there through the settle — one
     scrollTop write lands short under content-visibility estimates, so the
     newest text was left off-screen until the next appended item. _stick
     false (reader mid-transcript) never re-pins. */
  if (_stick) _pinLogBottom();
}
function updateToolCard(data, root) {
  const child = !!root;
  const scope = root || $("log");
  const tool = data.tool || "tool";
  // 2026-12-14 (operator: TWO parallel batch children each stayed `working` while
  // the answer sat right below on the SAME row): the card was picked by TOOL NAME
  // ONLY, last pending — with two `subagent` cards the first result landed on a
  // SIBLING's anchor, closed it, and left this one open forever. Match the card
  // that CARRIES THIS ID: the backend forwards `subagent_id` on every subagent
  // `tool.result` (the SJ hook too), and `sj` is the fallback for a result raised
  // before the child got an id. A non-subagent tool keeps the old name match.
  const _args0 = _argsObj(data.args);
  const _sid = tool === "subagent" ? String(_args0.subagent_id || "") : "";
  const _sj = tool === "subagent" ? String(_args0.sj || "") : "";
  const cards = Array.from(scope.querySelectorAll(".toolcard.pending"));
  let card = _sid ? cards.find(c => c.dataset.sub === _sid) : null;
  if (!card && _sj) {
    card = cards.find(c => String(_argsObj(c._toolArgs).sj || "") === _sj);
  }
  if (!card) {
    card = cards.slice().reverse().find(c => c.dataset.tool === tool)
      || toolCard(tool, undefined, child ? { container: root, child: true } : undefined);
  }
  // A child (and gated) `tool.result` carries no args. Without the CALL's args the
  // label was recomputed with `_toolUI(tool, undefined)` and turned "Read events.py"
  // into a bare "Read" the moment it finished. Keep the call's args on the card.
  if (data.args === undefined && card._toolArgs !== undefined) {
    data = Object.assign({}, data, { args: card._toolArgs });
  }
  card.classList.remove("pending");
  card.classList.add(data.ok ? "ok" : "err");
  // 2026-11-16: the label follows the ARGS (a live `tool.call` may not have
  // carried them), and a web card renders its structured hits.
  const _ui = _toolUI(tool, data.args);
  const _nm = card.querySelector(".tc-name"); if (_nm) _nm.innerHTML = _toolNameHTML(_ui);
  const _ic = card.querySelector(".tc-ic"); if (_ic) _ic.innerHTML = _ui.icon;
  _wireToolName(card, tool, data.args);
  if (data.data && typeof data.data === "object") {
    _webBody(card, data.data);
    if (!child) _turnAddPayload(data.data);
  }
  // A subagent result CLOSES its nested block: the chip says done/failed and the
  // activity groups fold to their summaries (the parent's digest stays in .tc-out).
  // 2026-12-13 (operator: *"nella sessione non vedo dentro il subagente gli strumenti
  // che ha usato"* — measured): a RELOADED subagent card was ALWAYS blank — `data-sub`
  // null, 0 `.subagent-kids`, no chip, no trace loader — because the persisted card's
  // `args` is a JSON *STRING* (`stores.persist_tool_card` -> `_card_args` serialises it),
  // so the old `typeof data.args === "object"` guard was FALSE on every reload and
  // `_subBind`/`_subTrace` never ran. The nested "session within the session" existed
  // live but vanished on reload. Normalise through the SAME `_argsObj` the live path and
  // `_subCall` use, so a string (reload) and an object (live) bind IDENTICALLY.
  const _sa = _argsObj(data.args);
  if (tool === "subagent" && _sa.subagent_id) {
    // LIVE: the card was bound by `toolCard` on the call (data-sub exists) → open.
    // RELOAD: this is the first bind, so keep history compact and let the operator
    // open the card (the activity is behind that click).
    const st = _subBind(card, _sa.subagent_id,
                        card.dataset.sub === _sa.subagent_id);
    if (st) {
      // 2026-12-14: the reason rides the frame's args too (the SJ hook carries
      // `error=spec["error"]`, e.g. `no progress: ...`), so a batch child's chip
      // names WHY it failed instead of the bare word `error`. args first, then the
      // top-level `error` the single path emits, then the summary.
      _subDone(st, data.ok !== false, (_sa.steps || 0) || 0,
               _sa.error || data.error || data.summary || "");
      if (!child) _subTrace(card, _sa.run_id);
    }
  }
  // Safety net (BUG 1): a terminal verdict for one id must leave NO card bound to
  // that id still `pending` — the defect left a sibling's anchor `working`
  // forever. The matched card was closed above; this closes any late duplicate.
  if (_sid) {
    Array.from(scope.querySelectorAll('.toolcard.pending[data-sub="' + CSS.escape(_sid) + '"]'))
      .forEach(c => {
        c.classList.remove("pending");
        c.classList.add(data.ok === false ? "err" : "ok");
      });
  }
  // 2026-11-01: no text write — `ok`/`err` above already paints the .tc-ic pip.
  // JAG-669 (operator: *"when a job is created the UI must show a card with every
  // structured field"*): a `dispatch`/`job.create` result carries the job record the
  // server just wrote — id, aim, coordinator, workers, status, deps, blocked_by,
  // labels, priority. CODE lays it out (never the model's prose), every value is
  // READ from the record, and the id is the SAME `.jt-job` chip as everywhere else,
  // so the operator can jump back to that job at any time.
  if ((tool === "dispatch" || tool === "job.create" || tool === "job.dispatch") &&
      data.ok !== false && !child && !card.querySelector(".jobsheet")) {
    // The DOCUMENTED location is `data.args.job` (detached dispatch, agent.py:3137);
    // the `data.data || data.output || data.result` chain stays ONLY as the inline
    // fallback, for a producer that already returns the record. Reading args FIRST
    // is what makes the sheet appear at all — the result is prose, it parses to null.
    const _a = _argsObj(data.args);
    const _jid = /^J\d+/i.test(String(_a.job || _a.job_id || ""))
      ? _fullJ(_a.job || _a.job_id) : "";
    if (_jid) _jobSheetInto(card, _jid);
    const _sheet = _jobSheet(data.data || data.output || data.result);
    if (_sheet) {
      card.querySelector(".toolcard-body").appendChild(_sheet);
      // JAG-670: the sheet's OWN text fields (aim, coordinator, comments) can name
      // OTHER jobs — linkify the whole sheet so those ids get the same chip, and the
      // wiring is one call (a chip is dead unless _wireJobChips touches its box).
      try { _sheet.innerHTML = _linkJobs(_sheet.innerHTML, true); _wireJobChips(_sheet); } catch (e) {}
    }
  }
  // AgentCall sheet (new tool, shared renderer): the id rides `data.args.job`
  // when the caller passes it through, else it is parsed from the card's own
  // output text (`job J<n>` — the handler always prints it). Either way the
  // record comes from the SAME `GET /api/jobs/<id>` + `_jobSheetInto` every
  // other launch card uses — one payload shape, one renderer, no second sheet.
  // agentcall.launch shares the shape (same fused engine underneath).
  if ((tool === "graph.agentcall" || tool === "agentcall.launch") && data.ok !== false && !child && !card.querySelector(".jobsheet")) {
    const _aa = _argsObj(data.args);
    let _aj = /^J\d+/i.test(String(_aa.job || "")) ? _fullJ(_aa.job) : "";
    if (!_aj) {
      const _m = /job\s+(J\d+)/i.exec(String((data.data && data.data.stdout) || data.output || data.result || ""));
      if (_m) _aj = _fullJ(_m[1]);
    }
    if (!_aj) {
      const _m2 = /job\s+(J\d+)/i.exec(String((_aa.aim || "") + " " + JSON.stringify(_aa)));
      if (_m2) _aj = _fullJ(_m2[1]);
    }
    if (_aj) _jobSheetInto(card, _aj);
  }
  // JAG-465: a `dispatch` card remembers the TEAMMATE's session — one click opens
  // their chat at the delegated message (the other half of the cross-chat link).
  {
    const _da = data.args;
    if (tool === "dispatch" && _da && typeof _da === "object" && _da.session &&
        !card.querySelector(".xlink")) {
      const _g = String(_da.aim || _da.goal || "").slice(0, 40);
      const _head = card.querySelector(".toolcard-head");
      if (_head) _head.appendChild(_xlinkBtn(
        "↗ open", "open this teammate's chat at the delegated message",
        () => _openSessionAt(_da.session, { text: _g })));
    }
  }
  // JAG-127: a file write/edit card exposes a one-click diff of what it changed.
  // 2026-12-13 (subagent diff parity): a CHILD card paints the SAME +A −D and
  // opens the SAME `showDiff` panel as the main thread — only the journal scope
  // differs (child run id vs parent session). No duplicate diff code.
  const _fp = _toolFilePath(data);
  // Bind the EXACT recorded path on the card so BOTH the stat click and the diff
  // button open THAT journal entry, never a bare relative `args.path`.
  if (_fp) card.dataset.recpath = String(_fp);
  const _er = _editRef(data);
  const _scope = (child && (data.run || card.dataset.journal)) || undefined;
  if (_scope && !card.dataset.journal) card.dataset.journal = String(_scope);
  if (_fp && (tool === "fs.edit" || tool === "fs.write")) _fillEditStat(card, _fp, _er);
  if (_fp && !card.querySelector(".tcdiff")) {
    const _b = document.createElement("button");
    _b.type = "button";
    _b.className = "ghost tc-action tcdiff";
    _b.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M11.5 2.75H5.75a1 1 0 0 0-1 1v12.5a1 1 0 0 0 1 1h8.5a1 1 0 0 0 1-1V6.5z"/><path d="M11.5 2.75V6.5h3.75M8 10h5M10.5 8.5v3M8 14h5"/></svg>';
    _b.setAttribute("aria-label", "Show diff for " + _fp);
    _b.title = "show this edit's diff (" + _fp + ")";
    _b.onclick = e => { e.stopPropagation(); _setDiffScope(card.dataset.journal); showDiff(_fp, _er && _er.ts); };
    card.querySelector(".toolcard-head").appendChild(_b);
  }
  // JAG-127: a readable (non-code) file gets a one-click "open in editor".
  if (_fp && _readable(_fp) && !card.querySelector(".tcopen")) {
    const _o = document.createElement("button");
    _o.type = "button";
    _o.className = "ghost tc-action tcopen";
    _o.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><path d="M11.5 2.75H5.75a1 1 0 0 0-1 1v12.5a1 1 0 0 0 1 1h8.5a1 1 0 0 0 1-1V6.5z"/><path d="M11.5 2.75V6.5h3.75M9 14.5l4.5-4.5 1.75 1.75-4.5 4.5L8.5 17z"/></svg>';
    _o.setAttribute("aria-label", "Open " + _fp + " in the editor");
    _o.title = "open " + _fp + " in the editor";
    _o.onclick = e => { e.stopPropagation(); openInEditor(_fp); };
    card.querySelector(".toolcard-head").appendChild(_o);
  }
  // A settled call is no longer ⏳ still running: drop the heartbeat line.
  card.querySelectorAll(".tc-beat").forEach(n => n.remove());
  const argsEl = card.querySelector(".tc-args");
  if (argsEl && data.args) {
    argsEl.textContent = _toolArgsText(tool, data.args);
    // 2026-12-13 (measured live: the args fold kept its chips only on the LIVE path):
    // this RELOAD write overwrites with a plain `textContent` the fold `toolCard` had
    // already linkified, so a reloaded launch card lost its `J…`/`A…` links. Linkify
    // again here with the SAME `_linkJobsIn` (link + wire) — the reload path is not a
    // special case, exactly like the `.tc-out` write below.
    if (_refTool(tool)) { try { _linkJobsIn(argsEl, true); } catch (e) {} }
  }
  const outEl = card.querySelector(".tc-out");
  // 2026-12-16 (operator screenshot, session `architect`: a REFUSED spawn showed no
  // text at all): `agent.py` emits `error=` with an EMPTY output when the spawn is
  // refused, so the fold stayed blank — the one line the operator needed was on a
  // field this renderer never read. Same fallback the chip already uses.
  const body = data.output || data.stdout || data.result || data.error || "";
  const _hasWeb = !!card.querySelector(".webhits .webhit");
  if (outEl) {
    // A web card already shows the hits as rows; the raw text stays available
    // behind the ✕/args toggle but must not duplicate the list.
    outEl.hidden = _hasWeb;
    // JAG-670 (operator: "in your input to the delegated agent, in that agent's
    // answer back to you"): the RESULT text of a delegation/job carries the job id —
    // and jobs.py:1888 now ends the banner with a plain-prose 'Open the job thread:
    // J<nn>.' so the id exists OUTSIDE any code span. A textContent write can never
    // produce a chip, so for THESE tools the body is escaped THEN linkified (the same
    // escape _linkJobs assumes; code spans inside stay copyable by design). Every
    // other tool keeps the raw textContent write.
    // 2026-12-13 (operator: *"no interactive hyperlink on jobs and AGENTS … see the
    // agentcall output"*): the AgentCall family joins the linkified set — its output
    // names BOTH a job (`J210`) and the worker agents (`A121`), and carried NEITHER
    // chip because it was absent from this test. `agents=true` also links the agent
    // ids, so every one is a live chip (job → thread, agent → dbl-click its chat).
    const _isJobText = _refTool(tool);
    if (_isJobText && body && !_hasWeb) {
      outEl.innerHTML = _linkJobs(esc("output: " + String(body)), true);
      _wireJobChips(outEl);
    } else {
      outEl.textContent = (body && !_hasWeb) ? ("output: " + String(body)) : "";
    }
  }
  // A failed web call is exactly the card the operator must SEE, so it opens.
  if (_hasWeb && data.ok === false) {
    card.classList.add("expanded");
    const _tg = card.querySelector(".tc-toggle");
    if (_tg) _tg.setAttribute("aria-expanded", "true");
  }
  if (!child) scroll();
  card.classList.add("tc-rendered");
}
/* JAG-1: a running tool streams its output into its own card as it arrives.
   The collapsed header shows the LAST line (so activity and content are visible
   without expanding), and the body accumulates the text; the authoritative final
   payload still replaces it on `tool.result`. */
function liveToolOutput(data, root) {
  const tool = (data && data.tool) || "tool";
  const text = String(data && data.text != null ? data.text : "");
  if (!text) return;
  const cards = Array.from((root || $("log")).querySelectorAll(".toolcard.pending"));
  const card = cards.reverse().find(c => c.dataset.tool === tool);
  if (!card) return;
  const outEl = card.querySelector(".tc-out");
  if (outEl) {
    if (!card.dataset.streaming) { card.dataset.streaming = "1"; outEl.textContent = "output: "; }
    outEl.textContent += text;
    if (outEl.textContent.length > 24000) {
      outEl.textContent = "output: " + outEl.textContent.slice(-24000);
    }
  }
  const last = text.replace(/\s+$/, "").split("\n").filter(Boolean).pop() || "";
  // ROUND 177: the streaming line used to be written into the row's right meta; the row
  // now shows ONLY the glyph (pulsing while pending) and the diff stat, so the last line
  // stays in the row's own body and in the tooltip of the toggle.
  const _tg = card.querySelector(".tc-toggle");
  if (_tg && last) _tg.title = last;
  if (!root) scroll();
}
/* 2027-01-01 (operator screenshot: a long shell.exec showed the SAME ⏳ line
   three times — 600s, 630s, 660s — one per heartbeat). A heartbeat reports
   the CURRENT state of the call, so it is a single line REPLACED in place, never
   stream content appended into `.tc-out` (liveToolOutput accumulates: `+=`).
   `tool.progress` is state; `tool.output` is stream. */
function toolBeat(data) {
  const tool = (data && data.tool) || "tool";
  const log = $("log");
  if (!log) return;                      // a beat is decoration: never throw
  const cards = Array.from(log.querySelectorAll(".toolcard.pending"));
  // A concurrent call of the SAME tool: the beat belongs to the NEWEST pending
  // card of that tool (the older one is another call, not this heartbeat).
  const card = cards.reverse().find(c => c.dataset.tool === tool);
  if (!card) return;
  const body = card.querySelector(".toolcard-body") || card;
  let el = card.querySelector(".tc-beat");
  if (!el) {
    el = document.createElement("div");
    el.className = "tc-beat";
    // decorative: rewritten every 30s, so never an assertive live region.
    el.setAttribute("aria-hidden", "true");
    body.insertBefore(el, body.firstChild);
  }
  // REPLACE, never append: N heartbeats => exactly ONE line.
  el.textContent = "⏳ still running · " + (data.elapsed_s || 0) + "s · "
                 + (data.summary || tool);
}

function _tidyThink() {
  document.querySelectorAll("#log details.think").forEach(det => {
    const t = (det.querySelector(".t") || {}).textContent || "";
    const m = det.closest(".msg");
    if (!t.trim()) { if (m) m.remove(); return; }
    // 2026-11-22: the word NEVER changes — only the live dot goes away when the block
    // is closed (rule 3: an in-flight state animates in place).
    det.classList.remove("live");
  });
}
function ensureThink() {
  if (!curThink) {
    _tidyThink();
    const d = document.createElement("div"); d.className = "msg ai think";
    // 2026-12-13 (operator: one thread style): the live block is the SAME
    // `_proseFold` row as a persisted CoT and a child's prose — `live` keeps
    // the pulsing dot while it streams. Same markup, same CSS, no doubles.
    // JAG-513 still holds: no `open` — only the user opens it.
    d.appendChild(_proseFold("Thought", "", { live: true }));
    // JAG-219b: keep the chain-of-thought ABOVE its answer regardless of which
    // channel streams first. A reasoning-first model put it above the answer, but
    // when the answer arrived first the CoT was appended BELOW — the position
    // looked random. Anchor it before the answer when one already exists.
    // 2026-12-13: with the turn group OPEN the reasoning nests WITH the work (the
    // group is the OUTERMOST container); only with no group does it keep the anchor
    // above the answer.
    _turnHeadPing();
    // 2026-12-14 (operator: a late Thought must never land after the answer): ONE
    // placement owner, shared with the reload path — the CoT folds with the turn's
    // work ABOVE the reply, or is anchored immediately before the answer. It is never
    // plain-appended (that put it under the answer, and under the answer's `turnfoot`).
    if (!_placeWork(d, curAns)) _logAppend(d);
    setCurThink(d); scroll();
  }
  return curThink.querySelector(".t");
}
function ensureAnswer() {
  if (!curAns) {
    const d = who("ai", "");
    if (curThink) { const _t = curThink.querySelector("details"); _t.open = false; _t.classList.remove("live"); }
    setCurAns(d); setCurThink(null);
    setCursorEl(document.createElement("span")); cursorEl.className = "cursor";
    d.querySelector(".bubble").appendChild(cursorEl);
  }
  return curAns.querySelector(".bubble");
}
function endStream() {
  flushThink();  // JAG-265: emit any buffered chain-of-thought before teardown
  // 2026-11-01: the answer render is throttled (appendAnswer). The turn's LAST
  // deltas can still be pending here — paint them once, unconditionally, before
  // the bubble handle is dropped. Without this the tail of a reply would only show
  // up on the next rebuild.
  if (_mdRaf) {
    try { clearTimeout(_mdRaf); cancelAnimationFrame(_mdRaf); } catch (e) {}
    _setMdRaf(null);
  }
  if (curAns) {
    const _b = curAns.querySelector(".bubble");
    if (_b && _b.dataset.raw != null) renderAnswerBubble(_b);
  }
  if (cursorEl) { cursorEl.remove(); setCursorEl(null); }
  _tidyThink();
  setCurAns(setCurThink(null));
  _setActiveScope(null);
  // 2026-12-16 (operator: "worked for … continues timing after end of turn"): this
  // is the ONE teardown every terminal path shares (the SSE `done`/`error` frame, a
  // lost stream, a failed start) and it never froze the header, so the 1s interval
  // kept counting for ever. Freeze at the TOTAL the turn ran — no server duration
  // here, so `_turnEnd` takes the wall-clock total. Idempotent: a turn already
  // frozen by `chat.final`/`chat.done` has no header left to re-time.
  _turnEnd();
}
/* JAG-166: the todo graph rendered IN the chat as a collapsible tree. Each node
 * is a <details>; while it is 'doing' it becomes the active scope, so thoughts,
 * tool cards and harness→LLM injections nest (indented) underneath it; on 'done'
 * it collapses and the next node takes over. */
const _todoOpenStorageKey = "sf_tctree_open";
const _chatScrollStorageKey = "sf_chat_scroll";
function _chatScrollMap() {
  try {
    const map = JSON.parse(localStorage.getItem(_chatScrollStorageKey) || "{}");
    return map && typeof map === "object" && !Array.isArray(map) ? map : {};
  } catch (e) { return {}; }
}
function _saveChatScrollState(sid, scrollTop) {
  if (!sid) return;
  const map = _chatScrollMap();
  map[sid] = Math.max(0, Number(scrollTop) || 0);
  try { localStorage.setItem(_chatScrollStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _chatScrollState(sid) {
  const map = _chatScrollMap();
  if (!Object.prototype.hasOwnProperty.call(map, sid)) return null;
  const top = Number(map[sid]);
  return Number.isFinite(top) ? Math.max(0, top) : null;
}
function _restoreChatScrollState(sid) {
  const top = _chatScrollState(sid), log = $("log");
  if (top === null || !log) return false;
  const behavior = log.style.scrollBehavior;
  log.style.scrollBehavior = "auto";
  // JAG-667: with `content-visibility: auto` the off-screen groups are height
  // ESTIMATES until they are measured, so the FIRST write lands short and the
  // height keeps GROWING for a few frames. Judging `_stick` from that half-laid
  // geometry (the caller used to do `_setStick(_nearBottom())` synchronously) said
  // "at the bottom" while the reader was mid-transcript, and the next appended
  // item pinned the chat away from the restored position — the pointer the
  // operator saw move on its own. The restore therefore OWNS the stick verdict:
  // it is settled in the frame where the height is re-measured, and every frame
  // where the height grew re-writes the saved position (the settle loop the pin
  // loop uses) instead of leaving a short read as the saved truth.
  let _lastH = -1, _n = 0, _quiet = 0;
  const _settle = () => {
    const _now = log.scrollHeight;
    if (_now !== _lastH) {
      // content still growing: keep the reader at the saved position and try again
      log.scrollTop = Math.min(top, Math.max(0, _now - log.clientHeight));
      _lastH = _now; _quiet = 0;
    } else {
      _quiet++;
    }
    if (_quiet < 3 && ++_n < 60) { requestAnimationFrame(_settle); return; }
    log.style.scrollBehavior = behavior;
    if (sessionId === sid) {
      _setStick(_nearBottom());          // verdict AFTER the height is real
      _saveChatScrollState(sid, log.scrollTop);
    }
    updateJump();
  };
  log.scrollTop = Math.min(top, Math.max(0, log.scrollHeight - log.clientHeight));
  requestAnimationFrame(_settle);
  return true;
}
function _forgetChatScrollState(sid) {
  if (!sid) return;
  const map = _chatScrollMap();
  if (!Object.prototype.hasOwnProperty.call(map, sid)) return;
  delete map[sid];
  try { localStorage.setItem(_chatScrollStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _pruneChatScrollState(sessions) {
  const map = _chatScrollMap();
  const live = new Set(sessions.map(s => s && s.id).filter(Boolean).map(String));
  let changed = false;
  Object.keys(map).forEach(sid => {
    if (!live.has(sid)) { delete map[sid]; changed = true; }
  });
  if (changed) {
    try { localStorage.setItem(_chatScrollStorageKey, JSON.stringify(map)); } catch (e) {}
  }
}
/* ---- composer drafts: the UNSENT text belongs to the SESSION ----------------
   2026-11-10 (operator): "se scrivo un draft e non lo invio, poi cambio sessione
   devo ritrovare il draft che c'era nell'altra sessione". A draft is not part of
   the transcript (the agent never sees it), so it is VIEW state, exactly like the
   reading position above — keyed by the session id, pruned against the live
   sessions, never a field of the backend session record. The session still owns
   it: created with it, gone when it is deleted.
   - saved while typing (debounced) + on blur + on page hide, so a fast switch
     right after a keystroke cannot lose the last word;
   - restored only into an EMPTY box: text just typed is never overwritten;
   - cleared when the text leaves the box (send / queue), so a sent message
     never comes back;
   - a paste over _DRAFT_MAX chars is not stored (the box keeps it; nothing is
     silently truncated, which would restore a partial message). */
const _draftStorageKey = "sf_drafts";
const _DRAFT_MAX = 100000;
let _draftTimer = null;
let _draftPending = null;   // {sid, text} captured at type time (sessionId may move)
function _draftMap() {
  try {
    const map = JSON.parse(localStorage.getItem(_draftStorageKey) || "{}");
    return map && typeof map === "object" && !Array.isArray(map) ? map : {};
  } catch (e) { return {}; }
}
function _draftSave(sid, text) {
  if (!sid) return;
  const map = _draftMap();
  const v = String(text == null ? "" : text);
  if (v.trim() && v.length <= _DRAFT_MAX) map[sid] = v;
  else delete map[sid];
  try { localStorage.setItem(_draftStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _draftSaveSoon(sid) {
  const inp = $("inp");
  _draftPending = { sid: sid || sessionId, text: inp ? String(inp.value || "") : "" };
  if (_draftTimer) return;
  _draftTimer = setTimeout(() => { _draftTimer = null; _draftFlush(); }, 250);
}
function _draftFlush() {
  const p = _draftPending;
  _draftPending = null;
  if (_draftTimer) { clearTimeout(_draftTimer); _draftTimer = null; }
  if (p) _draftSave(p.sid, p.text);
}
function _draftClear(sid) {
  if (!sid) return;
  if (_draftPending && _draftPending.sid === sid) _draftPending = null;
  _draftSave(sid, "");
}
function _draftRestore(sid) {
  const inp = $("inp");
  if (!inp || !sid) return false;
  if (String(inp.value || "").trim()) return false;   // never overwrite what is being typed
  const map = _draftMap();
  if (!Object.prototype.hasOwnProperty.call(map, sid)) return false;
  const text = String(map[sid] == null ? "" : map[sid]);
  if (!text) return false;
  inp.value = text;
  if (inp.style) inp.style.height = "";
  try { _growInp(); _renderCmdChips(); refreshSendBtn(); } catch (e) {}
  return true;
}
function _draftSwap(fromSid, toSid) {
  /* A session switch: the OUTGOING text was typed for the outgoing session, so it
     is flushed there and the box is then set to the INCOMING session's draft —
     empty when that session has none. Without the clear, the next keystroke in the
     new session would be appended to the old session's paragraph and saved under
     the new id. */
  const inp = $("inp");
  if (fromSid) { _draftSaveSoon(fromSid); _draftFlush(); }
  if (!inp) return;
  inp.value = "";
  if (inp.style) inp.style.height = "";
  if (toSid) {
    const map = _draftMap();
    if (Object.prototype.hasOwnProperty.call(map, toSid)) inp.value = String(map[toSid] || "");
  }
  try { _growInp(); _renderCmdChips(); refreshSendBtn(); } catch (e) {}
}
function _pruneDraftState(sessions) {
  const map = _draftMap();
  const live = new Set(sessions.map(s => s && s.id).filter(Boolean).map(String));
  let changed = false;
  Object.keys(map).forEach(sid => {
    if (!live.has(sid)) { delete map[sid]; changed = true; }
  });
  if (changed) {
    try { localStorage.setItem(_draftStorageKey, JSON.stringify(map)); } catch (e) {}
  }
}
/* A tab that is closed, backgrounded or reloaded flushes the pending keystrokes. */
window.addEventListener("pagehide", () => { _draftSaveSoon(sessionId); _draftFlush(); });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { _draftSaveSoon(sessionId); _draftFlush(); }
});
/* ---- end composer drafts ---- */
function _todoOpenMap() {
  try {
    const map = JSON.parse(localStorage.getItem(_todoOpenStorageKey) || "{}");
    return map && typeof map === "object" && !Array.isArray(map) ? map : {};
  } catch (e) { return {}; }
}
function _todoOpenState(sid) {
  const map = _todoOpenMap();
  return Object.prototype.hasOwnProperty.call(map, sid) && Array.isArray(map[sid])
    ? new Set(map[sid].map(String)) : null;
}
function _saveTodoOpenState(sid, ids) {
  if (!sid) return;
  const map = _todoOpenMap();
  map[sid] = [...new Set(ids.map(String))];
  try { localStorage.setItem(_todoOpenStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _forgetTodoOpenState(sid) {
  if (!sid) return;
  const map = _todoOpenMap();
  if (!Object.prototype.hasOwnProperty.call(map, sid)) return;
  delete map[sid];
  try { localStorage.setItem(_todoOpenStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _pruneTodoOpenState(sessions) {
  const map = _todoOpenMap();
  const live = new Set(sessions.map(s => s && s.id).filter(Boolean).map(String));
  let changed = false;
  Object.keys(map).forEach(sid => {
    if (!live.has(sid)) { delete map[sid]; changed = true; }
  });
  if (changed) {
    try { localStorage.setItem(_todoOpenStorageKey, JSON.stringify(map)); } catch (e) {}
  }
}
function _restoreTodoOpenState(sid) {
  const open = _todoOpenState(sid);
  if (open === null) return false;
  $("log").querySelectorAll("details.tctree").forEach(det => {
    det.open = open.has(String(det.dataset.id || ""));
  });
  $("log").querySelectorAll("details.tgroup").forEach(det => {
    det.open = open.has(String(det.dataset.chapter || ""));
  });
  return true;
}
document.addEventListener("toggle", e => {
  /* 2026-12-14: ONE delegated listener for every transcript fold (<details>
     tctree/tgroup/tcfold/hinj/think/subtrace/…): while the reader is stuck to
     the bottom, re-settle there — a fold growing #log left it short before.
     Guarded by _stick (a mid-transcript reader is never yanked) and never
     during a history replay, where _restoreChatScrollState owns the position.
     The pin is independent of the todo-open persistence below it. */
  if (_historyReplaySession !== sessionId && _stick && e.target.matches
      && e.target.matches("details") && e.target.closest("#log")) _pinLogBottom();
  if (_historyReplaySession === sessionId || !sessionId || !e.target.matches
      || !e.target.matches("details.tctree, details.tgroup, details.seqgroup")) return;
  const open = [
    ...[...$("log").querySelectorAll("details.tctree[open]")].map(d => d.dataset.id),
    ...[...$("log").querySelectorAll("details.tgroup[open]")].map(d => d.dataset.chapter)
  ].filter(Boolean);
  _saveTodoOpenState(sessionId, open);
}, true);
let _historyReplaySession = null;
let _historySeq = 0;   // JAG-485: generation of the newest loadHistory() run
let _historyGraphPending = new Map();

// M3: module exports
export { TOOL_SVG, _baseName, _hostOf, _argsObj, _proseFold, _toolArgsText, _toolUI, _toolNameHTML, _turnT0, _turnElapsed, _turnTimer, _turnHeadEl, _turnCounts, _turnCards, _citeIndex, _turnOrigins, _setTurnOrigin, _turnRebase, _TALLY_LABEL, _toolClass, _turnStart, _turnBegin, _turnAnchor, _turnClockHold, _turnClockRelease, _turnClockDrop, _turnHeadPing, _turnKids, _markSayWork, _takeSayWork, _turnTallyText, _turnPaint, _turnBump, _turnEnd, _turnAddPayload, _fav, _webBody, _sourcesRows, _sourcesEl, _attachSources, _resolveCitations, _wireToolName, _editStatSeen, _editRef, _fillEditStat, SUB_STATE, _SUB_LABEL, _subBind, _subEnsure, _subGroup, _subBump, _subStatus, _subDone, _subProse, _subTrace, _subCall, _subResult, _subOutput, _isChildFrame, toolCard, toggleTool, updateToolCard, liveToolOutput, _tidyThink, ensureThink, ensureAnswer, endStream, _todoOpenStorageKey, _chatScrollStorageKey, _chatScrollMap, _saveChatScrollState, _chatScrollState, _restoreChatScrollState, _forgetChatScrollState, _pruneChatScrollState, _draftStorageKey, _DRAFT_MAX, _draftTimer, _draftPending, _draftMap, _draftSave, _draftSaveSoon, _draftFlush, _draftClear, _draftRestore, _draftSwap, _pruneDraftState, _todoOpenMap, _todoOpenState, _saveTodoOpenState, _forgetTodoOpenState, _pruneTodoOpenState, _restoreTodoOpenState, _historyReplaySession, _historySeq, _historyGraphPending, _setCiteIndex, _setHistoryReplaySession, _bumpHistorySeq, _setTurnCards, _setTurnCounts, _setTurnElapsed, _setTurnHeadEl, _setTurnT0, _setTurnTimer, _refreshJobSheet};

// M3: globals for inline handlers / classic assets
window._hostOf = _hostOf;

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setCiteIndex(v) { _citeIndex = v; return v; }
function _setHistoryReplaySession(v) { _historyReplaySession = v; return v; }
function _bumpHistorySeq() { return ++_historySeq; }
function _setTurnCards(v) { _turnCards = v; return v; }
function _setTurnCounts(v) { _turnCounts = v; return v; }
function _setTurnElapsed(v) { _turnElapsed = v; return v; }
function _setTurnHeadEl(v) { _turnHeadEl = v; return v; }
function _setTurnT0(v) { _turnT0 = v; return v; }
function _setTurnTimer(v) { _turnTimer = v; return v; }
