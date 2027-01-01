/* JAG-283: attachments must be CLICKABLE in the chat — a file opens in the editor,
   an image in the image window, a skill/text is a note. The chips keep the real
   path, and the path also stays in the transcript so a reload re-linkifies it. */

// M3: cross-module imports
import { $, curAns, curThink, sessionId, uiIcon, setCurAns, setCurThink, setSessionId} from './01-core.js';
import { _activeNodeId, _activeScope, _atNode, _nowLast, _sysInjectEl, _updateNowBar, applyThreadTitles, loadThreadTitles, _setActiveScope, _setActiveNodeId, _setNowLast, _setSysInjectEl} from './02-chat-todos.js';
import { OPERATOR_SRC, authHeaders, authQS, scroll, who } from './03-pwa.js';
import { _draftClear, _historySeq, _isChildFrame, _markSayWork, _subBind, _subCall, _subDone, _subEnsure, _subOutput, _subProse, _subResult, _subStatus, _subTrace, _turnBegin, endStream, liveToolOutput, toolCard, updateToolCard } from './04-toolcards.js';
import { _applyFinalReply, _attachBlock, _attachmentPending, _attachments, _pendingUser, _pendingUserAdd, _pendingDrop, _renderAttach, _turnFoot, enqueueMsg, flushQueue, harnessDrop, harnessInject, hitlCard, pushThink, steerNow, _setAttachments} from './05-transcript.js';
import { openPluginMenu, openSkillMenu, toast } from './06-composer.js';
import { _abortDictation, _sendEpoch, _speakLastAnswer, _bumpSendEpoch} from './07-voice.js';
import { hideThread, loadHistory, newChat, resetChat, showThread } from './10-session-actions.js';

/* ONE dispatch for `/thread` (the palette entry and the handler map both call it, so
   they cannot drift). An unknown word is an ERROR, never a silent hide. */
function dispatchThread(sid, arg) {
  const w = String(arg || "").trim().toLowerCase();
  if (!w || w === "hide") return hideThread(sid);
  if (w === "show") return showThread(sid);
  toast("/thread takes no argument (hide) or `show` — got: " + w, "err");
  return null;
}
import { _renderPendingCtxItems, costLive, loadCosts, loadCtx, loadRole } from './11-context-costs.js';
import { compactNow } from './12-settings.js';
import { _commandTarget, _runDocCommand, applyGraphEvent, docUnlock, goalRec, goalVisible, graph, loadDocBar, loadGraph, loadPlan, setRun } from './13-plan-goal.js';
import { currentModel, loadApprovals, openContextDetails, openModelMenu, openSessionStatus, planContinuing, planIncomplete, restartService } from './14-models-approvals.js';
import { _actClear, _actIdle, _actIsWait, _actProgress, _actSet, _actSummary, _actWaitLabel, _adoptTurnChannel, _ctxOver, _lastFrame, _resumeIdFor, _statusBarShow, _streamedDone, _turnChannel, attachTurn, compactBarClear, compactBarShow, connectFeed, compactionActive, markDone, reconcileTurn, setRunning, settleLostStream, turnSSE } from './15-feed.js';
import { _skillsCache } from './16-tools-panels.js';
import { _kbSyncCurrent, _pv, esc, openPreview } from './19-knowledge-docs.js';
import { _attr, refreshEdits } from './20-git.js';
import { _isImage, _previewAll, appendAnswer, linkifyAll, showImage, _setPreviewAll} from './21-diff-markdown.js';
import { _renderCmdChips } from './23-layout-boot.js';

function _rawUrl(path) {
  return "/api/fs/raw?path=" + encodeURIComponent(path) + (authQS() ? "&" + authQS() : "") + (sessionId ? "&session=" + encodeURIComponent(sessionId) : "");
}
function _openAttachment(kind, path) {
  // 2026-11-21 (operator): "if i append in chat a pdf, doc, image, can i preview it
  // [before and after send, clicking its chip]?". A file with a path opens the
  // DEDICATED preview window (7d9d1e9cb947, `openPreview`): a PDF renders in a sandboxed
  // frame, markdown/CSV/sheets/slides are drawn, and ⋯ › editor covers what it
  // cannot inline. The editor DOCK was the old target and cannot show a PDF (it
  // painted raw bytes). One chip, so the before-send (composer) and after-send
  // (transcript) doors preview identically. An image keeps its lightbox window.
  if (kind === "img" && path) { showImage(_rawUrl(path)); return; }
  if (path) { openPreview(path); return; }
  toast("pasted text — nothing to open");
}
function _attachmentChips(atts) {
  if (!atts || !atts.length) return "";
  return '<div class="attrow">' + atts.map(a => {
    const p = (a && a.value && a.value.indexOf("file: ") === 0) ? a.value.slice(6).trim() : "";
    const isImg = p && _isImage(p);
    const kind = isImg ? "img" : (p ? "file" : "text");
    const ic = isImg ? "🖼" : (p ? "📄" : "📝");
    const title = p ? ("open " + p) : "pasted text";
    return '<span class="chatatt" data-kind="' + kind + '" data-path="' + _attr(p) +
      '" role="button" tabindex="0" title="' + _attr(title) + '">' + ic + " " + esc(a.label) + "</span>";
  }).join("") + "</div>";
}
/* JAG-431r11: split the model-facing attachment preamble off a stored user message
   so a RELOAD can render the clean text AND rebuild the clickable attachment chips
   (the live send path built them from the in-memory snapshot; a reload used to just
   strip the preamble, leaving an old attachment un-openable). Returns
   {atts:[{kind,label,value}], rest:<clean text>}. */
function _splitAttBlock(content) {
  const s = String(content || "");
  const m = s.match(/^The user attached the following[^\n]*\n((?:-[^\n]*\n)+)/);
  if (!m) return { atts: [], rest: s };
  const atts = m[1].split("\n").filter(Boolean).map(ln => {
    const v = ln.replace(/^-\s*/, "").trim();
    const isFile = v.indexOf("file: ") === 0;
    const label = isFile ? (v.slice(6).trim().split("/").pop() || "file") : v.slice(0, 40);
    return { kind: isFile ? "path" : "text", label: label, value: v };
  });
  return { atts: atts, rest: s.slice(m[0].length).replace(/^\n+/, "") };
}
function _bindAttachmentChips(root) {
  (root || document).querySelectorAll(".chatatt").forEach(el => {
    const go = () => _openAttachment(el.dataset.kind, el.dataset.path);
    el.onclick = go;
    el.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
  });
}

/* SL-3 / a81b48468504: ONE registry for the `/` commands. The BACKEND (`GET /api/slash`,
   `src/longrun/core/slash.py`) is the owner; this array is the FIRST-PAINT fallback
   and is replaced by the catalogue on boot. `run` = a UI action (it RUNS, the token
   is not a message); `insert` = what the token becomes when picked; `kind`/`doc`/
   `menu` tell the menu and `send()` who executes the row; `aliases` = the frontier
   alias pattern; `hint` is the ONE description, rendered in the menu AND in the
   chip tooltip. It lives next to the composer on purpose: it is declared before
   `send()`, so no boot-order (temporal dead zone) can make the interception miss it. */
let SLASH_COMMANDS = [
  { id: "goal", aliases: [], icon: "◎", kind: "goal", insert: "/goal ",
    hint: "run until evidence-backed completion; pauses on blocker, error, Stop, or a configured safety/policy stop" },
  { id: "plan", aliases: [], icon: uiIcon("map"), kind: "doc", doc: "plan", insert: "/plan ",
    hint: "write a reviewed plan document and lock the session until you approve it" },
  { id: "spec", aliases: [], icon: uiIcon("ruler"), kind: "doc", doc: "spec", insert: "/spec ",
    hint: "write spec.md + tasks.md + checklist.md under .longrun/documents/specs" },
  { id: "plugins", aliases: ["plugin"], icon: uiIcon("box"), kind: "menu", menu: "plugins", insert: "/",
    hint: "browse installed plugin bundles and the skills they carry" },
  { id: "skills", aliases: ["skill"], icon: uiIcon("puzzle"), kind: "menu", menu: "skills", insert: "/",
    hint: "list the skills in this menu — the choice lands as /<name> in the message",
    run: () => openSkillMenu() },
  { id: "compact", aliases: [], icon: "🗜", kind: "ui", insert: "",
    hint: "compact this session's context now",
    run: (sid) => compactNow(sid) },
  { id: "status", aliases: [], icon: "ⓘ", kind: "ui", insert: "",
    hint: "report everything about this session: identity, model, context saturation vs the max context, the plan and its open steps, approvals",
    run: (sid) => openSessionStatus(sid) },
  { id: "reset", aliases: [], icon: "↺", kind: "ui", insert: "",
    hint: "reset THIS chat: wipe its transcript, tool cards and plan — the same session stays",
    run: (sid) => resetChat(sid) },
  { id: "new", aliases: [], icon: "＋", kind: "ui", insert: "",
    hint: "start a fresh chat (a new session in THIS session's workspace) — nothing is deleted",
    run: (sid) => newChat(sid) },
  { id: "thread", aliases: ["hide"], icon: "◫", kind: "ui", insert: "",
    hint: "hide the chat thread up to now — the model keeps its whole context (the transcript is untouched; `/thread show` brings it back)",
    run: (sid, arg) => dispatchThread(sid, arg) },
  { id: "unlock", aliases: [], icon: "⏏", kind: "ui", insert: "",
    hint: "leave /plan or /spec mode: release the gate and forget that document",
    run: (sid) => docUnlock(sid) },
  { id: "context", aliases: ["ctx"], icon: "◔", kind: "ui", insert: "",
    hint: "this session's context: saturation, messages/tokens/budget and the full breakdown (the same card the inspector shows)",
    run: (sid) => openContextDetails(sid) },
  { id: "restart", aliases: [], icon: "⟳", kind: "ui", insert: "",
    hint: "restart the harness now — the same door the agent's harness tool uses",
    run: (sid) => restartService(sid) },
];
const SLASH_BY_ID = {};
function _indexSlash() {
  Object.keys(SLASH_BY_ID).forEach(k => { delete SLASH_BY_ID[k]; });
  (SLASH_COMMANDS || []).forEach(c => {
    if (!c || !c.id) return;
    SLASH_BY_ID[c.id] = c;
    (c.aliases || []).forEach(a => { SLASH_BY_ID[a] = c; });
  });
}
_indexSlash();
/* a81b48468504: the backend catalogue's session-scoped payloads (installed plugins and
   the documents folders). The commands themselves land in `SLASH_COMMANDS`. */
let _SLASH_PLUGINS = [];
let _DOCS = null;
/* USER-DEFINED `/` commands (data/commands.yaml, GET /api/commands).
   They join the SAME menu and the SAME send-time interception as the built-ins,
   but a BUILT-IN always wins its token: a user command can add, never shadow.
   The prompt is what the MODEL receives; `/name` is what the transcript shows —
   the same split send(text, display) already implements for skills. */
let USER_COMMANDS = [];
const _USER_BY_ID = {};
function _applyUserCommands(list) {
  const ok = (list || []).filter(c => c && c.name).map(c => ({
    id: String(c.name).toLowerCase(),
    aliases: (c.aliases || []).map(a => String(a).toLowerCase()),
    icon: "/", insert: "/" + c.name + " ",
    hint: c.description || "user command",
    user: true, prompt: c.prompt || "",
  })).filter(c => !SLASH_BY_ID[c.id] && !(c.aliases || []).some(a => SLASH_BY_ID[a]));
  USER_COMMANDS = ok;
  Object.keys(_USER_BY_ID).forEach(k => { delete _USER_BY_ID[k]; });
  ok.forEach(c => { _USER_BY_ID[c.id] = c; (c.aliases || []).forEach(a => { _USER_BY_ID[a] = c; }); });
}
async function loadUserCommands() {
  let r = {};
  try { r = await api("GET", "/api/commands"); } catch (_) { r = {}; }
  _applyUserCommands((r && r.commands) || []);
}
/* ONE lookup for a token: user commands first is safe because a user command
   with a built-in name was filtered out at load time. */
function _slashEntry(tok) { return _USER_BY_ID[tok] || SLASH_BY_ID[tok]; }
/* A message that IS a user command expands to its prompt (and keeps the rest as
   arguments). A REAL skill with that name still wins — the server resolves
   `/<name>` as a skill, so the composer must not pretend otherwise. */
function _expandUserCommand(raw) {
  const m = String(raw || "").match(/^\/([A-Za-z0-9_.\-]+)(?:\s+([\s\S]*))?$/);
  if (!m) return null;
  const tok = m[1].toLowerCase();
  const u = _USER_BY_ID[tok];
  if (!u) return null;
  if ((_skillsCache || []).some(s => String(s.name || "").toLowerCase() === tok)) return null;
  const rest = (m[2] || "").trim();
  return { text: rest ? (u.prompt + "\n\n" + rest) : u.prompt, display: "/" + u.id };
}
loadUserCommands();   // first paint can offer them; a failure leaves the built-ins
/* a81b48468504: the backend owns the catalogue; this fallback only covers the first
   paint and a failed fetch. The command rows replace `SLASH_COMMANDS`, so the
   menu, the chips and `send()` keep reading ONE table. */
/* a81b48468504: the backend catalogue carries DATA (id/icon/hint/kind/insert), never a
   JS callback. These three built-ins still execute LOCALLY, so the local action
   is re-attached by id after the catalogue replaces the fallback — otherwise
   `/skills` would open nothing and `/compact` would be a no-op. */
const _SLASH_RUN = {
  skills: () => openSkillMenu(),
  plugins: () => openPluginMenu(),
  compact: (sid) => compactNow(sid),
  status: (sid) => openSessionStatus(sid),
  reset: (sid) => resetChat(sid),
  new: (sid) => newChat(sid),
  thread: (sid, arg) => dispatchThread(sid, arg),
  unlock: (sid) => docUnlock(sid),
  context: (sid) => openContextDetails(sid),   // 2026-11-22: `/context` runs the RH card
  models: () => openModelMenu(),               // 2026-11-28: `/models` opens the model picker
  restart: (sid) => restartService(sid),  // 2026-11-22: `/restart` calls `harness.restart`
};
/* 2026-11-29 (operator: *"se lancio comandi come status non succede nulla nel chat
   thread"*): a composer UI command opens a modal/popover/toast but left the THREAD
   untouched, so a working command looked dead — the same defect `/restart` fixed on
   2026-11-25. Echo the token in the chat it was typed in, so the operator SEES which
   command ran. The commands that already write their own thread (goal/plan/spec go to
   the model; restart writes its own two rows) and `/reset` (the wipe IS the feedback)
   are never echoed here. DOM-only: it is a UI notice, not a message to the model. */
function _echoUiCommand(id, sid) {
  const S = sid || sessionId;
  if (!S || S !== sessionId) return;   // never write into a chat the operator left
  if (id === "reset" || id === "restart") return;
  who("user", "/" + id, null, OPERATOR_SRC);   // 2026-01-01: he typed it
}
function _applySlashCatalog(r) {
  if (!r || r.ok === false) return;
  if (Array.isArray(r.commands) && r.commands.length) {
    SLASH_COMMANDS = r.commands.map(c => Object.assign({}, c,
      _SLASH_RUN[c.id] ? { run: _SLASH_RUN[c.id] } : {}));
    _indexSlash();
  }
  _SLASH_PLUGINS = Array.isArray(r.plugins) ? r.plugins : [];
  _DOCS = (r.docs && typeof r.docs === "object") ? r.docs : null;
  if (Array.isArray(r.user_commands)) _applyUserCommands(r.user_commands);
  _renderCmdChips();
}
async function loadSlashCatalog() {
  let r = {};
  try {
    r = await api("GET", "/api/slash" + (sessionId ? "?session=" + encodeURIComponent(sessionId) : ""));
  } catch (_) { r = {}; }
  _applySlashCatalog(r);
}
// M3: deferred — loadSlashCatalog reads sessionId (let in 01-core), which may evaluate after us in the import cycle.
document.addEventListener("DOMContentLoaded", loadSlashCatalog);
/* SL-2: the commands a query matches, in declared order. An EMPTY query matches them
   all — that is the "submenu opener" the operator asked for: a bare "/" opens the
   COMMAND menu (the frontier pattern: Claude Code's /agents, /config open their own
   interface), it does not dump the skill catalogue. */
function _slashCmdHits(q) {
  const all = SLASH_COMMANDS.concat(USER_COMMANDS);
  if (!q) return all.slice();
  return all.filter(c => c.id.startsWith(q)
    || (c.aliases || []).some(a => a.startsWith(q)));
}
/* JAG-431r4b: function send(text, display) also accepts an optional `atts`
   snapshot so a QUEUED message flushed later still carries its attachment
   note/chips. */
async function send(text, display, atts) {
  const inp = $("inp");
  let raw = (text !== undefined ? text : inp.value).trim();
  if (!raw) return;
  // 2026-12-05: any Send invalidates an in-flight transcription's snapshot of the
  // box. Bumped here (once the text is known non-empty) so BOTH write-back paths
  // below — the browser recognizer and the whisper fallback — can tell.
  _bumpSendEpoch();
  // 2026-12-05 (operator, THIRD report: *"il Send deve annullare la trascrizione in
  // atto e immediatamente in tempo zero cancellare"*). The epoch alone was not enough:
  // it made a late transcript get DISCARDED, but the recording kept running, so the
  // operator was still dictating into a box whose message had already gone out and the
  // next `onresult` / the fallback's write-back put the text straight back. Sending is
  // a decision that ENDS dictation: stop every capture path NOW, synchronously, before
  // the turn is opened. `_abortDictation` is that ONE door (see its comment).
  _abortDictation();
  // 2026-11-24 (operator: *"se eseguo un comando in una chat … me lo fa in un'altra …
  // viene redirezionato ad un altra sessione"*): a slash command belongs to the session
  // that was on screen WHEN IT WAS TYPED. Capture it here — every action below receives
  // it, so an async session switch (an SSE event, a rail click) can never retarget the
  // command to another session. `_commandTarget` refuses instead of acting unseen.
  const _cmdSid = sessionId;
  // 2026-11-21 (operator: *"queue message doesn't work, the message is sent; steer
  // interrupts the current run"*): `turnSSE` is THIS page's handle. After a reload, or
  // with a turn started by the CLI or another tab, it is missing while the server is
  // mid-turn — so the queue/steer branch below was skipped and the message started a
  // NEW turn. Ask the server ONCE before deciding; if it says the session is live,
  // attach (the same channel a reload uses), so a queued message really queues.
  if (!turnSSE[sessionId]) {
    try {
      const live = await api("GET", "/api/chat/live");
      if (((live && live.active) || []).includes(sessionId) && !turnSSE[sessionId]) {
        attachTurn(sessionId, _resumeIdFor(sessionId));
      }
    } catch (_) { /* offline: the local state is all we have */ }
  }
  // v1051b: `/plan <request>` and `/spec <request>` are DOCUMENT commands — they call
  // the backend (which writes the file and locks the session) instead of shipping
  // the token to the model as prose. This check sits FIRST, before the attachment
  // guards and before the queue: a stuck Knowledge ingest or a live turn used to
  // swallow the command silently ("/spec does nothing": no bubble, no card, no HTTP
  // request — measured 2026-11-16). A document command touches no turn and no
  // attachment, so nothing here may block it. A real skill with that name still wins.
  const _docCall = raw.match(/^\/(plan|spec)\b[ \t]*([\s\S]*)$/i);
  if (_docCall && !(_skillsCache || []).some(s =>
        String(s.name || "").toLowerCase() === _docCall[1].toLowerCase())) {
    const _docKind = _docCall[1].toLowerCase();
    const _docAsk = ((_splitAttBlock(_docCall[2] || "").rest) || _docCall[2] || "").trim();
    if (!_docAsk) { toast("type the request after /" + _docKind, "warn"); return; }
    // A turn in flight owns this session's file; the document write must not race
    // it (the backend refuses too). Queue it like every other command: the next
    // idle flush re-enters this branch and runs it.
    if (turnSSE[sessionId] || compactionActive(sessionId)) {
      enqueueMsg({ raw: raw, text: raw, atts: [] });
      inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
      _draftClear(sessionId);
      toast("/" + _docKind + " queued — it runs when the session is idle", "ok");
      return;
    }
    // 2026-11-10 rule, extended to document commands: only a send FROM the box
    // empties the box and drops its draft. A QUEUED `/plan` flushed later must
    // leave whatever the operator is typing untouched.
    if (text === undefined) {
      inp.value = ""; if (inp.style) inp.style.height = ""; _draftClear(sessionId);
    }
    _renderCmdChips();
    // The planner has no tools and never receives attachments: say it, once,
    // instead of letting the operator assume the image was part of the plan.
    if (_attachments.length) {
      toast("/" + _docKind + " does not include the " + _attachments.length +
            " attachment(s) — they stay for your next message", "warn");
    }
    _runDocCommand(_docKind, _docAsk, _cmdSid);
    return;
  }
  if (_attachmentPending(sessionId)) {
    toast("Wait for Knowledge indexing to finish before sending.", "warn");
    return;
  }
  const _unindexed = _attachments.find(a => a.indexRequired && !a.ingested);
  if (_unindexed) {
    toast("Remove the attachment that failed Knowledge indexing before sending.", "err");
    return;
  }
  // SL-5: a message that IS one UI command (`/skills`, `/compact`, `/skill`) RUNS it
  // here instead of shipping the token to the model as prose — the frontier
  // behaviour (`/clear`, `/compact`) and the reason clicking SEND while the `/` menu
  // is open can never turn a UI command into a message. A real skill with that name
  // still wins, exactly as the server resolves it.
  // 2026-11-24: trailing whitespace is allowed — `/reset ` used to fall through and
  // reach the MODEL as prose, which is how a command could end up acting elsewhere.
  const _solo = raw.match(/^\/([A-Za-z0-9_.\-]+)\s*$/);
  if (_solo) {
    const _tok = _solo[1].toLowerCase();
    const _c = SLASH_BY_ID[_tok];
    const _ownSkill = (_skillsCache || []).some(s => String(s.name || "").toLowerCase() === _tok);
    if (_c && _c.run && !_ownSkill) {
      inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
      _draftClear(sessionId);   // it left the box: never restore it
      _echoUiCommand(_tok, _cmdSid);   // show WHICH command ran, in the chat it was typed in
      _c.run(_cmdSid); return;
    }
  }
  // A user-defined command expands to its PROMPT here, before anything is sent;
  // the transcript still shows `/name` (the send(text, display) split).
  const _uc = _expandUserCommand(raw);
  if (_uc) {
    inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
    _draftClear(sessionId);
    send(_uc.text, _uc.display, atts);
    return;
  }
  // JAG-278: attachments are prepended for the MODEL (read them first) and shown
  // to the user as a 📎 note; the chips are consumed once the message is sent.
  // JAG-431r4b: a QUEUED message flushed later must still show its 📎 note + chips —
  // its attachment snapshot rides in the queue item (the composer is already empty).
  const _attBlock = _attachBlock();
  const _attSnap = (Array.isArray(atts) && atts.length) ? atts.slice() : _attachments.slice();
  const _attNote = _attSnap.length ? "  📎 " + _attSnap.map(a => a.label).join(", ") : "";
  // 5955a8841bda: a message that STARTS with `/` is a COMMAND (`/goal`, `/research`, a
  // skill name). The composer used to put the attachment block FIRST, so the
  // server (`_apply_skill_slash` requires a leading `/`) never resolved it and the
  // command reached the model as plain text. A command keeps position 0.
  const _isCmd = raw.startsWith("/");
  const _rawMsg = _attBlock ? (_isCmd ? raw + "\n\n" + _attBlock
                                      : _attBlock + "\n\n" + raw) : raw;
  _setAttachments([]); _renderAttach(); _renderPendingCtxItems();
  // JAG-127b: a turn is already streaming → never open a second SSE (that is
  // what silently fought the running one). Queue it (flushed on `done`), or the
  // user can press ⇢ on the chip to steer the live turn.
  // 2026-12-08 (operator: *"i send message in msg box while compacting and it disappeared
  // not good it s a sequential first compact then the message qeuqed"*): a COMPACTION is
  // busy too. It is not a turn, so before this the message went out as a real turn on a
  // session the compaction was rewriting (or as a STEER with no turn to steer, which the
  // compaction's repaint then wiped from the screen) — and it was destroyed. It now takes
  // the queue branch, which is the ONLY branch that never loses what the operator typed.
  if (turnSSE[sessionId] || compactionActive(sessionId)) {
    // JAG-127b/c: the #qmode picker next to "send" decides queue vs steer.
    // 5955a8841bda: a STEER injects raw text into the running turn, where nothing resolves
    // a leading `/` — a command sent while a turn ran arrived as a plain string.
    // Commands are therefore always QUEUED: the next turn applies them.
    // 2026-12-08: and a compaction is never steered — a steer needs a RUNNING TURN and a
    // compaction has none, so `!compactionActive(sessionId)` is what stops a steer into
    // the void.
    if (!_isCmd && !compactionActive(sessionId)
        && (localStorage.getItem("sf_qmode") || "queue") === "steer") {
      _pendingUserAdd(sessionId, (_splitAttBlock(_rawMsg).rest || "").trim());
      who("user", "🎯 steer: " + raw + _attNote, null, OPERATOR_SRC);
      // W2: steer is a BOUNDARY INJECTION, not an interrupt — steerNow POSTs a
      // typed `steer_redirect` to the running turn (applied at the next step, the
      // step in flight untouched). Queue (below) is what waits for turn end.
      steerNow({ raw: _rawMsg, text: raw, atts: _attSnap });
      // 2026-12-09 (operator: a sent steer/queued message must leave the box —
      // the bubble + the queue strip already show it): release the composer the
      // moment the message is handed off. The steer bubble + the server-side
      // typed inbox event are the surviving copies; the draft is dropped so it
      // can never put the text back (the 2026-12-08 severe flush bug).
      inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
      _draftClear(sessionId);
    } else {
      // JAG-364: keep the user text + the attachment snapshot so the queue chip
      // can show WHAT is attached (raw is what the model will receive).
      // JAG-431r4: strip a leading `/goal` from the DISPLAY text — flushQueue calls
      // send(raw, text) and send() re-prepends "🎯 /goal ", which doubled the prefix.
      enqueueMsg({ raw: _rawMsg, text: raw.replace(/^\/goal[\s:]*/i, "").trim(), atts: _attSnap });
      // 2026-12-08: told, not silent — "not disruptive" means the message waits its turn
      // AND the operator can see that it does (the strip's count badge is the other half).
      if (compactionActive(sessionId) && !turnSSE[sessionId])
        toast("queued — sent when the compaction finishes", "ok");
      // 2026-12-09: same release as the steer branch — the chip + count badge say
      // it is queued, so the box must be free for the next message.
      inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
      _draftClear(sessionId);
    }
    // 2026-12-08 (operator: queued text must not be lost): the text was NEVER
    // lost — `enqueueMsg` above pushed it into the durable queue and rendered
    // its chip. 2026-12-09 (operator: a sent message must leave the box): the
    // composer is released right above, on BOTH branches — the queue strip's
    // chip + count (and the steer bubble) are the visible reminders, so the box
    // no longer duplicates them. A send that FAILED is a different path
    // (`send()` keeps the draft, which is the only copy left).
    return;
  }
  let msg = raw;
  // 2026-12-04: `/preview on|off` flips the session-wide default. Images are
  // HYPERLINKS unless asked for, and this is the "asked for" switch — handled on
  // the CLIENT, so it costs no model turn and works offline.
  const _pv = raw.match(/^\/preview(?:\s+(on|off))?\s*$/i);
  if (_pv) {
    _setPreviewAll(String(_pv[1] || "on").toLowerCase() !== "off");
    who("system", _previewAll
      ? "image preview ON for this session — images now render inline"
      : "image preview OFF — images are plain links (use [[img]] on one answer)");
    scroll();
    inp.value = ""; _draftClear(sessionId); return;
  }
  // JAG-92: "/goal <..." runs the SAME chat loop in autonomous mode (JAG-78) —
  // the model plans (write_todos) then executes end-to-end without asking.
  let mode = "";
  if (/^\/goal\b/i.test(msg)) { mode = "&mode=goal"; msg = msg.replace(/^\/goal[\s:]*/i, "").trim(); }
  // G-1: a PAUSED goal is a real state, not a hint — the server refuses the turn,
  // so say it here instead of opening a stream that dies with no visible reason.
  if (mode && goalVisible() && goalRec.goal.status === "paused") {
    toast("this goal is paused — press ▶ to resume it", "warn");
    return;
  }
  const _disp = (display !== undefined ? display : msg);
  // v863b: the SAME rule on the immediate path (queued messages were fixed above):
  // an attachment block must never displace a leading `/`, or the server never
  // resolves the command. Checked on `msg`, not on `_isCmd`: `/goal` is stripped
  // into `mode` and is no longer a command by the time it reaches the server.
  if (_attBlock) msg = msg.startsWith("/") ? msg + "\n\n" + _attBlock
                                          : _attBlock + "\n\n" + msg;
  inp.value = ""; if (inp.style) inp.style.height = ""; _renderCmdChips();
  // 2026-11-10: only a send that came FROM the box clears its draft. flushQueue
  // calls send(raw, text) for a queued message while the operator may be typing a
  // new paragraph in the box — that auto-send must not delete it (send() empties
  // the box on every path, so the draft is the only copy left).
  // 2026-11-24 (operator): a message is a COMMAND too — `/goal <text>` must run in
  // the chat it was typed in. `sessionId` can move during the `chat/live` probe
  // above, so the captured id wins; a screen that moved on never receives a bubble
  // that belongs to another chat (the transcript shows it when it is opened).
  let turnSession = _cmdSid || sessionId;
  const _moved = !!turnSession && turnSession !== sessionId;
  if (text === undefined) _draftClear(turnSession);   // the box that typed it
  if (_moved) toast("sent in the chat you left — open it to follow the reply", "warn");
  // 2026-11-11: this bubble must survive a transcript repaint whose snapshot was
  // taken before the server appended the message (see `_pendingUser`).
  const _pendingId = _pendingUserAdd(turnSession, (_splitAttBlock(msg).rest || "").trim());
  // 2026-11-16: the 8th arg is the MODEL-FACING text — the ↻ retry re-sends it
  // verbatim (attachments included) while the bubble keeps the clean display.
  // 2026-01-01: the OPERATOR's own composer door names itself as the source — the
  // only place in the UI allowed to paint a YOU bubble.
  const _uNode = _moved ? null
    : who("user", (mode ? "🎯 /goal " : "") + _disp + _attNote, null, OPERATOR_SRC, null, null, null,
          (mode ? "/goal " : "") + msg);
  if (_attSnap.length && _uNode) {
    const _bub = _uNode && _uNode.querySelector(".bubble");
    if (_bub) { _bub.insertAdjacentHTML("beforeend", _attachmentChips(_attSnap)); _bindAttachmentChips(_bub); }
  }
  setCurThink(setCurAns(null));
  // JAG-168: bind this turn to ITS session. It keeps streaming in the background
  // if the user switches away; output is painted ONLY while that session is on
  // screen (`live()`), so nothing is mixed into another log and nothing is lost.
  // f961feac94bf: the legacy SSE URL is kept as the FALLBACK path only (a server without
  // POST /api/chat/start). The turn itself is followed on the page's ONE feed.
  const url = "/api/chat/stream?message=" + encodeURIComponent(msg) + (turnSession ? "&session=" + turnSession : "") + mode + (currentModel() ? "&model=" + encodeURIComponent(currentModel()) : "") + (authQS() ? "&" + authQS() : "");
  let es = _turnChannel(turnSession, "");
  if (turnSession) { es._lrSid = turnSession; turnSSE[turnSession] = es; setRunning(turnSession, true); }
  // 2026-11-08: the server auto-compacts at the START of a turn when the prompt is over
  // its threshold (`prepare_session_for_turn`), and `over_threshold` is the same fact
  // the Context panel reads from /api/context — so the row appears for exactly that
  // condition and closes on the first token, the phase, or the compaction event.
  if (_ctxOver) compactBarShow(turnSession || sessionId, "compacting the context before the turn");
  const live = () => !!turnSession && turnSession === sessionId;
  const adopt = (s) => {  // very first message with no session: the server names it
    if (turnSession || !s) return;
    turnSession = s; es._lrSid = s; turnSSE[s] = es; setRunning(s, true);
    _adoptTurnChannel(es, s);   // f961feac94bf: the shared feed can now address this turn
    setSessionId(s); localStorage.setItem("sf_session", sessionId);
    _pendingUser.forEach(p => { if (!p.sid) p.sid = s; });   // 2026-11-11: it is THIS chat
    _kbSyncCurrent();   // JAG-526: a brand-new chat has its own (future) notebook
  };
  let _ended = false;
  const end = (reload, flush) => {
    if (_ended) return;          // f961feac94bf: `chat.stream.end` and `chat.done` both land here
    _ended = true;
    try { es.close(); } catch (e) {}
    if (turnSession && turnSSE[turnSession] === es) { delete turnSSE[turnSession]; _streamedDone[turnSession] = true; }
    setRunning(turnSession, false);
    // JAG-218: finished while the user was on ANOTHER session -> bell + toast.
    if (turnSession && !live()) markDone(turnSession);
    if (live()) {
      endStream();
      // A tool that needed approval during the turn is decided in the Inspector;
      // refresh its count at the end so a pending request is never invisible.
      if (typeof loadApprovals === "function") loadApprovals();
      if (reload) { loadPlan(); loadGraph(); loadCtx(); loadRole(); refreshEdits(); linkifyAll(); loadCosts(); loadDocBar();
        // JAG-506: the Files panel carries no tree anymore; the pending-changes
        // list refreshes through refreshEdits() above.
        // JAG-431j/431p: a finished turn may have added/renamed Turn.* groups — refresh
        // the labels from the ledger + chapters. NOTE: this does NOT rebuild the chat
        // (loadHistory APPENDS; it must only be called after clearing #log).
        loadThreadTitles(turnSession || sessionId).then(applyThreadTitles); }
      // JAG-431r4: only drain the queue on a genuine `done`. An SSE `error` (fired on
      // transient reconnects too) must NOT flush — with turnSSE deleted above,
      // flushQueue would send the queued message and open a SECOND concurrent turn
      // while the first is still running server-side.
      if (flush) flushQueue();
    }
  };
  // JAG-166: a new turn starts at top level; the previous turn's tree/system block stay in history.
  // JAG-431r8: the RENDER handlers (tools, harness injects, todo nodes, plan) are
  // shared with the re-attached stream via _bindRenderStream, so a turn started here
  // and one re-followed from a job render identically.
  const wire = (es) => {
    _bindRenderStream(es, live, adopt);
    es.addEventListener("chat.steer", e => { if (!live()) return; const d = JSON.parse(e.data);
      // JAG-431r4b: the local ⇢ / steer-mode paths already echoed this text, and the
      // server ALSO publishes chat.steer when the turn drains it — every steer then
      // rendered TWICE (the second copy showing the raw attachment block). Skip when
      // the last user bubble already carries the same text; steers arriving from
      // another tab/device still render.
      const _t = d.text || "";
      const _bubs = $("log").querySelectorAll(".msg.user .bubble");
      const _last = _bubs[_bubs.length - 1];
      if (_t && _last && _last.textContent.indexOf(_t) >= 0) return;
      who("user", "🎯 steer: " + _t, null, d.sender, null, null, d.sender_session); });
    es.addEventListener("done", () => { _speakLastAnswer(); end(true, true); });
    // JAG-431r4b: the terminal `event: error` frame (a turn that crashed server-side)
    // carried the error text but the handler just closed the stream — the turn looked
    // SILENT until a manual reload. Render the payload; a bare reconnect `error` has
    // no data and must stay quiet.
    es.addEventListener("error", e => { let d = null; try { d = JSON.parse(e.data); } catch (_) {}
      if (live() && d && d.error) who("ai", "⚠ " + d.error);
      if (d && d.error) { end(false, false); return; }
      // A bare reconnect/close carries no payload: the turn may still be alive on
      // the server (service restart, proxy) or already gone. Clearing blindly left
      // the composer in Stop mode forever — the server answers this.
      setTimeout(() => settleLostStream(turnSession, es), 700); });
  };
  wire(es);
  // f961feac94bf: START the turn with a SHORT authenticated request. The answer arrives on
  // the shared feed, so the browser holds no socket per turn; `idempotency_key`
  // makes one retry safe (the same turn, never a duplicate).
  let _startTries = 0, _started = false;
  const _startBody = { message: msg, idempotency_key: "ui-" + Date.now().toString(36)
    + "-" + Math.random().toString(36).slice(2, 10) };
  if (turnSession) _startBody.session = turnSession;
  if (currentModel()) _startBody.model = currentModel();
  if (mode === "&mode=goal") _startBody.mode = "goal";
  const _fallbackStream = () => {
    if (_started) return;
    _started = true;
    try { es.close(); } catch (e) {}
    if (turnSession && turnSSE[turnSession] === es) delete turnSSE[turnSession];
    es = new EventSource(url);          // the historical contract, unchanged
    if (turnSession) { es._lrSid = turnSession; turnSSE[turnSession] = es; setRunning(turnSession, true); }
    wire(es);
  };
  const _postStart = () => {
    fetch("/api/chat/start", { method: "POST",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(_startBody) })
      .then(async r => {
        if (r.status === 404 || r.status === 405 || r.status === 501) {
          const e = new Error("detached start unavailable"); e.code = "legacy"; throw e;
        }
        if (!r.ok) {
          let detail = ""; try { const j = await r.json(); detail = (j && (j.error || j.reason)) || ""; } catch (_) {}
          const e = new Error(detail || ("HTTP " + r.status));
          e.code = "refused"; e.retry = r.status >= 500; throw e;
        }
        return r.json().catch(() => ({}));
      })
      .then(out => {
        _started = true;
        if (out && out.turn_id) es._lrTurn = out.turn_id;
        if (out && out.session) adopt(out.session);
      })
      .catch(err => {
        if (err && err.code === "legacy") return _fallbackStream();
        if (_startTries++ === 0 && (!err || err.retry !== false)) return setTimeout(_postStart, 600);
        // 2026-12-29 (operator screenshot: a YOU bubble quoting my narration, a
        // message the server NEVER got — absent from the store, the journal and
        // events.db, then RE-PAINTED at the end of the thread on the next history
        // load). The optimistic bubble (`_pendingUserAdd` + `who("user", …)` above)
        // was never dropped when the send failed, so `_reconcilePendingUser`
        // re-painted it forever. Drop the pending entry and mark the bubble failed.
        _pendingDrop(turnSession, (_splitAttBlock(msg).rest || "").trim(), _pendingId);
        if (_uNode) {
          try {
            _uNode.classList.add("failed");
            const _b = _uNode.querySelector(".bubble");
            if (_b) _b.insertAdjacentHTML("beforeend",
              '<div class="sendfail">⚠ not sent — the server did not accept this message</div>');
          } catch (e) {}
        }
        if (live()) who("ai", "⚠ could not start the turn: " + ((err && err.message) || err));
        try { es.close(); } catch (e) {}
        if (turnSession && turnSSE[turnSession] === es) delete turnSSE[turnSession];
        setRunning(turnSession, false); endStream();
      });
  };
  _postStart();
}

/* 2026-12-14 (operator: TWO parallel batch children each showed a SECOND card
   stuck on `working`): a BATCH subagent's `tool.call` (the SJ hook) carries no
   `subagent_id` — the backend assigns the id only when the child spawns — so the
   `subagent.start` frame could not find it and painted a second anchor. ADOPT the
   pending call card instead: the child's `goal` is the call's `aim` plus its
   dependency input, so the LONGEST/most specific `aim` that PREFIXES the goal
   wins; with no prefix match the oldest pending call card is taken (FIFO, the
   order the scheduler emitted them). No pending call card (a harness-launched
   child) returns null so the caller paints its own. */
function _pendingSubCall(goal) {
  const scope = document.querySelector("#log") || document;
  const cards = Array.from(
    scope.querySelectorAll('.toolcard.pending[data-tool="subagent"]'))
    .filter(c => !c.dataset.sub);
  if (!cards.length) return null;
  const g = String(goal || "");
  const byAim = cards.find(c => {
    const a = String(_argsObj(c._toolArgs).aim || "");
    return a && g.indexOf(a) === 0;
  });
  return byAim || cards[0] || null;
}
/* JAG-431r8: ONE binder for the turn's RENDER events, shared by the live own-turn
   stream (`send`) and the re-attached background/job stream (`attachTurn`). Before,
   `attachTurn` handled ONLY chat.delta — so while a turn the browser did not begin
   (a job/routine/another tab) was running, the chat showed the answer text but NO
   tool cards, harness injects or todo-node updates, and they appeared only after the
   turn ended (a reload). Sharing the handler set removes that drift AND the
   duplication. `adopt` lets the own-turn path name a brand-new session. */
function _bindRenderStream(es, live, adopt) {
  adopt = adopt || (() => {});
  // 2026-11-01: the server stamps this stream with a NAMED `heartbeat` every few
  // seconds (sse.py:heartbeat_frame). `EventSource` fires no `error` when the peer
  // disappears without a FIN (WiFi handover, laptop sleep, a proxy holding the
  // socket), so a handle alone proved nothing — `reconcileTurn` read the dead
  // handle as "a live stream is authoritative" and the chat painted nothing until
  // a manual ↻. This is the liveness signal that watchdog reads.
  es._lrSeen = Date.now();
  es.addEventListener("heartbeat", () => { es._lrSeen = Date.now(); });
  es.addEventListener("chat.run", e => { const d = JSON.parse(e.data); adopt(d.session);
    setRunning(d.session, true); if (!live()) return; setRun(d.run_id);
    _actSet(d.session || sessionId, "model", "waiting for the model");
    // 2026-12-14: a turn this tab did not begin (a verifier/job/teammate CONTINUE)
    // gets its OWN "Worked for" fold here — `chat.run` is the one turn boundary, and
    // without this the continuation re-timed the PREVIOUS turn's frozen header.
    _turnBegin();
    _setActiveScope(null); _setActiveNodeId(null); _setNowLast(""); _setSysInjectEl(null); _updateNowBar(); });
  // 2026-11-08 (operator): the "waiting for the model — the harness is between you and
  // the provider" sentence is GONE. The event still carries a real fact: once the
  // provider call starts, any compaction that ran before it is over.
  es.addEventListener("chat.phase", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    compactBarClear(d.session);
    if (!live()) return;
    // 2027-01-01: this event already carried the fact — the activity line
    // names the model wait and clocks it; `idle` flips it to the brief
    // between-steps state until the next tool.call / delta replaces it.
    if (d.phase === "model") _actSet(d.session || sessionId, "model",
      "waiting for the model" + (d.model ? " \u00b7 " + d.model : ""));
    else if (d.phase === "idle") _actIdle(d.session || sessionId); });
  // 22e1118435cf (IR-9): a COLD-model load is a bounded wait (up to MODEL_LOAD_TIMEOUT) that
  // used to show nothing live — the session looked frozen before the first token. It
  // rides the status bar (animated dot + label + elapsed) and is cleared by the next
  // `chat.phase` / `chat.delta` once the provider call actually starts. An in-place
  // state, never a chat sentence (the 2026-11-08 "waiting for the model" bubble stays gone).
  // 2027-01-01: a turn DRAINED by a service restart parks — the activity
  // line says so, and the parked state survives the turn-end signals
  // (_actClear) until the turn really resumes or the operator switches away.
  es.addEventListener("chat.parked", e => { if (!live()) return;
    _actSet(sessionId, "parked", "turn parked \u2014 resumes when the service returns"); });
  es.addEventListener("model.loading", e => { if (!live()) return;
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    _statusBarShow(d.model ? ("loading model " + d.model + "\u2026") : "loading model\u2026"); });
  // 22e1118435cf: a FAILED cold load must never leave the bar stuck on "loading\u2026" — clear it;
  // the failure itself is surfaced as the turn's error reply (`chat.error`).
  es.addEventListener("model.load_failed", e => { if (!live()) return;
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    compactBarClear(d.session); });
  // JAG-465: a turn triggered by ANOTHER agent (a `dispatch` from a coordinator) is
  // announced by `chat.user`; the receiver's own chat must show the ASSIGNMENT as it
  // starts, not only after a reload. The bubble is attributed to the sender and
  // carries the link back to the dispatcher's card. Deduped: a turn this tab started
  // already rendered its own user bubble.
  es.addEventListener("chat.user", e => { let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    adopt(d.session);
    if (!live() || d.session !== sessionId) return;
    // 2026-11-11: a STEER is announced by `chat.steer` (with its 🎯 label) and by
    // `chat.user` (steer=True) right after it — one event owns the bubble, so it is
    // never drawn twice (once labelled, once bare).
    if (d.steer) return;
    const txt = String(d.text || "");
    const clean = (_splitAttBlock(txt).rest || "").trim();
    const last = [...document.querySelectorAll("#log .msg.user .bubble")].pop();
    if (last && clean && (last.textContent || "").trim() === clean) return;
    who("user", clean || txt, null, d.sender, d.subjob, null, d.sender_session); });
  es.addEventListener("graph.node.added", e => { if (live()) applyGraphEvent(JSON.parse(e.data)); });
  es.addEventListener("graph.node.updated", e => { if (live()) applyGraphEvent(JSON.parse(e.data)); });
  // 2026-11-15: tool cards and injects carry the STEP they belong to (`node`), so
  // the work nests under its todo as it happens — the same place a reload puts it.
  es.addEventListener("harness.inject", e => { if (live()) { const d = JSON.parse(e.data); _atNode(d.node); harnessInject(d); } });
  es.addEventListener("harness.drop", e => { if (live()) harnessDrop(JSON.parse(e.data)); });
  es.addEventListener("cost.usage", e => { if (live()) costLive(JSON.parse(e.data).call); });
  es.addEventListener("chat.delta", e => { const d = JSON.parse(e.data); adopt(d.session);
    compactBarClear(d.session);     // tokens are arriving: no compaction is running
    if (!live()) return;
    _actSet(d.session || sessionId, "reply", d.channel === "think" ? "thinking" : "writing the reply");
    if (d.channel === "think") { pushThink(d.text); } else { appendAnswer(d.text); }
    scroll(); });
  // 2026-11-01: every `chat.delta` frame now carries its durable `id:`. Keeping the
  // last one lets a recovered socket re-attach from HERE instead of replaying the
  // whole turn into a bubble that already shows it (duplicated text/cards).
  es.addEventListener("chat.delta", e => { if (e.lastEventId) { es._lrId = e.lastEventId;
    // RH-10: remember it per session too, so a RE-ATTACH resumes here instead of
    // replaying the whole turn into a log that already shows it.
    if (es._lrSid) _lastFrame[es._lrSid] = { id: e.lastEventId, gen: _historySeq }; } });
  // JAG-1: the `tool.call` event carries the ARGS — pass them so the card shows
  // WHAT was launched (and with which input) the moment it starts, not only when
  // the result lands. `tool.output` then streams the output live into the same card.
  // 2026-12-06: a child frame (`subagent_id`) nests under the card that spawned it.
  // The parent's own subagent call/result are excluded by `_isChildFrame`, so they
  // still render as the top-level card that HOLDS the child.
  es.addEventListener("tool.call", e => { const d = JSON.parse(e.data); if (!live()) return;
    if (_isChildFrame(d)) { _subCall(d); return; }
    _atNode(d.node);
    const _asum = _actSummary(d.tool, d.args);
    _actSet(sessionId, _actIsWait(d.tool) ? "wait" : "tool",
            _actIsWait(d.tool) ? _actWaitLabel(_asum, d.tool) : _asum);
    // 2026-12-13 (operator: *"the last doesn't produce intermediate output, only at the
    // end … Trae gives it mid-through"*): the model's NARRATION before this call — the
    // prose it wrote to explain the step — used to be discarded. Paint it as an
    // assistant row BEFORE the card (same markup a reload rebuilds from `v.say`).
    // 2026-12-13: mark it as WORK so it folds into the turn header WITH the card and the
    // thoughts instead of clumping BELOW the whole fold.
    if (d.say) { _markSayWork(); who("ai", d.say, null); }
    toolCard(d.tool, d.args); });
  es.addEventListener("tool.result", e => { const d = JSON.parse(e.data); if (!live()) return;
    if (_isChildFrame(d)) { _subResult(d); return; }
    updateToolCard(d);
    _actSet(sessionId, "model", "waiting for the model"); });
  es.addEventListener("tool.output", e => { const d = JSON.parse(e.data); if (!live()) return;
    _actProgress(sessionId);
    if (_isChildFrame(d)) { _subOutput(d); return; }
    liveToolOutput(d); });
  // 2026-12-31 (operator: a long tool showed NOTHING — the session looked
  // dead for 7+ minutes inside one shell.exec): the harness now heartbeats
  // `tool.progress` every 30s for an in-flight call. Paint it into the
  // call's card; if this tab never saw the `tool.call` (history view /
  // re-attach), OPEN the card from the heartbeat so the running call is
  // visible at all. One card per call: an existing pending card is reused.
  es.addEventListener("tool.progress", e => { const d = JSON.parse(e.data); if (!live()) return;
    if (_isChildFrame(d)) return;
    const open = Array.from(document.querySelectorAll(".toolcard.pending"));
    if (!open.some(c => c.dataset.tool === d.tool)) toolCard(d.tool, { command: d.summary || "" });
    toolBeat(d);
    // 2027-01-01: the same heartbeat feeds the activity line — re-anchored
    // to the server's elapsed, so a tab that attached late still clocks the
    // call from its real start.
    const _bs = d.summary || d.tool;
    _actSet(sessionId, _actIsWait(d.tool) ? "wait" : "tool",
            _actIsWait(d.tool) ? _actWaitLabel(_bs, d.tool) : _bs,
            Date.now() - (d.elapsed_s || 0) * 1000); });
  // The child's own prose and lifecycle: what the subagent is doing, in its block.
  es.addEventListener("subagent.start", e => { const d = JSON.parse(e.data); if (!live()) return;
    let st = _subEnsure(d.subagent_id);
    if (!st && d.subagent_id) {
      // 2026-12-13 (operator: see the child MID-through, inputs first): a
      // harness-launched subagent has no registry `tool.call`, so no card was
      // ever bound — every live child frame died in `_subCall`/`_subProse`.
      // The start frame IS the anchor: paint the call card now (input first),
      // and the child's tool rows nest under it as they stream in.
      // 2026-12-14 (operator: TWO parallel batch children each stayed `working`
      // forever, answer rendered below an orphan badge): a BATCH child's call card
      // carries no `subagent_id`, so this painted a SECOND anchor and left the call
      // card orphaned. ADOPT the pending call card instead — ONE card per child,
      // and the result closes the one it belongs to.
      const reuse = _pendingSubCall(d.goal);
      if (reuse) {
        st = _subBind(reuse, d.subagent_id, true);
      } else {
        const card = toolCard("subagent",
          { role: d.role || "", aim: d.goal || "", subagent_id: d.subagent_id });
        st = _subBind(card, d.subagent_id, true);
      }
    }
    if (st) _subStatus(st, "live", "working"); });
  es.addEventListener("subagent.done", e => { const d = JSON.parse(e.data); if (!live()) return;
    const st = _subEnsure(d.subagent_id);
    // 2026-12-14: the frame now carries the verdict `ok`/`error` (`_verdict`), so a
    // child cut by the anti-spin guard (`status "done"`, `termination no_progress`)
    // is painted FAILED with its cause, not as a success. `status` is the fallback
    // for a frame from an older producer.
    if (st) _subDone(st,
      d.ok !== undefined ? !!d.ok : (d.status !== "error" && d.status !== "failed"),
      d.steps, d.error || "");
    // 2026-12-13 (operator: the nested journal must survive the end of the
    // run): a harness-launched child never got a `tool.result` with a run id,
    // so no "Subagent activity" loader was ever added. The done frame carries
    // the child run id now — hang the replay loader off the anchor card.
    if (st && st.card) _subTrace(st.card, d.run_id); });
  es.addEventListener("agent.thought", e => { const d = JSON.parse(e.data); if (!live()) return;
    if (!d.subagent_id) return;
    const st = _subEnsure(d.subagent_id); if (st) _subProse(st, d.thought); });
  es.addEventListener("agent.finish", e => { const d = JSON.parse(e.data); if (!live()) return;
    if (!d.subagent_id || !d.summary) return;
    const st = _subEnsure(d.subagent_id); if (st) _subProse(st, d.summary, "done"); });
  /* 19dd19c1c905: approval.request and improve.proposal are NOT bound here. connectFeed
     already subscribes to both on the always-on feed stream, so handling them in
     the per-turn stream too rendered EVERY approval and EVERY proposal twice (the
     operator saw five identical "improvement proposal" cards). One event, one
     binding; the feed listener is the wider one (it also carries events with no
     session at all). */
  es.addEventListener("plan.incomplete", e => { if (live()) planIncomplete(JSON.parse(e.data)); });
  es.addEventListener("plan.continuing", e => { if (live()) planContinuing(JSON.parse(e.data)); });
  // 2026-11-15: `plan.stopped` is NOT drawn as its own bubble any more — the stop
  // label rides on the persisted turn summary (`.turnfoot`), so it survives reload.
  es.addEventListener("hitl.request", e => { if (live()) hitlCard(JSON.parse(e.data)); });
  // 2026-11-11: the canonical reply of THIS turn (what a reload would show). The
  // deltas carried the model's draft; a synthesised ending (goal incomplete, no
  // answer, a JSON action replaced by a summary) differs from it and used to arrive
  // only on a reload — "in sessione devo vedere tutto quello che succede".
  es.addEventListener("chat.final", e => { if (!live()) return;
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    compactBarClear(d.session);   // 22e1118435cf: a finished turn leaves no status bar behind
    _actClear(d.session || sessionId, true);   // 2027-01-01: and no activity line
    _applyFinalReply(d); });
  // 22e1118435cf (IR-9): a turn that ENDS with no reply used to leave the chat silent until a
  // reload (the error reply is persisted, but nothing painted live). Render the SAME
  // assistant error bubble the reload shows (`memory/stores.ERROR_PREFIX`), deduped
  // against a reply this tab already painted.
  es.addEventListener("chat.error", e => { if (!live()) return;
    let d = {}; try { d = JSON.parse(e.data) || {}; } catch (_) {}
    compactBarClear(d.session);
    _actClear(d.session || sessionId, true);
    const txt = "\u26a0\ufe0f error: " + (d.error || "the turn ended without a reply");
    const last = [...document.querySelectorAll("#log .msg.ai .bubble")].pop();
    if (last && String(last.dataset.raw || "").trim() === txt.trim()) return;
    who("ai", txt); });
  es.addEventListener("verify.run", e => { if (!live()) return; const d = JSON.parse(e.data);
    if (d && d.ran) who("ai", (d.green ? "\u2705 verifier green" : "\u26d4 verifier RED \u2014 change reverted") + " \u00b7 " + (d.path || "").split("/").pop() + (d.duration_ms ? " \u00b7 " + d.duration_ms + "ms" : "")); });
  // 2026-11-15: the turn summary is NOT a new transient bubble any more — it is a
  // footer on the answer that the persisted message meta rebuilds on reload. This
  // event only fills it (or an error bubble) with the ledger's exact numbers.
  es.addEventListener("run.metrics", e => { if (!live()) return;
    let m = {}; try { m = (JSON.parse(e.data) || {}).metrics || {}; } catch (_) {}
    const last = [...document.querySelectorAll("#log .msg.ai")].pop();
    // chat.final already painted the turn's own summary: never overwrite it with the
    // ledger's slightly different stop vocabulary (flicker).
    if (last && !last.querySelector(":scope > .turnfoot")) _turnFoot(last, m); });
  es.addEventListener("bestofn.chosen", e => { if (!live()) return; const d = JSON.parse(e.data); who("ai", "\ud83c\udfb2 best-of-N: picked the best of " + d.n + " samples"); });
}

/* 2026-12-26 (freeze incident): EVERY api() call carries a bounded timeout — the
 * same AbortController pattern tokenState (03-pwa.js) already uses. The server is
 * single-GIL and can stall for minutes under load or across a restart; an
 * unbounded fetch then never resolves and never rejects, so the calling panel
 * sits blank/frozen forever with no error to show. The timeout turns the stall
 * into the ordinary failure the callers already handle. opts.timeoutMs overrides
 * the default (0 disables); an explicit opts.signal wins over the controller. */
const API_TIMEOUT_MS = 20000;
async function api(method, path, body, opts) {
  const _o = { ...(opts || {}) };
  let _timer = null;
  if (!_o.signal) {
    const _ctl = new AbortController();
    _o.signal = _ctl.signal;
    const _ms = _o.timeoutMs == null ? API_TIMEOUT_MS : _o.timeoutMs;
    if (_ms > 0) _timer = setTimeout(() => _ctl.abort(), _ms);
  }
  delete _o.timeoutMs;
  let r;
  try {
    r = await fetch(path, { method, headers: {...authHeaders(), "Content-Type": "application/json"},
                            body: body ? JSON.stringify(body) : undefined, ..._o });
  } finally {
    if (_timer) clearTimeout(_timer);
  }
  // 2026-12-12 (operator's screenshot: `/restart` accepted, then "could not read the
  // build identity (502 )" and the page needed a manual reload). A proxy in front of
  // the harness (tailscale serve) answers while the unit is down, and its gateway
  // error has an EMPTY body — so the two branches below returned a STRING message
  // with no numeric status at all. `http_status` is that status: a caller must be
  // able to tell "the proxy answered for an absent service" (502/503/504) from "the
  // service answered and refused me" (401/403), and only the number makes that
  // possible. HTTP/2 sends no reason phrase, so the message must not trail a space.
  const _why = (r.status + (r.statusText ? " " + r.statusText : "")).trim();
  if (!r.ok) {
    let ee = null;
    try { ee = await r.json(); } catch (e) { ee = null; }
    if (ee && typeof ee === "object") return {...ee, http_status: r.status};
    return { error: _why, http_status: r.status };
  }
  // JAG-431r4: a 2xx with an empty/non-JSON body (common for POST/DELETE) made
  // `r.json()` throw a SyntaxError that callers did not catch — the action then
  // failed silently. Treat an unparseable success body as `{}`.
  try { return await r.json(); } catch (e) { return {}; }
}

/* ---- sessions ---- */

// M3: module exports
export { _rawUrl, _openAttachment, _attachmentChips, _splitAttBlock, _bindAttachmentChips, SLASH_COMMANDS, SLASH_BY_ID, _indexSlash, _SLASH_PLUGINS, _DOCS, USER_COMMANDS, _USER_BY_ID, _applyUserCommands, loadUserCommands, _slashEntry, _expandUserCommand, _SLASH_RUN, _echoUiCommand, _applySlashCatalog, loadSlashCatalog, _slashCmdHits, send, _bindRenderStream, api };

// M3: globals for inline handlers / classic assets
window.api = api;
window.send = send;
