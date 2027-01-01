/* JAG-117: creating a session asks which local folder to open it in. */

// M3: cross-module imports
import { $, TOKEN, curAns, curJob, curThink, sessionId, uiIcon, setCurAns, setCurThink, setSessionId, setCurJob} from './01-core.js';
import { _activeNodeId, _activeScope, _chatNodes, _chatSections, _cmpStr, _flushHistoryGraphEvents, _turnGroup, _turnGroupKids, _headGroup, _headGroupClose, _logAppend, _openSection, _placeWork, _restoreGroupCycle, _setRailBadge, _updateNowBar, applyThreadTitles, loadThreadTitles, _setActiveNodeId, _setActiveScope, _setTurnGroup, _setTurnN, _setTurnNBase} from './02-chat-todos.js';
import { _jumpLogToBottom, _nearBottom, _stick, buildDotRail, who, _setStick} from './03-pwa.js';
import { _attachSources, _draftClear, _draftSwap, _historyGraphPending, _historyReplaySession, _historySeq, _markSayWork, _restoreChatScrollState, _restoreTodoOpenState, _setTurnOrigin, _turnClockDrop, _turnClockRelease, _turnEnd, toolCard, updateToolCard, _bumpHistorySeq, _setHistoryReplaySession} from './04-toolcards.js';
import { _attachments, _goalVerdictRow, _reconcilePendingUser, _renderAttach, _repaintChatNodes, _resetChatTree, _syncAttachmentBusyUI, _turnFoot, chatNodeAdd, harnessInject, hitlCard, renderQueue, renderThink, _setAttachments} from './05-transcript.js';
import { toast } from './06-composer.js';
import { _attachmentChips, _bindAttachmentChips, _splitAttBlock, api, send } from './08-slash-send.js';
import { _agentNum, _setForceExpandActive, loadSessions } from './09-sessions.js';
import { _renderPendingCtxItems, loadCosts, loadCtx, loadRole, splitThinkTail } from './11-context-costs.js';
import { _commandTarget, _docBarForget, _focusPlanNode, graph, loadDocBar, loadGraph, loadPlan, planNodes, setGraph} from './13-plan-goal.js';
import { _sessList, _sessModel, _sessTitle, modelLabel } from './14-models-approvals.js';
import { _feedReplay, closeAside } from './15-feed.js';
import { confirmDelete, loadRules, setWorkspace } from './16-tools-panels.js';
import { scheduleDiagnosticsRefresh } from './17-settings-window.js';
import { cbStatus } from './18-inspector.js';
import { esc } from './19-knowledge-docs.js';
import { _editsBase, _setEditsBase} from './20-git.js';
import { _chatSearchApply, linkifyAll } from './21-diff-markdown.js';

async function newSession() {
  $("nsTitle").value = "session " + new Date().toLocaleTimeString();
  $("nsResult").textContent = "";
  /* JAG-126: default the new session to the folder you are working in (else the
   * global default / last used). Never a hardcoded repo path. */
  let ws = "";
  if (sessionId) {
    try { const w = await api("GET", "/api/workspace?session=" + encodeURIComponent(sessionId)); ws = w.workspace || ""; }
    catch (e) {}
  }
  if (!ws) { try { const w = await api("GET", "/api/workspace"); ws = w.default || w.workspace || ""; } catch (e) {} }
  $("nsWs").value = ws;
  $("newSessDlg").hidden = false; $("nsBackdrop").hidden = false; $("nsTitle").focus();
}
function closeNewSess() {
  $("newSessDlg").hidden = true; $("nsBackdrop").hidden = true;
  // projmenu-groupsort: a project-locked dialog must not leak its lock — the
  // next plain "+ new session" gets an editable folder again.
  _nsLockWs = null;
  const _inp = $("nsWs"), _br = $("nsBrowse");
  if (_inp) { _inp.disabled = false; _inp.title = ""; }
  if (_br) _br.disabled = false;
}
/* projmenu-groupsort: the project ⋮ "New session agent" — the ONE new-session
   dialog, no second copy, with the folder preset AND locked to that project's
   workspace. Creation still flows through createNewSession (same path, same
   validation); the lock only removes the choice. */
let _nsLockWs = null;
async function newSessionIn(ws) {
  _nsLockWs = ws || null;
  await newSession();
  if (_nsLockWs) {
    const _inp = $("nsWs"), _br = $("nsBrowse");
    if (_inp) { _inp.value = _nsLockWs; _inp.disabled = true;
      _inp.title = "locked to this project — open a plain new session to choose another folder"; }
    if (_br) _br.disabled = true;
  }
}
/* JAG-426: rewind surface — pick one of the session's user-message anchors and
   restore the plan/tasks/transcript + the files the HARNESS wrote back to just
   BEFORE that message. The user's own hand-edits are never touched. */
async function openRewindDlg(sid) {
  const list = $("rwList"), res = $("rwResult");
  list.innerHTML = "<div class=\"remaining\">loading…</div>"; res.textContent = "";
  $("rwBackdrop").hidden = false; $("rwDlg").hidden = false;
  loadCheckpoints(sid);
  let data = {};
  try { data = await api("GET", "/api/checkpoints?session=" + encodeURIComponent(sid)); } catch (e) {}
  const marks = (data && data.marks) || [];
  if (!marks.length) { list.innerHTML = "<div class=\"remaining\">no turn anchors yet — send a message first.</div>"; return; }
  list.innerHTML = "";
  marks.slice().reverse().forEach(mk => {
    const idx = mk.msg_index;
    const ts = mk.ts ? new Date(mk.ts * 1000).toLocaleString() : "";
    const b = document.createElement("button");
    b.innerHTML = `msg #${idx} &nbsp;·&nbsp; ${esc(mk.label || "turn")} <span class="remaining">${ts}</span>`;
    b.onclick = () => doRewind(sid, idx);
    list.appendChild(b);
  });
}
function closeRewindDlg() { $("rwDlg").hidden = true; $("rwBackdrop").hidden = true; }
/* JAG-536 W5: the MANIFEST checkpoints. `POST /api/checkpoints`,
   `/<id>/rollback`, `DELETE /<id>` and `DELETE ?keep=N` all existed while the UI
   exposed ONLY the msg-index rewind — a different mechanism (turn anchors vs a
   named snapshot of plan + tasks + graph + transcript). Read from the registry. */
let _rwSid = "";
async function loadCheckpoints(sid) {
  _rwSid = sid || _rwSid || sessionId;
  const box = $("cpList");
  if (!box || !_rwSid) return;
  let d = {};
  try { d = await api("GET", "/api/checkpoints?session=" + encodeURIComponent(_rwSid)); } catch (e) {}
  const cps = (d && d.checkpoints) || [];
  box.textContent = "";
  if (!cps.length) {
    const e = document.createElement("div");
    e.className = "remaining"; e.textContent = "no checkpoints for this session yet";
    box.append(e);
    return;
  }
  cps.forEach(c => {
    const row = document.createElement("div");
    row.className = "u-df u-g6 u-aic u-mt6"; row.style.fontSize = "11px";
    const s = document.createElement("span");
    s.style.cssText = "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
    const sz = c.sizes || {};
    s.textContent = (c.label || c.id) + " · " + (c.ts ? new Date(c.ts * 1000).toLocaleString() : "")
      + " · " + (sz.messages != null ? sz.messages + " msgs · " : "")
      + (sz.graph_nodes != null ? sz.graph_nodes + " todo nodes · " : "")
      + (sz.tasks != null ? sz.tasks + " tasks" : "")
      + (c.rolled_back ? " · already rolled back" : "");
    s.title = c.id + " · by " + (c.created_by || "?");
    const rb = document.createElement("button");
    rb.className = "ghost"; rb.textContent = "↺ rollback";
    rb.title = "POST /api/checkpoints/" + c.id + "/rollback";
    rb.onclick = () => cpRollback(c.id);
    const del = document.createElement("button");
    del.className = "ghost"; del.textContent = "✕";
    del.title = "DELETE /api/checkpoints/" + c.id;
    del.onclick = () => cpDelete(c.id);
    row.append(s, rb, del);
    box.append(row);
  });
}
async function cpCreate() {
  const res = $("rwResult"), label = (($("cpLabel") || {}).value || "").trim();
  res.textContent = "creating…";
  let r = {};
  try { r = await api("POST", "/api/checkpoints", { label: label || undefined, session: _rwSid || sessionId, by: "webui" }); }
  catch (e) { r = { error: String(e) }; }
  if (r.error) { res.textContent = "error: " + r.error; return; }
  if ($("cpLabel")) $("cpLabel").value = "";
  res.textContent = "created " + (r.id || "?") + (r.idempotent ? " (already existed)" : "");
  loadCheckpoints();
}
async function cpRollback(cpId) {
  if (!(await confirmDelete("roll back to checkpoint " + cpId + "?\nThe plan, the task list, the todo graph and the transcript are restored to the snapshot."))) return;
  const res = $("rwResult"); res.textContent = "rolling back…";
  let r = {};
  try { r = await api("POST", "/api/checkpoints/" + encodeURIComponent(cpId) + "/rollback", { by: "webui" }); }
  catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { res.textContent = "error: " + (r.error || "rollback failed"); return; }
  res.textContent = "rolled back to " + cpId;
  loadCheckpoints(); loadPlan(); loadCtx();
}
async function cpDelete(cpId) {
  if (!(await confirmDelete("delete checkpoint " + cpId + "? Its snapshot is removed for good."))) return;
  const res = $("rwResult");
  let r = {};
  try { r = await api("DELETE", "/api/checkpoints/" + encodeURIComponent(cpId), {}); }
  catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { res.textContent = "error: " + (r.error || "delete failed"); return; }
  res.textContent = "deleted " + cpId;
  loadCheckpoints();
}
async function cpPrune() {
  if (!(await confirmDelete("drop every checkpoint older than the newest 100?"))) return;
  const res = $("rwResult"); res.textContent = "pruning…";
  let r = {};
  try { r = await api("DELETE", "/api/checkpoints?keep=100", {}); } catch (e) { r = { error: String(e) }; }
  if (r.error) { res.textContent = "error: " + r.error; return; }
  res.textContent = "removed " + (r.removed != null ? r.removed : "?") + " old checkpoint(s)";
  loadCheckpoints();
}
async function doRewind(sid, idx) {
  if (!(await confirmDelete("rewind session to just BEFORE message #" + idx + "?\nplan, todo list, transcript and the harness's file writes after it will be rolled back."))) return;
  const res = $("rwResult"); res.textContent = "rewinding…";
  let r = {};
  try { r = await api("POST", "/api/rewind", { session: sid, msg_index: idx }); } catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { res.textContent = "error: " + (r.error || "rewind failed"); return; }
  const ws = r.workspace || {}, ev = r.events || {};
  const g = r.graph || {};
  const todoTxt = (g.nodes != null) ? ` · todo list → ${g.nodes} node(s)&nbsp;` : "";
  res.textContent = `done — restored to before #${idx} · ${(ws.restored || []).length} file(s) reverted · ${ev.removed || 0} event(s) dropped${todoTxt}`;
  if (sid === sessionId) { $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree(); loadHistory(); loadPlan(); }
  loadSessions();
}
/* JAG-431d: rewind to just BEFORE a specific todo node — undo THAT step and every
   later one (the task graph is pruned at the node, the transcript goes back to the
   nearest turn anchor, and the harness's file writes after it are reverted). The
   per-todo ⏮ buttons (chat tree + Plan panel) call this. */
async function rewindToTodo(nodeId) {
  if (!sessionId || !nodeId) return;
  const go = await confirmDelete("rewind to just BEFORE todo " + nodeId +
    "?\nThat step and everything done after it will be rolled back — todos, transcript, " +
    "and the files the harness wrote.");
  if (!go) return;
  toast("rewinding to before " + nodeId + "…");
  let r = {};
  try { r = await api("POST", "/api/rewind", { session: sessionId, node: nodeId }); }
  catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { toast("rewind failed: " + (r.error || "?")); return; }
  $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
  loadHistory(); loadPlan(); loadSessions();
  const g = r.graph || {};
  toast("rewound to before " + nodeId + " · todo list → " + (g.nodes != null ? g.nodes : "?") + " node(s)");
}
/* ONE session-creation path: the New-session dialog AND `/reset` call it, so a
   reset can never drift from a manual new chat (same workspace default, same
   draft/attachment bookkeeping, same reload set). `title`/`ws` are explicit
   inputs, never read from the dialog here. */
async function createSession(title, ws) {
  const p = new URLSearchParams();
  p.set("title", String(title || "").trim() || ("session " + new Date().toLocaleTimeString()));
  const w = String(ws || "").trim();
  if (w) p.set("workspace", w);
  if (TOKEN) p.set("token", TOKEN);
  const s = await api("GET", "/api/sessions/new?" + p.toString());
  if (!s || s.error || !s.id) return { error: (s && s.error) || "could not create the session" };
  const _prevSid = sessionId;   // 2026-11-10: a new chat starts with an EMPTY box, never the old draft
  setSessionId(s.id); localStorage.setItem("sf_session", sessionId);
  // Reveal the new session's group (No team for a plain session) on the next
  // render — without this it landed collapsed at the bottom of No team and
  // looked lost. _forceExpandActive is the rail's one reveal flag.
  try { if (typeof _setForceExpandActive === "function") _setForceExpandActive(true); } catch (e) {}
  _draftSwap(_prevSid, s.id);
  _syncAttachmentBusyUI();
  _sessModel[s.id] = "";
  $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
  renderQueue();   // JAG-174: the NEW session's queue, never the one we left
  if (window.SparkEditor && SparkEditor.onSessionChange) SparkEditor.onSessionChange();
  loadSessions(); loadHistory(); loadRules(); loadCtx(); loadRole(); loadPlan(); loadCosts(); modelLabel(); closeAside();
  _docBarForget();   // v1051c: a fresh chat has no document, so no bar
  loadDocBar();
  scheduleDiagnosticsRefresh();
  return s;
}
async function createNewSession() {
  const r = await createSession($("nsTitle").value, $("nsWs").value);
  if (r.error) { $("nsResult").textContent = "error: " + r.error; return; }
  closeNewSess();
}
/* `/new`: a fresh chat in the SAME workspace, without the dialog. The old
   session is NOT deleted — it stays in the rail with its transcript. Uses the
   one creation path above; a distinct function would be a second truth. */
async function newChat(sid) {
  const S = _commandTarget(sid, "new");
  if (!S) return;
  let ws = "";
  try { const w = await api("GET", "/api/workspace?session=" + encodeURIComponent(S)); ws = w.workspace || ""; }
  catch (_) {}
  // The workspace read is async: re-check the target before creating anything.
  if (S !== sessionId) { toast("/new cancelled — the active session changed", "warn"); return; }
  const r = await createSession("", ws);
  if (r.error) { toast("new chat: " + r.error, "err"); return; }
  // A fresh chat starts with an empty box: an attachment ingested into the OLD
  // session's knowledge must not ride into the new one.
  _setAttachments([]); _renderAttach(); _renderPendingCtxItems();
  toast("new chat in " + (ws || "the default workspace") + " — " + S + " was not touched", "ok");
}
/* `/reset`: reset the chat it is typed in — the SAME session id, so the command
   can never land on (or create) another session. This is the harness's own
   meaning of "reset a session" (`sessions.reset` → `stores.clear_session`: the
   transcript, tool cards, harness injections, plan and threads are wiped; the
   id, workspace and model stay). The old "start a fresh chat" behaviour is
   `/new` — one verb, one meaning, the defect the operator reported twice. */
/* 2027-01-01 (operator: "Reset, delete thread, graphical, but not your context"):
   HIDE the chat up to now WITHOUT touching the transcript, so the model keeps its
   whole context. The backend owns the cutoff (`POST /api/thread_hide` -> `ui_from`);
   this is only the control: it empties the log and re-reads the window it serves. */
async function hideThread(sid) {
  const S = _commandTarget(sid, "thread") || sessionId;
  if (!S) { toast("no session to hide a thread in", "err"); return; }
  let r = {};
  try { r = await api("POST", "/api/thread_hide", { session: S }); }
  catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { toast("could not hide the thread: " + (r.error || "?"), "err"); return; }
  if (S === sessionId) {
    $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
    loadHistory(); loadThreadTitles();
  }
  loadSessions();
  toast("chat thread hidden from " + r.ui_from + " — the model keeps all "
        + r.messages + " message(s) of context", "ok");
}

async function showThread(sid) {
  const S = _commandTarget(sid, "thread") || sessionId;
  if (!S) { toast("no session to show a thread in", "err"); return; }
  let r = {};
  try { r = await api("POST", "/api/thread_hide", { session: S, undo: true }); }
  catch (e) { r = { error: String(e) }; }
  if (r.error || r.ok === false) { toast("could not show the thread: " + (r.error || "?"), "err"); return; }
  if (S === sessionId) {
    $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
    loadHistory(); loadThreadTitles();
  }
  loadSessions();
  toast("chat thread visible again", "ok");
}

async function resetChat(sid) {
  const S = _commandTarget(sid, "reset");
  if (!S) return;
  const _row = (_sessList || []).find(x => x && x.id === S) || {};
  const _title = _row.title || _sessTitle[S] || S;
  let r = {};
  try { r = await api("POST", "/api/sessions/" + encodeURIComponent(S) + "/clear", {}); }
  catch (e) { toast("reset failed: " + e, "err"); return; }
  if (r && (r.error || r.ok === false)) {
    toast("reset: " + ((r && r.error) || "refused"), "err"); return;
  }
  // The wipe is async: a switch during it owns a DIFFERENT transcript.
  if (S !== sessionId) {
    toast("/reset cleared " + _title + " (" + S + ") — the chat you left", "ok"); return;
  }
  _setAttachments([]); _renderAttach(); _renderPendingCtxItems();
  // 2026-12-19 (operator: *"the reset ... shall not delete the currently message boxes
  // that is being typed by the user ... while I'm writing a message to you"*): a reset
  // wipes the TRANSCRIPT and nothing else. The draft is NOT cleared: the text sits in
  // the box AND its saved copy stays, so a later switch/reload or a same-session
  // re-select (`_draftSwap` empties the box and restores from this map) cannot drop
  // what the operator was typing.
  // The box belongs to the ACTIVE session (the guards above already proved S ===
  // sessionId), so the capture names that id explicitly.
  _draftSaveSoon(sessionId); _draftFlush();
  $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
  renderQueue();
  loadHistory(); loadPlan(); loadGraph(); loadCtx(); loadDocBar(); cbStatus();
  toast("reset " + _title + " (" + S + ") — same chat, transcript and plan cleared", "ok");
}
/* JAG-121: folder picker (file-browser) for the session workspace.
   JAG-496: the picker serves whoever opened it. `_dirTarget` is the input id it
   starts from AND writes back to (New-session dialog → `nsWs`, Workspace card →
   `wsPath`). The folder list comes from the SERVER (`GET /api/fs/dirs`), so
   browsing works identically whatever the host is (Windows, Linux, ARM64), and
   the pick is committed straight away when the target is the Workspace card:
   choosing a folder there IS the save, no second click. */
let _dirState = { path: "", parent: null, roots: [] };
let _dirTarget = "nsWs";
/* JAG-501: the folder browser is keyboard-first — type a fragment anywhere under
   the browse root, ↑/↓ to move, Enter to jump. One shared controller (fsfind.js)
   with the file picker and the editor tree: no second implementation. */
let _dirOpts = { kind: "dir", empty: "no folder matches" };
let _dirCtl = null;
function _bindDirSearch() {
  if (_dirCtl || !$("dirSearch")) return;
  const F = window.FsFind;
  if (!F || !F.bindSearch) return;
  _dirOpts.onPick = (hit) => loadDirs(hit.path);
  _dirOpts.onEmpty = () => loadDirs(_dirState.path || "");
  // 2decf525fbe8: a search hit is the SAME row anatomy as the listing below.
  _dirOpts.render = (hit, i, active) =>
    _browserRow("folder", hit.rel || hit.name, "", hit.path, active);
  _dirCtl = F.bindSearch($("dirSearch"), $("dirList"), _dirOpts);
}
/* 2decf525fbe8: the ONE browser row (folder picker, file picker, their search hits):
   drawn icon + one-line name + optional right-hand note. */
function _browserRow(icon, label, sub, title, active) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "pick-row" + (active ? " hl" : "");
  b.setAttribute("role", "option");
  const ic = document.createElement("span"); ic.className = "ic"; ic.innerHTML = uiIcon(icon);
  const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = label;
  b.appendChild(ic); b.appendChild(nm);
  if (sub) {
    const s = document.createElement("span"); s.className = "sub"; s.textContent = sub;
    b.appendChild(s);
  }
  if (title) b.title = title;
  return b;
}
async function openDirPicker(target) {
  _dirTarget = target || "nsWs";
  $("dirPicker").hidden = false; $("dirBackdrop").hidden = false; $("dirResult").textContent = "";
  _bindDirSearch();
  const src = $(_dirTarget);
  await loadDirs((src && src.value.trim()) || "");
}
function closeDirPicker() { $("dirPicker").hidden = true; $("dirBackdrop").hidden = true; $("dirResult").textContent = ""; $("dirNewForm").hidden = true; $("dirNewName").value = ""; if (_dirCtl) _dirCtl.clear(); }
async function loadDirs(path) {
  const qs = path ? ("?path=" + encodeURIComponent(path)) : "";
  // JAG-2.8: name the SESSION so the server also allows that session's own workspace
  // as a root — the same rule the file tree uses. Without it, opening the picker from
  // a session whose folder lies outside the browse roots returned "path outside browse
  // roots" with an EMPTY list: browsing was impossible, with no way forward.
  const sid = (typeof sessionId !== "undefined" && sessionId) ? sessionId : "";
  const d = await api("GET", "/api/fs/dirs" + qs + (qs ? "&" : "?") + "session=" + encodeURIComponent(sid));
  if (d.error) {
    const roots = d.roots || [];
    // Never dead-end: fall back to the first allowed root and SAY why.
    if (roots.length && _dirState.path !== roots[0]) {
      await loadDirs(roots[0]);
      $("dirResult").textContent = "“" + path + "” is outside the browsable roots — showing " +
        roots[0] + " (roots: " + roots.join(" : ") + ")";
      return;
    }
    $("dirResult").textContent = "error: " + d.error + (roots.length ? (" (roots: " + roots.join(" : ") + ")") : "");
    return;
  }
  _dirState = d; $("dirPath").textContent = d.path; $("dirPath").title = d.path;
  $("dirUp").disabled = !d.parent;
  _dirOpts.root = (d.roots || [])[0] || "";
  if (_dirCtl) _dirCtl.clear();
  const box = $("dirList"); box.innerHTML = "";
  if (!(d.dirs || []).length) box.innerHTML = '<div class="pick-empty">no subfolders — ＋ creates one here</div>';
  (d.dirs || []).forEach(x => {
    const b = _browserRow("folder", x.name, "", x.path, false);
    b.onclick = () => loadDirs(x.path); box.appendChild(b);
  });
}
function dirUp() { if (_dirState.parent) loadDirs(_dirState.parent); }
/* 2decf525fbe8: create a folder from the browser. ＋ reveals the ONE naming field;
   Enter creates, Esc (or ＋ again) cancels — there is no second "create" button.
   A successful create OPENS the new folder, so the path line shows it and the
   existing `save` picks it: create and select are one flow for every target. */
function dirNewToggle() {
  const form = $("dirNewForm"), inp = $("dirNewName");
  if (form.hidden) { form.hidden = false; inp.value = ""; inp.focus(); }
  else { form.hidden = true; inp.value = ""; }
}
async function createDir() {
  const inp = $("dirNewName"), name = (inp.value || "").trim();
  if (!name) { $("dirResult").textContent = "type a folder name"; inp.focus(); return; }
  const sid = (typeof sessionId !== "undefined" && sessionId) ? sessionId : "";
  const d = await api("POST", "/api/fs/mkdir", { path: _dirState.path || "", name: name, session: sid });
  if (!d || d.error) { $("dirResult").textContent = "error: " + ((d && d.error) || "create failed"); return; }
  $("dirNewForm").hidden = true; inp.value = "";
  await loadDirs(d.path);
  $("dirResult").textContent = "created " + d.path;
}
$("dirNewName").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.stopPropagation(); dirNewToggle(); }
});
function pickCurrentDir() {
  const target = _dirTarget, path = _dirState.path || "";
  const el = $(target);
  if (el) el.value = path;
  closeDirPicker();
  if (target === "wsPath") setWorkspace();   // JAG-496: browse → save, automatically
}
/* JAG-516: one-click "re-read this chat" (the ↻ button in the vertical chat tools bar).
   It takes the SAME path a page reload takes: loadHistory() blanks #log and
   rebuilds the transcript in chronological order, nesting every card inside the
   todo node it belongs to, then reopens the sections that already hold content.
   loadPlan()/loadCtx() refresh the todo list and the context strip. So a chat
   whose live feed dropped or reordered an event comes back consistent. */
/* 2026-12-28 (operator: chat window). The transcript load fetched the WHOLE
   session doc and replayed all of it — measured on the longest local session that
   was 561 KB, of which 158 KB (28%) were `internal` mid-turn flushes the renderer
   skips outright and the cards/injects of turns already scrolled away, none of it
   needed for the first paint. `loadHistory` now asks the server for a bounded
   WINDOW of the renderable tail (`?limit=`, snapped to a turn boundary) and
   `_turnNBase` keeps the Turn.N labels and rewind absolute. 300 leaves every
   session we have today untouched (the longest renders 26 messages) yet still
   drops the `internal` rows, so the saving is real on day one and the window only
   ever trims a session that has genuinely outgrown the screen. It is MONOTONIC for
   the tab: once the reader has asked for older turns the transcript never shrinks
   back under them. */
let _historyLimit = 300;
function loadOlderHistory() { _historyLimit += 300; loadHistory(); }
function reloadChat() {
  if (!sessionId) return;
  loadHistory(); loadPlan(); loadCtx();
}
/* 2026-11-01: the ONE place a transcript rebuild empties the log. It runs as late
   as possible — every payload in hand, the very first node about to be created —
   so the previous transcript stays readable while the new one is fetched and
   ordered, instead of leaving an empty chat for the whole round-trip. */
function _paintHistoryStart() {
  $("log").innerHTML = ""; setCurThink(setCurAns(null)); _resetChatTree();
}
async function loadHistory() {
  if (!sessionId) return;
  const _historySid = sessionId;
  // JAG-485: ONE load owns the log. Two loads ran CONCURRENTLY on a normal boot
  // (the init one here plus the `chat.done` feed-backlog replay in _feedReplay):
  // each replayed the WHOLE transcript into the same #log, so every todo section
  // and every card was painted twice — four times when a compaction reload raced
  // them too ("why this todos replication"). The newest call bumps the generation;
  // every older in-flight call bails at its next await and the winner starts from
  // an EMPTY log, so exactly one transcript is on screen.
  const _gen = _bumpHistorySeq();
  const _stale = () => _gen !== _historySeq || sessionId !== _historySid;
  _historyGraphPending.clear();
  // 2026-11-01: the clear used to happen HERE — before the history + graph +
  // thread-title round-trips — so the operator stared at an EMPTY chat for the
  // whole rebuild of a 700 KB log ("per qualche secondo non si vede la chat").
  // The queue flag must still be set first (live node events are queued from this
  // instant), but the old transcript stays readable until the new one is built:
  // the clear now runs in `_paintHistoryStart()` right before the first paint.
  _setHistoryReplaySession(_historySid);
  _setStick(false);  // replay silently; jump once after rebuilding instead of scrolling per item
  // 2026-12-08: the switch's three fetches are INDEPENDENT (history, graph, turn-group
  // titles) and used to run one after another (~40 + 43 + threads ms). Start them
  // together and await in the order the code consumes them — the side-effect order below
  // is unchanged, and every one is generation-guarded by _stale() as before.
  const _pHist = api("GET", "/api/history?session=" + encodeURIComponent(_historySid) + "&limit=" + _historyLimit);
  const _pGraph = api("GET", "/api/sessions/" + encodeURIComponent(_historySid) + "/graph").catch(() => null);
  const _pTitles = loadThreadTitles(_historySid);
  // 2026-12-26 (operator: "the turn time … resets at restart … shall be continuous"):
  // a reload after a restart gets NO fresh `chat.run` (the turn started before it), so
  // the running turn's ORIGIN must be read here — once, in parallel — and adopted
  // BEFORE the replay opens the header, or the clock restarts at 0s and never corrects.
  const _pLive = api("GET", "/api/chat/live").catch(() => null);
  const s = await _pHist;
  if (_stale()) return;
  if (s && s.error) {
    // JAG-189: the active session no longer exists (deleted elsewhere): drop it
    // instead of re-polling a dead id every cycle (spurious 404s in the console).
    setSessionId(null); localStorage.removeItem("sf_session");
    $("log").innerHTML = ""; _resetChatTree(); setGraph(null);
    _historyGraphPending.clear();
    if (_historyReplaySession === _historySid) _setHistoryReplaySession(null);
    _setStick(true);
    return;
  }
  setCurJob(_agentNum(s) || null);   // JAG-290: the todo prefix uses the agent id
  // JAG-170: rebuild the transcript in CHRONOLOGICAL order. Todo nodes are NOT
  // dumped up front: each is created the FIRST time something references it and
  // the item is nested inside it, so a reload looks like the live turn and
  // nothing written in chat can ever be lost.
  let g = null;
  try { g = await _pGraph; } catch (e) { g = null; }
  if (_stale()) return;
  const nodes = (g && g.nodes) || [];
  if (nodes.length) setGraph(g);
  // JAG-431j: load the turn-group titles BEFORE the rebuild so each Turn.N group is
  // labelled correctly as it is created.
  await _pTitles;
  if (_stale()) return;
  // Adopt the running turn's ORIGIN (from /api/chat/live) BEFORE the replay opens any
  // header, so a restart-resumed turn's "Worked for" carries the whole-turn total.
  try {
    const _lv = await _pLive;
    const _lt = ((_lv && _lv.turns) || {})[_historySid] || {};
    if (_lt.started_ts) _setTurnOrigin(_historySid, _lt.started_ts);
  } catch (e) { /* no live turn → the clock opens at the wall-clock origin */ }
  // JAG-194: include every plan's nodes in byId so the transcript still resolves
  // cards that referenced an older plan's ids; the ACTIVE node is current-plan only.
  const _pnodes = planNodes(g);
  const byId = {}; nodes.forEach(n => { byId[n.id] = n; });
  const _nid = (nid) => (nid && byId[nid]) ? nid : null;
  // JAG-274: build ONE chronological stream — the rendered messages + the persisted
  // cards/injects — and order it by TIMESTAMP. The stored `after` is unreliable after
  // a compaction (the message count resets, so two turns' items interleave); ts does
  // not lie. Items without a ts fall back to the ts of the message at their `after`.
  // 2026-12-28 (operator: chat window): the payload is now a WINDOW of the
  // transcript (`?limit=`), so a message's POSITION in `s.messages` is no longer
  // its ABSOLUTE index. `_history_window` stamps every returned row with its
  // absolute `index` and keeps `tool_cards[].after` / `injects[].after` absolute —
  // so the stream must key on the ABSOLUTE index, or a windowed load would order
  // a card/inject against the wrong message (`_tsAt` scans `_mts`, indexed here by
  // absolute index; `nMsgs` is the session TOTAL, what `after == null` means).
  const _msgs = s.messages || [];
  const _abs = (m, i) => (typeof m.index === "number" ? m.index : i);
  const nMsgs = (typeof s.total === "number" ? s.total : _msgs.length);
  const _mts = [];
  _msgs.forEach((m, i) => { _mts[_abs(m, i)] = (typeof m.ts === "number" ? m.ts : null); });
  const _tsAt = (a) => {
    for (let k = Math.max(0, a | 0); k < _mts.length; k++) if (_mts[k] != null) return _mts[k];
    for (let k = Math.min(a | 0, _mts.length - 1); k >= 0; k--) if (_mts[k] != null) return _mts[k];
    return null;
  };
  const evs = [];
  // JAG-461: a `compact` inject carries the same text as the LLM-facing head marker,
  // so collect them to avoid rendering the SAME compaction twice.
  const _compactTexts = new Set(((s.injects || []).filter(r => (r.kind || "") === "compact"))
    .map(r => String(r.text || "")));
  _msgs.forEach((m, i) => {
    if (m.internal) return;
    const _i = _abs(m, i);
    if (m.role === "system") {
      // A harness/summary system message is a CONTROL artifact, never an AI answer.
      // It is replayed ONCE as a labelled, collapsed card (not a chat bubble), and
      // sorted to the TOP (it represents the oldest retained turns). It used to be
      // rendered as a normal assistant reply at the tail — the junk the operator saw.
      const txt = String(m.content || "");
      if (txt && !_compactTexts.has(txt)) {
        evs.push({ key: (typeof m.ts === "number" ? m.ts : -1), i: _i, t: "s", v: m });
      }
      return;
    }
    evs.push({ key: _mts[_i], i: _i, t: "m", v: m });
  });
  (s.tool_cards || []).forEach(c => evs.push({
    key: (typeof c.ts === "number" ? c.ts : _tsAt(c.after == null ? nMsgs : c.after)),
    i: (c.after == null ? nMsgs : c.after), t: "c", v: c }));
  (s.injects || []).forEach(r => evs.push({
    key: (typeof r.ts === "number" ? r.ts : _tsAt(r.after == null ? nMsgs : r.after)),
    i: (r.after == null ? nMsgs : r.after), t: "i", v: r }));
  // 2026-12-28 (operator: thread out of order after reset_all + reload): a null
  // key used to sort as Infinity, so a ts-less mid-thread turn sank to the END
  // of the thread. Inherit the nearest known ts by ABSOLUTE index (previous,
  // else next) instead, keeping the index as the stable key.
  {
    const _byIdx = evs.slice().sort((x, y) => x.i - y.i);
    let _prev = null;
    for (const e of _byIdx) { if (e.key != null) _prev = e.key; else if (_prev != null) e.key = _prev; }
    let _next = null;
    for (let k = _byIdx.length - 1; k >= 0; k--) { const e = _byIdx[k]; if (e.key != null) _next = e.key; else if (_next != null) e.key = _next; }
  }
  const _kindRank = {m: 0, c: 1, i: 2, s: 3};
  evs.sort((A, B) => {
    const ak = (A.key == null ? Infinity : A.key), bk = (B.key == null ? Infinity : B.key);
    if (ak !== bk) return ak - bk;
    if (A.i !== B.i) return A.i - B.i;
    // Equal (key, index): deterministic kind rank, never insertion order.
    return ((_kindRank[A.t] != null ? _kindRank[A.t] : 4) - (_kindRank[B.t] != null ? _kindRank[B.t] : 4));
  });
  // Setting `_activeNodeId` and letting `_logAppend` -> `_openSection` place each item
  // means a step's work is reopened at the BOTTOM whenever its last section is no
  // longer the last element — so the newest work is never buried "up" in an old card.
  _paintHistoryStart();   // 2026-11-01: empty the log only NOW (see its docstring)
  // 2026-12-28 (operator: chat window): a windowed payload starts at the turn
  // `s.turn_base` groups into the session, so seed the label counter AND the base
  // `applyThreadTitles` / `rewindTurnGroup` offset by — the first group painted
  // here is then labelled and rewound as its ABSOLUTE turn, not as Turn.1.
  _setTurnN(s.turn_base || 0);
  _setTurnNBase(s.turn_base || 0);
  evs.forEach(e => {
    if (e.t === "m") {
      const m = e.v;
      if (m.role === "user") {
        // JAG-431r4b/431r11: the stored content carries the model-facing attachment
        // block ("The user attached the following — …"). A reload must show the CLEAN
        // text the live send rendered AND rebuild the CLICKABLE attachment chips, so an
        // old attachment can still be opened (image in the viewer, other files in the
        // editor). It used to just strip the preamble, leaving the attachment dead.
        const _sp = _splitAttBlock(m.content);
        // JAG-796: a mid-run steer is a REAL message the operator typed. It used
        // to be stored `internal` — which this renderer SKIPS — so the operator's
        // own words vanished from the chat. It is now a normal user message and
        // is labelled so it is clear it was delivered INTO the running turn.
        const _txt = m.steer ? "🎯 steer: " + _sp.rest : _sp.rest;
        const _un = who("user", _txt, m.ts, m.sender, m.subjob, m.chapter, m.sender_session, m.content);
        if (_sp.atts.length) {
          const _ub = _un && _un.querySelector(".bubble");
          if (_ub) { _ub.insertAdjacentHTML("beforeend", _attachmentChips(_sp.atts)); _bindAttachmentChips(_ub); }
        }
        return;
      }
      if (m.role === "user") { who("user", m.content, m.ts, m.sender, m.subjob, m.chapter, m.sender_session, m.content); return; }
      // v1.6.3 (JAG-55): some models inline their chain-of-thought in `content` as a
      // trailing "think: …" tail. The reply must stay the primary text.
      _setActiveNodeId(_nid(m.node)); _setActiveScope(null);
      const [reply, tail] = splitThinkTail(m.content);
      // JAG-295 + 2026-11-11: a HITL stop is a FORM, not prose. The card carries the
      // question, the proposed options and the open steps; the canned "⏸ Your decision
      // is needed: …" text is the SAME decision in prose, so drawing both would say it
      // twice (and it used to be the only copy the operator could read in the live chat).
      let d = null;
      if (m.hitl) {
        hitlCard({reason: m.reason, open: m.hitl_open || [],
                  question: m.question || "", options: m.options || []});
      } else {
        d = who("ai", reply, m.ts, null, null, m.chapter);
        // 2026-11-16: the Sources block sits between the answer and the turn
        // summary, and the header freezes on the PERSISTED duration so a reload
        // shows the same number the live turn showed.
        _attachSources(d, m.content);
        // 2026-11-15: the persisted turn summary (same shape chat.final paints live)
        _turnFoot(d, m);
        // 2026-12-13 (operator: the goal verdict belongs in the chat thread too): the
        // expandable `harness Verifier` row after the answer, rebuilt from the
        // PERSISTED verdict on the message meta (the same source `_turnFoot` reads).
        // The live event carried the detail (objective, missing); the reload keeps the
        // boolean and paints the one-liner row — same row, same place.
        const _gv = m.goal_verdict || (m.meta && m.meta.goal_verdict);
        const _gvDetail = (m.meta && m.meta.goal_verdict_detail) || null;
        if (_gv) _goalVerdictRow(d, _gv === "verified", _gvDetail);
      }
      const cot = m.reasoning || tail;
      if (cot) {
        // JAG-240: the CoT belongs ABOVE its answer, exactly like the live stream.
        // 2026-12-13 (operator: one thread style): `renderThink` returns the row,
        // so the reload places the SAME `_proseFold` row above the answer.
        const t = renderThink(cot);
        // 2026-12-14 (operator: a finished turn showed its Thought AFTER the answer,
        // below the "turn took …" footer — nonsense chronology): the reload uses the
        // SAME placement owner as the live `ensureThink` — the CoT folds with the
        // turn's work ABOVE the reply, or is anchored immediately before the answer.
        // Before, the open-fold branch appended to the fold's own `.tg-kids` — the SAME
        // container `_logAppend` puts the answer in — so the Thought landed BELOW it.
        // Read the fold BEFORE `_turnEnd` below closes it.
        if (t && !_placeWork(t, d)) _logAppend(t);
      }
      // 2026-12-13: freeze the header AFTER the CoT above landed in the fold.
      if (d) _turnEnd(m.duration_s, false);
      _setActiveNodeId(null); _setActiveScope(null);
      return;
    }
    if (e.t === "s") {
      // JAG-461: a control/system message renders as the SAME collapsed harness card
      // as a persisted inject, so a compaction summary is visible (once) without ever
      // masquerading as an assistant answer.
      // JAG-485: this one is the SUMMARY of the compacted-away turns — the head of the
      // retained window, not a live injection. Label it as such and show NO timestamp:
      // a missing ts used to fall back to "now", so an October summary was stamped with
      // the page-load time and read like a brand-new harness event.
      // JAG-486: it also OPENS the "compacted history" group, so the summary, the
      // retained answer and the `compact` marker that follow it are all INSIDE a group
      // instead of floating above Turn.1.
      _setActiveNodeId(null); _setActiveScope(null);
      if (!_turnGroupKids()) { _setTurnGroup(null); _headGroup(_cmpStr(s.compaction)); }
      harnessInject({ inject_kind: "compacted history", text: e.v.content,
                      ts: (typeof e.v.ts === "number" ? e.v.ts : null) });
      return;
    }
    const v = e.v;
    _setActiveNodeId(_nid(v.node)); _setActiveScope(null);
    if (e.t === "c") {
      if (v.think) renderThink(v.think);   // JAG-170: the CoT that led here
      // 2026-12-13: the model's NARRATION before this call — the interleaved prose the
      // live frame painted via `tool.call.say`. Same assistant row, before the card.
      // 2026-12-13: marked as WORK, exactly like the live frame, so a reload folds it
      // into the turn header WITH the card and the thoughts (not below the fold).
      if (v.say) { _markSayWork(); who("ai", v.say, null); }
      toolCard(v.tool, undefined);
      updateToolCard({ tool: v.tool, ok: v.ok, exit_code: v.exit_code,
                       backend: v.backend, result: v.result, error: v.error,
                       args: v.args, data: v.data, summary: v.error ? "error" : "" });
    } else {
      harnessInject({ inject_kind: v.kind || "inject", text: v.text, ts: v.ts });
      // 2026-12-31 (operator): the `compact` marker is the LAST row of the
      // compacted-history head (summary + retained answer + marker, JAG-486).
      // Close the head here so every post-compaction row lands at the root /
      // in its own Turn.N — folding the head can then never hide them.
      if ((v.kind || "") === "compact") _headGroupClose();
    }
    _setActiveNodeId(null); _setActiveScope(null);
  });
  // JAG-176: the chat shows what HAPPENED. Only the nodes the transcript already
  // referenced (drawn by _openSection above) plus the currently ACTIVE step are
  // kept; dumping every unreferenced node turned the chat into a wall of empty bars.
  const _src = _pnodes.length ? _pnodes : nodes;
  const _activeNode = _src.find(n => n.status === "doing" || n.status === "blocked");
  if (_activeNode && !_chatNodes[_activeNode.id]) chatNodeAdd(_activeNode);
  // JAG-190: a refresh must never HIDE the turn inside a collapsed step. A node can
  // be created by a REPLAYED feed event carrying a stale 'todo' status and then never
  // re-opened, so loadHistory reopens every section that already holds content, plus
  // the active ('doing'/'blocked') one. Nothing written to the chat may disappear.
  Object.values(_chatSections).forEach(secs => secs.forEach(det => {
    const kids = det.querySelector(".tc-kids");
    if (kids && kids.children.length) det.open = true;
  }));
  _restoreTodoOpenState(_historySid);
  _restoreGroupCycle(_historySid);
  const _doing = _src.find(n => n.status === "doing");
  if (_doing && _chatNodes[_doing.id]) {
    // 2026-12-14: no chat wrapper — track the id for the now-bar only.
    _setActiveNodeId(_doing.id);
    _setActiveScope(null);
  } else { _setActiveNodeId(null); _setActiveScope(null); }
  _updateNowBar();
  _repaintChatNodes();   // JAG-465: fill labels/status of every row from the graph
  linkifyAll();
  buildDotRail();   // JAG-267: rebuild the user-message dot rail for this session
  // 2026-12-28 (operator: chat window): when the server trimmed the tail, offer the
  // way BACK to the hidden turns — a window must never hide history with no path to
  // it. Root-level, above the first group, so it reads as "older content above".
  if (s.has_more) {
    const _more = document.createElement("button");
    _more.className = "tgroup-more";
    _more.type = "button";
    _more.textContent = "\u2B06 load older messages";
    _more.onclick = loadOlderHistory;
    $("log").prepend(_more);
  }
  // JAG-296: a deep-link from Orbit (`?node=<nid>`) jumps to that exact task section
  // once the transcript is replayed. Applied ONCE, then cleared.
  // JAG-431r10: it also opens the RH Plan panel and reveals/flashes that task row
  // (expanding an "older plan" group when the node lives in one).
  if (window._deepNode) {
    const _dn = window._deepNode; window._deepNode = null;
    setTimeout(() => { try { _focusPlanNode(_dn); } catch (e) {} }, 60);
  }
  // JAG-127: baseline the edit journal so the next turn reports only its own diff.
  try { _setEditsBase(await api("GET", "/api/edits?session=" + encodeURIComponent(_historySid))); } catch (e) { _setEditsBase(null); }
  // 2026-11-03: the same answer feeds the rail chip — the baseline fetch is the ONE
  // moment the session's change count is already in hand, so the chip cannot say
  // "nothing changed" on a session that has pending files.
  _setRailBadge("editsBtn", ((_editsBase && _editsBase.files) || []).length);
  if (_stale()) return;
  // JAG-431p: apply the ledger titles to any rendered group whose start message carries
  // no chapter (mixed/old data). Guarded internally: skipped when the rendered and
  // ledger turn-group counts differ (a compaction), so it can never mislabel.
  applyThreadTitles();
  // 2026-11-11: the snapshot just painted may predate a message this tab sent (the
  // server appends it inside the turn's own worker). Put those back, so the operator
  // never reads an answer to words the chat does not show.
  if (sessionId === _historySid) _reconcilePendingUser(_historySid);
  if (_historyReplaySession === _historySid) _setHistoryReplaySession(null);
  // 2026-12-17: a rebuild that ran while a turn was STILL WORKING handed its clock to
  // `_turnClockHold` before the tree went; give it back to the header just rebuilt, so
  // the running turn keeps the total it had instead of restarting at 0s.
  if (sessionId === _historySid) _turnClockRelease(_historySid);
  else _turnClockDrop();   // this rebuild moved to another session: the hold is stale
  if (_historyReplaySession !== _historySid && sessionId === _historySid)
    _flushHistoryGraphEvents(_historySid);
  else if (sessionId !== _historySid) _historyGraphPending.clear();
  if (sessionId === _historySid) {
    // 2026-12-08: the jump now SETTLES the height (content-visibility makes off-screen
    // groups an estimate) and reports when it is really at the bottom; only then is
    // `_nearBottom()` meaningful, otherwise the short first write switched stick OFF.
    // JAG-667: the RESTORE verdict moved INTO _restoreChatScrollState's settle loop:
    // judging stick synchronously here read the half-laid (content-visibility)
    // geometry and said "at the bottom" while the reader was mid-transcript, so the
    // next appended item pinned the chat away from the restored position. The
    // restore now reports the verdict when the height is real; nothing is decided
    // here (a false restore still settles through _jumpLogToBottom).
    // 2026-12-17: the settle chain yields to a reader who scrolls away (03-pwa.js
    // `_mine`), and it reports that as done(false) — arming stick again there would
    // pin them to the bottom on the next appended item, the yank this fixes.
    if (!_restoreChatScrollState(_historySid)) {
      _jumpLogToBottom((ok) => { if (ok !== false) _setStick(true); });
    }
    if (!$("chatSearchBar").hidden) _chatSearchApply(true);
  }
}

// M3: module exports
export { newSession, newSessionIn, closeNewSess, openRewindDlg, closeRewindDlg, _rwSid, loadCheckpoints, cpCreate, cpRollback, cpDelete, cpPrune, doRewind, rewindToTodo, createSession, createNewSession, newChat, hideThread, showThread, resetChat, _dirState, _dirTarget, _dirOpts, _dirCtl, _bindDirSearch, _browserRow, openDirPicker, closeDirPicker, loadDirs, dirUp, dirNewToggle, createDir, pickCurrentDir, reloadChat, _paintHistoryStart, loadHistory };

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { closeDirPicker, closeNewSess, closeRewindDlg, cpCreate, cpPrune, createDir, createNewSession, dirNewToggle, dirUp, hideThread, showThread, newSession, newSessionIn, openDirPicker, pickCurrentDir, resetChat });
