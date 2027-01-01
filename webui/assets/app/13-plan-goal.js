/* JAG-91: the plan is the PERSISTENT per-session task graph (the same list the
 * model owns and re-receives every turn), not the orphaned global plan.json. */

// M3: cross-module imports
import { $, _fullJ, _nodeJob, _todoid, _wireJobChips, curJob, sessionId, uiIcon, R, setCurJob} from './01-core.js';
import { _activeNodeId, _activeScope, _chatNodes, _chatData, _logAppend, _nodeById, _queueHistoryGraphEvent, _scrollToNode, _updateNowBar, _setActiveNodeId, _setActiveScope} from './02-chat-todos.js';
import { OPERATOR_SRC, scroll, who } from './03-pwa.js';
import { _historyReplaySession } from './04-toolcards.js';
import { _repaintChatNodes, _resetChatTree, chatNodeAdd, chatNodeUpdate } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api, send } from './08-slash-send.js';
import { _agents, selectSession } from './09-sessions.js';
import { loadHistory, rewindToTodo } from './10-session-actions.js';
import { _isum } from './11-context-costs.js';
import { _sessList, _sessTitle, loadApprovals, taskTree } from './14-models-approvals.js';
import { openTab, runningSessions, turnSSE } from './15-feed.js';
import { confirmDelete, uiAsk, uiConfirm } from './16-tools-panels.js';
import { _csIsOpen, _csLabel, _csOpen, _csPaint, _csReturn, focusInsp } from './18-inspector.js';
import { _openCtx, _placeMenu, _pvCopy, _uiZoom, esc } from './19-knowledge-docs.js';
import { _attr, _sessOfAgentLabel } from './20-git.js';
import { openInEditor } from './21-diff-markdown.js';
import { _ensureDeckPanel, _dpPostReady, _growGoalEdit, _growPlan, _renderCmdChips } from './23-layout-boot.js';

async function loadPlan() {
  // JAG-167: the todo list is PER SESSION. Always REPLACE the graph with this
  // session's graph — even when empty — otherwise switching sessions kept the
  // previous session's todos on screen ("una sola lista per tutto").
  if (!sessionId) { graph = null; renderGraph(); return; }
  let g = null;
  try { g = await api("GET", "/api/sessions/" + encodeURIComponent(sessionId) + "/graph"); } catch (e) { g = null; }
  graph = (g && g.nodes && g.nodes.length) ? g : null;
  setCurJob((_agents[sessionId] && (_agents[sessionId].n ||
    String(_agents[sessionId].id || "").replace(/\D+/g, ""))) || curJob);  // EV-30
  renderGraph();
  _repaintChatNodes();   // JAG-465: labels/status of already-drawn chat rows
}
/* v0.8: dedupe identical plan steps (the "say hello" x9 bug) */
function dedupePlan(steps) {
  const seen = new Set();
  return (steps || []).filter(s => {
    const k = String(s.title || s.text || "").trim().toLowerCase();
    if (!k || seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}
/* JAG-127: the panel's goal button uses the SAME path as typing /goal in chat
   (autonomous plan + run). No second agent loop, no manual "plan only". */
function planGoal() {
  const goal = $("planInp").value.trim(); if (!goal) return;
  $("planInp").value = ""; _growPlan();
  send("/goal " + goal);
}
/* ---- G-1: the Active-goal bar (durable `/goal`) ---- */
// The bar is a READ-OUT of the backend goal object (`GET /api/goal`): pause,
// resume, edit and delete are POSTs, and the step counter comes from the plan.
// Nothing here is stored client-side, so a reload or another tab shows the same
// goal — and a paused goal still refuses a `/goal` turn server-side.
let goalRec = null;
// 46f8c2b9c0e8: forget the goal synchronously on a session switch, so the bar
// and the footer label can never answer for the PREVIOUS session while the
// async loadGoal() for the new one is still in flight.
function goalForget() { goalRec = null; renderGoal(); }
// JAG-2 (space): the verdict DETAIL is collapsed by default and opens on demand.
let _goalVerdictOpen = false;

function goalVisible() {
  if (!(sessionId && goalRec && goalRec.goal)) return false;
  const status = String(goalRec.effective_status || goalRec.goal.status || "");
  // 2026-12-13 (operator: "goal vanished but 'not verified' still appears"): a
  // goal's bar hid on EVERY `completed`, so a non-verified completion looked
  // "annulled" while its footer still said unverified. The server's own verdict
  // (`plan/goal.py:is_visible`) decides: only a VERIFIED completion hides; an
  // unverified completion keeps its row so "no bar" can never read as "done".
  if (status !== "completed") return true;
  if (typeof goalRec.visible === "boolean") return goalRec.visible;
  const v = goalRec.verification || ((goalRec.goal || {}).verification) || {};
  return !v.verified;
}

/* 2026-12-12 (operator): the turn footer and the goal badge contradicted each other
   ("✓ goal reached" over "✕ not verified"). The footer asks THIS, so the two surfaces
   read the same stored verdict. */
function goalVerdictOk() {
  const r = goalRec || {};
  const v = r.verification || ((r.goal || {}).verification) || {};
  return !!v.verified;
}

function renderGoal() {
  const bar = $("goalBar");
  if (!bar) return;
  const g = goalVisible() ? goalRec.goal : null;
  if (!g) {
    bar.hidden = true;
    if (_csIsOpen("goal")) _csReturn();
    if ($("goalVerdict")) $("goalVerdict").hidden = true;
    if ($("goalVerdictBadge")) $("goalVerdictBadge").hidden = true;
    goalMenuClose();
    goalEditCancel();   // a session without a goal must never keep the editor open
    _csPaint();         // ROUND 180: the goal icon follows goalVisible()
    return;
  }
  const p = goalRec.progress || {};
  // JAG-1: the EFFECTIVE status is the truth — a goal stored `completed` whose
  // plan reopened reports `reopened`, so the bar never says "done" over open steps.
  const st = String(goalRec.effective_status || g.status || "");
  const paused = st === "paused";
  const done = st === "completed";
  bar.hidden = !_csIsOpen("goal");   // ROUND 180: the row lives in the strip's panel only
  bar.classList.toggle("paused", paused);
  bar.classList.toggle("done", done);
  bar.classList.toggle("reopened", st === "reopened");
  const t = $("goalText");
  const full = String(g.objective || "(no objective)");
  t.textContent = full;
  t.title = full + (g.note ? "\n" + String(g.note) : "");
  // JAG-2 (space): the row stays ONE line — status, the ACTIONABLE step count and
  // (only when it matters) the open/struck counts. `steps` excludes cancelled and
  // superseded steps server-side, so `13/13` means "13 of 13 to do", not "13 of 19".
  const bits = [st];
  if (p.steps) bits.push((p.done || 0) + "/" + p.steps);
  if (p.open) bits.push(p.open + " open");
  if (p.struck) bits.push(p.struck + " dropped");
  $("goalMeta").textContent = bits.join(" · ");
  const tg = $("goalToggle");
  tg.textContent = paused ? "▶ resume" : "⏸ pause";
  tg.title = paused ? "resume this goal" : "pause this goal";
  // JAG-1: a REOPENED goal is resumable (it is not really done), so the toggle is
  // never disabled for it — only a genuinely completed goal has nothing to pause.
  tg.disabled = done;
  if ($("goalEdit")) $("goalEdit").disabled = done;
  if ($("goalDel")) $("goalDel").disabled = false;
  renderGoalVerdict();
  _csPaint();   // ROUND 180: the strip label + the goal icon's enabled state
}

/* JAG-1/2: the verdict is the HARNESS's INDEPENDENT check — the acceptance command's
   exit code, the artefacts a closed step cites really existing on disk, plus an
   optional model judge over the objective and the artefacts. It is NOT the agent's
   own justification; it is stored on the goal record and re-read from the backend.

   Space (operator report): it renders as a BADGE in the goal row (`✓` / `✕`), and the
   detail opens only on demand — a collapsed bar is one line, and the detail is capped
   and scrollable. A NEW verification replaces it and a reopened plan invalidates a
   previous pass server-side. */
function renderGoalVerdict() {
  const vd = $("goalVerdict"), badge = $("goalVerdictBadge");
  const v = goalRec && goalRec.verification;
  if (!v) {
    if (vd) vd.hidden = true;
    if (badge) badge.hidden = true;
    return;
  }
  const ok = !!v.verified;
  const when = v.at ? new Date(v.at * 1000).toLocaleTimeString() : "";
  if (badge) {
    badge.classList.toggle("ok", ok);
    badge.classList.toggle("bad", !ok);
    // 2026-12-13 (operator: the row crammed the verdict + clock + absolute
    // workspace path into one narrow pill, so the objective shrank to "A…"):
    // the badge is the verdict WORD only; the time lives in the detail + title.
    badge.textContent = ok ? "✓ verified" : "✕ not verified";
    badge.title = (ok
      ? "the harness's independent check passed"
      : "the harness's independent check FAILED (not the agent's claim) — click for what is missing")
      + (when ? " · checked " + when : "");
    badge.hidden = false;
  }
  if (!vd) return;
  if (!_goalVerdictOpen) { vd.hidden = true; return; }
  vd.hidden = false;
  vd.className = "gb-verdict " + (ok ? "ok" : "bad");
  // JAG-2b (operator: "leva la frase The harness's independent check — failed, togli
  // spazio"): the body carries ONLY the verdict, no heading. WHOSE check it is lives
  // in the badge's tooltip (`badge.title`), which costs no vertical space.
  // 2026-12-13: one line per missing item, the workspace on its own line — the old
  // single line crammed verdict + clock + path + `; `-joined gaps into unreadable
  // small yellow text.
  const _lines = [(ok ? "✓ verified" : "✕ not verified") + (when ? " · " + when : "")];
  if (!ok && (v.missing || []).length)
    v.missing.slice(0, 6).forEach(m => _lines.push("• " + String(m)));
  if (v.workspace) _lines.push("workspace: " + String(v.workspace));
  const txt = _lines.join("\n");
  const t = $("goalVerdictText");
  if (t) t.textContent = txt; else vd.textContent = txt;
}

/* JAG-1/2: the verdict detail collapses back to the badge (the badge is the door in
   BOTH directions). Neither action touches the stored object — it is re-read from the
   backend, and a NEW verification replaces it on its own. */
function goalVerdictToggle() {
  _goalVerdictOpen = !_goalVerdictOpen;
  renderGoalVerdict();
}

function goalVerdictClose() {
  _goalVerdictOpen = false;
  renderGoalVerdict();
}

async function loadGoal(attempt) {
  const sid = sessionId;                 // the session THIS read belongs to
  if (!sid) { goalRec = null; renderGoal(); return null; }
  let got = null, ok = false;
  try {
    got = await api("GET", "/api/goal?session=" + encodeURIComponent(sid));
    ok = !!(got && typeof got === "object" && !got.error);
  } catch (e) { ok = false; }
  // A slower answer for a session the operator already left must never overwrite
  // the active one — boot and the session-switch path both call this.
  if (sid !== sessionId) return goalRec;
  if (ok) { goalRec = got; renderGoal(); return goalRec; }
  // An UNREADABLE answer (transient 401/network during boot) must not erase a real
  // goal from the bar: keep the last good state and retry once.
  if (!attempt) setTimeout(() => { if (sid === sessionId) loadGoal(1); }, 1500);
  return goalRec;
}

/* ---- a81b48468504: `/plan` and `/spec` documents -------------------------------
   The bar is the DURABLE surface (GET /api/docs, like the goal bar); the card in
   the transcript is a one-shot view of the same record. The backend writes the
   file and locks the session; approve/reject are the only ways to release it. */
let _docState = null;
function _docPendingCard(kind) {
  const d = document.createElement("div");
  d.className = "docCard pending";
  d.innerHTML = '<div class="dc-head"><span class="dc-ico">' +
    (kind === "spec" ? uiIcon("ruler") : uiIcon("map")) + '</span><b>generating ' + esc(kind) + '…</b></div>' +
    '<div class="dc-meta">the planner writes the document; the session stays read-only</div>';
  _logAppend(d); scroll();
  return d;
}
function _renderDocCard(r) {
  const kind = r.kind === "spec" ? "spec" : "plan";
  const files = (kind === "spec" && Array.isArray(r.documents))
    ? r.documents.map(x => x.name).join(" · ")
    : (r.rel_path || r.path || "");
  const d = document.createElement("div");
  d.className = "docCard";
  d.innerHTML = '<div class="dc-head"><span class="dc-ico">' +
    (kind === "spec" ? uiIcon("ruler") : uiIcon("map")) + '</span><b>' + esc(r.title || (kind + " document")) +
    '</b><span class="dc-badge">proposed</span></div>' +
    '<div class="dc-meta">' + esc(files) + '</div>' +
    '<pre class="dc-body">' + esc(String(r.excerpt || "").split("\n").slice(0, 12).join("\n")) +
    '</pre><div class="dc-acts">' +
    '<button type="button" class="ghost dc-open">open</button>' +
    '<button type="button" class="ghost dc-approve">approve</button>' +
    '<button type="button" class="ghost dc-reject">reject</button></div>';
  d.querySelector(".dc-open").onclick = () => openInEditor(r.path, { mode: "code" });
  d.querySelector(".dc-approve").onclick = () => docApprove();
  d.querySelector(".dc-reject").onclick = () => docReject();
  _logAppend(d); scroll();
  return d;
}
/* v1051b: a pending card must NEVER be the end state. A planner request that
   hangs (a provider that never answers, or a service restart mid-call) used to
   leave "generating …" on screen for ever and the operator had no way to know it
   had died. The card becomes an explicit failure with the reason. */
function _docFailCard(kind, why) {
  const d = document.createElement("div");
  d.className = "docCard failed";
  d.innerHTML = '<div class="dc-head"><span class="dc-ico" aria-hidden="true">✕</span><b>/' +
    esc(kind) + ' failed</b></div><div class="dc-meta">' + esc(why) + '</div>' +
    '<div class="dc-acts"><button type="button" class="ghost dc-dismiss">dismiss</button></div>';
  d.querySelector(".dc-dismiss").onclick = () => d.remove();
  _logAppend(d); scroll();
  return d;
}
const DOC_WAIT_MS = 600000;      // /spec is 3 thinking model calls; 10 min is the ceiling
async function _runDocCommand(kind, ask, sid) {
  const S = _commandTarget(sid, kind);
  if (!S) return;
  who("user", "/" + kind + " " + ask, null, OPERATOR_SRC);   // 2026-01-01: he typed the command
  const pending = _docPendingCard(kind);
  let r = {};
  const ctl = (typeof AbortController !== "undefined") ? new AbortController() : null;
  const timer = ctl ? setTimeout(() => { try { ctl.abort(); } catch (_) {} }, DOC_WAIT_MS) : null;
  try { r = await api("POST", "/api/docs/" + kind, { session: S, prompt: ask },
                      ctl ? { signal: ctl.signal } : undefined); }
  catch (e) {
    const _msg = String((e && e.message) || e);
    r = { ok: false, error: (e && e.name === "AbortError")
      ? "the planner did not answer within 10 minutes — it may still be running; reload this session to see the document"
      : ((typeof TypeError !== "undefined" && e instanceof TypeError)
          || /fetch|network|connection/i.test(_msg)
        ? "the service did not answer (restart or network) — reload this session to see whether the document landed"
        : _msg) };
  }
  finally { if (timer) clearTimeout(timer); }
  if (pending && pending.parentNode) pending.remove();
  // The operator may have switched sessions while the planner was working: the
  // card belongs to `sid`, never to the transcript on screen now.
  if (sid !== sessionId) {
    if (r && r.ok !== false && !r.error) {
      toast("/" + kind + " written in the session you left — open it to review",
            "ok");
    } else {
      toast("/" + kind + " failed in the session you left: "
            + ((r && r.error) || "unknown reason"), "err");
    }
    return;
  }
  if (!r || r.ok === false || r.error) {
    _docFailCard(kind, (r && r.error) || "document generation failed");
    toast((r && r.error) || "document generation failed", "err");
    if (sid === sessionId) {
      const inp = $("inp");
      if (inp && !(inp.value || "").trim()) {
        inp.value = "/" + kind + " " + ask;
        try { inp.setSelectionRange(inp.value.length, inp.value.length); } catch (_) {}
        _renderCmdChips();
      }
    }
    return;
  }
  _renderDocCard(r);
  loadDocBar();
  toast(kind + " written — " + (r.rel_path || r.path || ""), "ok");
}
/* A session switch must not carry the PREVIOUS session's document bar for even a
   frame ("si mette in sovraimpressione", 2026-11-16). The async read below then
   paints the new session's state; an older in-flight answer is ignored by its
   `sid !== sessionId` guard. */
function _docBarForget() {
  _docState = null;
  const b = $("docBar"); if (b) b.hidden = true;
}
async function loadDocBar() {
  const bar = $("docBar"); if (!bar) return null;
  const sid = sessionId;
  if (!sid) { bar.hidden = true; _docState = null; return null; }
  let r = {};
  try { r = await api("GET", "/api/docs?session=" + encodeURIComponent(sid)); }
  catch (_) { r = {}; }
  if (sid !== sessionId) return _docState;   // a slower answer for the session we left
  _docState = r || null;
  // BUG-016 returns active={} when there is no document: an empty object is
  // truthy in JS, so a doc-less session painted a phantom "plan document"
  // chip. A document is a path — no path means no document here either.
  const a = (r && r.active && r.active.path) ? r.active : null;
  if (!a && !(r && r.plan_mode)) { bar.hidden = true; return _docState; }
  // 2026-11-17 (operator): "rejecting spec or plan into the approvals RH panel
  // doesn't make the approval entity to disappear! also in the msg box in chat".
  // A rejected document is a CLOSED decision: the bar goes away here exactly like
  // the inbox row does. The record stays on the session (the next turn's DOCUMENT
  // block tells the model "the operator REJECTED it"), and a session still LOCKED
  // by a reject-unlock=false keeps the bar, because ⏏ is the only exit then.
  if (a && a.status === "rejected" && !r.plan_mode) { bar.hidden = true; return _docState; }
  bar.hidden = false;
  const kind = a ? (a.kind === "spec" ? "spec" : "plan") : "plan";
  $("docIcon").innerHTML = kind === "spec" ? uiIcon("ruler") : uiIcon("map");
  $("docTitle").textContent = a ? (a.title || (kind + " document")) : "plan mode · no document";
  $("docTitle").disabled = !a || !!a.stale;
  $("docMeta").textContent = a
    ? ((a.rel_path || a.path || "") + (a.status ? " · " + a.status : ""))
    : "the session is locked until you unlock it";
  const badge = $("docBadge");
  badge.hidden = !a;
  if (a) {
    badge.textContent = a.stale ? "file missing" : (a.status || "");
    badge.className = "gb-badge " + (a.status === "approved" && !a.stale ? "ok"
      : (a.status === "rejected" || a.stale ? "bad" : ""));
  }
  bar.classList.toggle("approved", !!a && a.status === "approved" && !a.stale);
  bar.classList.toggle("rejected", !!a && a.status === "rejected");
  bar.classList.toggle("stale", !!a && !!a.stale);
  const busy = !!turnSSE[sid];
  const proposed = !!a && a.status === "proposed" && !a.stale;
  $("docApprove").hidden = !proposed;
  $("docApprove").disabled = busy;
  // 2026-11-17: approving the content is NOT authorising the implementation.
  // ▶ only when the document is approved and the gate is still closed.
  const implementable = !!a && a.status === "approved" && !a.implement && !a.stale;
  $("docImplement").hidden = !implementable;
  $("docImplement").disabled = busy;
  $("docReject").hidden = !proposed;
  $("docReject").disabled = busy;
  // v1051c: the bar must ALWAYS be removable. It used to hide `⏏` for a proposed
  // document (approve/reject were the only exits) and for an approved one (the
  // lock was already released) — so a generated spec/plan stayed on screen for
  // ever with no control at all ("non si può più togliere", live 2026-11-16).
  $("docUnlock").hidden = false;
  $("docUnlock").disabled = busy;
  return _docState;
}
function docOpen() {
  const a = _docState && _docState.active;
  if (!a || !a.path || a.stale) { toast("no document to open", "warn"); return; }
  openInEditor(a.path, { mode: "code" });
}
async function docApprove() {
  if (!sessionId) return null;
  const r = await api("POST", "/api/docs/approve", { session: sessionId });
  if (!r || r.error || r.ok === false) {
    toast("approve: " + ((r && r.error) || "failed"), "err"); return null;
  }
  toast("approved the document — ▶ authorises the implementation", "ok");
  await loadDocBar();
  if (typeof loadApprovals === "function") loadApprovals();   // the inbox shows the decision
  return r;
}
async function docImplement() {
  if (!sessionId) return null;
  const r = await api("POST", "/api/docs/implement", { session: sessionId });
  if (!r || r.error || r.ok === false) {
    toast("implement: " + ((r && r.error) || "failed"), "err"); return null;
  }
  toast("implementation authorised — the write gate is open", "ok");
  await loadDocBar();
  if (typeof loadApprovals === "function") loadApprovals();
  return r;
}
async function docReject() {
  if (!sessionId) return null;
  if (typeof uiConfirm === "function"
      && !(await uiConfirm("reject this document and release the lock?",
                           "The file stays on disk; plan mode is unlocked."))) return null;
  const r = await api("POST", "/api/docs/reject", { session: sessionId });
  if (!r || r.error || r.ok === false) {
    toast("reject: " + ((r && r.error) || "failed"), "err"); return null;
  }
  toast("rejected — the lock is released, the file stays", "ok");
  await loadDocBar();
  if (typeof loadApprovals === "function") loadApprovals();
  return r;
}
async function docUnlock(sid) {
  const S = _commandTarget(sid, "unlock");
  if (!S) return null;
  // The session file is shared with the chat turn; unlocking mid-turn could make
  // the turn's save drop the cleared record (or the reverse). The bar's ⏏ is
  // disabled then too — the keyboard path must say the same thing.
  if (turnSSE[S]) {
    toast("a turn is running — /unlock when it finishes", "warn"); return null;
  }
  if (_docState && !(_docState.active && _docState.active.path) && !_docState.plan_mode) {
    toast("no document or plan mode in this session", "warn"); return null;
  }
  if (typeof uiConfirm === "function"
      && !(await uiConfirm("leave this document's mode?",
                           "The bar closes and /plan or /spec mode is forgotten; the file stays on disk."))) return null;
  const r = await api("POST", "/api/docs/unlock", { session: S });
  if (!r || r.error || r.ok === false) {
    toast("unlock: " + ((r && r.error) || "failed"), "err"); return null;
  }
  toast("mode unlocked — the document stays on disk", "ok");
  await loadDocBar();
  if (typeof loadApprovals === "function") loadApprovals();
  return r;
}

async function goalAct(action, extra) {
  if (!sessionId) return null;
  const body = Object.assign({ session: sessionId, action: action }, extra || {});
  const r = await api("POST", "/api/goal", body);
  if (r && r.error) toast("goal: " + r.error, "warn");
  // ROUND 182 (operator): a resume now STARTS the turn that pursues the goal —
  // the backend launches it detached, so this answer carries the turn id. Say so;
  // the feed's chat.run/chat.user pull the transcript in without a reload.
  if (action === "resume" && r && r.turn) toast("goal resumed — the agent is pursuing it", "ok");
  goalRec = (r && !r.error) ? r : goalRec;
  // A delete answers without a goal object: re-read the real state either way.
  if (!r || r.error || action === "delete") await loadGoal(); else renderGoal();
  return r;
}

function goalToggle() {
  goalMenuClose();
  if (!goalVisible()) return null;
  const st = String(goalRec.effective_status || (goalRec.goal || {}).status || "");
  return goalAct(st === "paused" ? "resume" : "pause");
}

/* JAG-2 (space): the goal actions live in a popover; the bar stays one line.
   ROUND 181 (A54 R180-1): the bar only exists inside the strip's panel, which is a
   z-70 layer above the composer. The popovers are fixed and placed from the panel's
   rect so they sit ABOVE it (and are never clipped or covered) on every viewport. */
function _gbPlaceDropup(node, wide) {
  const body = $("csBody");
  if (!node || !body || body.hidden) return;
  const z = _uiZoom();
  const r = body.getBoundingClientRect();
  node.style.left = "0px"; node.style.top = "0px";
  node.style.width = wide ? ((r.width - 12) / z) + "px" : "";
  const w = node.offsetWidth * z, h = node.offsetHeight * z;
  const vw = window.innerWidth, vh = window.innerHeight;
  let left = wide ? r.left + 6 : r.right - w - 6;
  left = Math.max(8, Math.min(left, vw - w - 8));
  let top = r.top - 6 - h;
  if (top < 8) top = Math.min(r.bottom + 6, vh - h - 8);
  node.style.left = (left / z) + "px";
  node.style.top = (top / z) + "px";
}
function goalMenuToggle() {
  const m = $("goalMenu");
  if (!m) return null;
  m.hidden = !m.hidden;
  if (!m.hidden) _gbPlaceDropup(m, false);
  return null;
}

function goalMenuClose() {
  const m = $("goalMenu");
  if (m) m.hidden = true;
  return null;
}

// A click anywhere outside the popover (or its ⋯ trigger) closes it.
document.addEventListener("click", e => {
  const m = $("goalMenu");
  if (!m || m.hidden) return;
  if (m.contains(e.target)) return;
  if (e.target && e.target.closest && e.target.closest("#goalMore")) return;
  m.hidden = true;
});

/* JAG-1: run an INDEPENDENT verification of the goal on demand. `judge` also asks a
   model to judge the objective against the artefacts (slower, costs one call). The
   detail opens so the operator sees WHAT failed, not only a badge. */
async function goalVerify() {
  goalMenuClose();
  if (!goalVisible()) return null;
  const r = await goalAct("verify", { judge: true });
  _goalVerdictOpen = true;
  renderGoalVerdict();
  return r;
}

/* JAG-2: open the objective in a small WINDOW above the composer — a real multi-line,
   scrollable field where the WHOLE objective is visible and editable. Opened from the
   objective text itself and from the ✎ button; Ctrl+Enter saves, Esc cancels. */
function goalEdit() {
  goalMenuClose();
  if (!goalVisible()) return null;
  const panel = $("goalEditPanel"), box = $("goalEditBox");
  if (!panel || !box) return null;
  box.value = String((goalRec.goal || {}).objective || "");
  if (!box._wired) {
    box._wired = 1;
    box.addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); goalEditSave(); }
      else if (e.key === "Escape") { e.preventDefault(); goalEditCancel(); }
    });
  }
  panel.hidden = false;
  // Programmatic fill must sync the editor's ✨ name (empty = suggest a new
  // goal from this chat, filled = reorganize) — without the event it kept the
  // generic "write this field with AI" name while the field already held text.
  box.dispatchEvent(new Event("input", { bubbles: true }));
  _growGoalEdit();
  // 2026-12-13: inside the status dropup the editor is a FLOW row (18-inspector
  // borrows it, CSS `.cs-body .gb-editor` is static) — placing it as a fixed
  // popover there made it cover the bar and the verdict. Only the standalone
  // (composer) case needs the fixed placement.
  if (panel.parentElement !== $("csBody")) _gbPlaceDropup(panel, true);
  box.focus();
  try { box.setSelectionRange(box.value.length, box.value.length); } catch (e) {}
  return null;
}

function goalEditCancel() {
  const panel = $("goalEditPanel");
  if (panel) panel.hidden = true;
  return null;
}

function goalEditSave() {
  if (!goalVisible()) return null;
  const box = $("goalEditBox");
  const cur = String((goalRec.goal || {}).objective || "");
  const text = box ? String(box.value || "").trim() : "";
  if (!text || text === cur) { goalEditCancel(); return null; }
  const p = goalAct("edit", { objective: text });
  goalEditCancel();
  return p;
}

async function goalDelete() {
  goalMenuClose();
  if (!goalVisible()) return null;
  if (!(await uiConfirm("Delete this goal?", "The chat and the plan stay — only the goal object goes.",
                        { okLabel: "delete", danger: true }))) return null;
  return goalAct("delete");
}
/* ---- run task graph (v0.6: LLM-generated, live, interactive) ---- */
// JAG-431r4: do NOT restore the run id from localStorage. `loadGraph` is now
// session-driven (JAG-431b), so a leftover `sf_run` belonged to a PREVIOUS session;
// `listRunId()` would then hand it to addTask/graphNodeAction and the "+" wrote into
// another session's run. Start null — the session graph (or the session id) is the
// real source once loadPlan() runs.
let curRunId = null;
let graph = null;        // {run_id, session_id, goal, nodes:[], counts, node_count}
let graphFresh = null;   // node id to highlight on the next render

function listRunId() { return (graph && graph.run_id) || curRunId || null; }

function countNodes(nodes) {
  const c = { todo: 0, doing: 0, done: 0, blocked: 0, cancelled: 0, superseded: 0 };
  (nodes || []).forEach(n => c[n.status] = (c[n.status] || 0) + 1);
  return c;
}
/* JAG-403g: the Plan tab's one-line summary — status counts in a fixed order
   (done · superseded · doing · todo · blocked) plus the run id. */
function planSummary(c, runId) {
  const parts = [];
  if (c.done) parts.push(c.done + " done");
  if (c.superseded) parts.push(c.superseded + " super");
  if (c.cancelled) parts.push(c.cancelled + " canc");
  if (c.doing) parts.push(c.doing + " doing");
  if (c.todo) parts.push(c.todo + " todo");
  if (c.blocked) parts.push(c.blocked + " blocked");
  const run = String(runId || "").slice(0, 8);
  return (parts.join(" \u00b7 ") || "empty") + (run ? " \u00b7 run " + run : "");
}
function setRun(id) {
  if (!id || id === curRunId) return;
  curRunId = id; localStorage.setItem("sf_run", id); graph = null; loadGraph();
}
async function loadGraph() {
  // JAG-431b: the SINGLE source of the todo graph is the SESSION graph
  // (`/api/sessions/<sid>/graph`) — the same store `loadPlan()` reads. The old
  // `/api/runs/<curRunId>/graph` path (curRunId came from localStorage `sf_run`)
  // could point at ANOTHER session's run and paint stale todos into this panel
  // (JAG-257). One visual = one real source.
  await loadPlan();
}
function _applyChatGraphEvent(d) {
  // JAG-166: keep the in-chat tree in sync FIRST, independent of the panel state.
  // Decide add-vs-update from the RENDERED map (_chatNodes), not from `graph`:
  // during a live turn `graph` is null/stale, so a status change (todo->doing)
  // was treated as a fresh add, chatNodeAdd early-returned, and the "doing"
  // active scope was never set — that is why nesting only appeared after reload.
  if (_chatNodes[d.node.id]) chatNodeUpdate(d.node); else chatNodeAdd(d.node);
}
function _applyGraphPanelEvent(d) {
  // JAG-431b: the panel renders the SESSION graph; a live node event for THIS
  // session is applied directly (the session filter above is the real boundary —
  // no run-id gate). If the panel has no graph yet, fetch the session graph.
  if (!graph) { loadGraph(); return; }
  graphFresh = d.node.id;
  const i = (graph.nodes || []).findIndex(n => n.id === d.node.id);
  if (i >= 0) graph.nodes[i] = d.node; else graph.nodes.push(d.node);
  graph.node_count = graph.nodes.length; graph.counts = countNodes(graph.nodes);
  renderGraph();
}
function applyGraphEvent(d) {
  // 2026-11-15: the SESSION is the boundary, not `run`. The chat loop stamps its
  // live node events with the session (and the step ids), while only the graph
  // helper adds `run` — so requiring `run` silently DROPPED half of them and the
  // todo cards waited for the next reload. `/api/feed` carries every session, so
  // another session's node is still refused below.
  if (!d || !d.node) return;
  // JAG-168: the global /api/feed delivers events for EVERY session — never paint
  // another session's node into the log currently on screen.
  if (d.session && d.session !== sessionId) return;
  // History already rebuilds chronological task sections. Queue live chat paints
  // until that rebuild finishes; the session graph panel can still update now.
  if (_historyReplaySession === sessionId) _queueHistoryGraphEvent(d);
  else _applyChatGraphEvent(d);
  _applyGraphPanelEvent(d);
}
function planNodes(g) {
  // JAG-194: nodes of the CURRENT plan (graph.plan); untagged nodes belong to
  // plan 1. Keeping every plan's nodes lets the transcript resolve old card ids.
  const cur = (g && g.plan != null) ? g.plan : 1;
  return ((g && g.nodes) || []).filter(n => (n.plan == null ? 1 : n.plan) === cur);
}
/* ── the compact task list (2026-12-06) ──────────────────────────────────────
   Operator: *"se clicchi quei quattro trattini lì deve apparire la nuova modalità
   compatta dei Task … deve essere aperta da quel tasto in alto a sinistra della
   message box"*. ONE trigger, ONE list: the strip's tasks icon (data-cs="plan")
   opens this pane in #csBody — the separate #todoBar row (own icon, own chevron,
   own ✕, own dropup) duplicated the same plan and is gone. It renders the SAME
   `graph` the RH Plan panel renders; that panel is untouched. */
/* 2026-12-10 (operator: coalesce the RH Plan list and this strip list into ONE,
   no duplicated code — a hybrid: compact as the strip, with the panel's
   functions): both surfaces render the same lifecycle from the same `graph`,
   but each carried its OWN glyph map — two truths that already drifted once
   (superseded rendered as the open ○ here). PLAN_MARK/PLAN_WHY is the SINGLE
   map (14-models-approvals.js taskTree reads the same object); _planTitle is
   the single hover text — label · status — what it means — plus the recorded
   reason, i.e. the RH justification on mouse move. The surfaces keep their own anatomy (RH div + detail pane + footer links, strip button
   + jump) and the lifecycle actions stay in the ONE detail (graphNodeAction) —
   only the meaning is shared, never copied.
   2026-12-10 (operator: no square checkboxes, symbols only, both surfaces, same
   colours): the map is ○●✓!⊘⊘ — no box ever held the mark, so a step can never
   read as a checkbox again. The strip glyphs already wore status colours; the RH
   glyph gets them through `.task[data-st] .tmark` below (same tokens). */
const PLAN_MARK = { todo: "○", doing: "●", done: "✓", blocked: "✕", cancelled: "⊘", superseded: "⊘" };
const PLAN_WHY = { todo: "open, not started", doing: "in progress (one step at a time)",
  done: "closed with evidence", blocked: "open, waiting on something",
  cancelled: "closed without a reason", superseded: "abandoned, reason recorded" };
function _planTitle(n) {
  n = n || {};
  const st = n.status || "todo";
  let t = String(n.label || n.title || n.id || "task") + " · " + st + " — " + (PLAN_WHY[st] || "");
  if (n.why) t += " · why: " + String(n.why);
  if (n.reason) t += " · reason: " + String(n.reason);
  return t;
}
/* The nodes the CURRENT CHAT is displaying, in chat order — the LAST fallback for
   both surfaces. A session whose STORED graph is empty (cleared, or a graph-less
   session) still shows todo groups in the transcript: the chat paints them from
   `graph.node.added`/`updated` frames, registered in `_chatData` by `_paintNode`.
   No node is invented and no other session is read. */
function _chatPlanNodes() {
  return [..._chatData.values()].filter(n => n && n.id);
}
/* Render the chat's own nodes into the RH Plan panel (`#tasks`) so `#graphHead`,
   `#taskCount` and `_csLabel()`'s "N/M tasks Completed" all agree with the transcript.
   Used only after the stored graph AND its latest-non-empty-plan fallback are empty. */
function _renderChatGraph(box, nodes) {
  const c = countNodes(nodes);
  $("graphHead").textContent = "chat tasks · " + nodes.length + " nodes · " + (c.done || 0) + " done";
  $("taskCount").textContent = (c.done || 0) + "/" + nodes.length;
  _isum("sPlan", planSummary(c, ""), (c.todo || c.doing || c.blocked) ? "" : "ok");
  box.innerHTML = '<div class="plan-history-note" role="status">the stored plan is empty — showing the '
    + nodes.length + ' task(s) this chat is displaying</div>' + taskTree(nodes);
  box.querySelectorAll(".task").forEach(el => {
    const n = nodes.find(x => String(x.id) === el.dataset.id);
    el.onclick = () => { if (!n) return; showNodeDetail(n); _scrollToNode(n.id); };
    el.oncontextmenu = (e) => { e.preventDefault(); if (n) _todoCtx(e, n); };
    if (n) { el.title = _planTitle(n) + " · click to show details and jump the chat to this step"; _longPress(el, () => _todoPeek(n, el)); }
    const rwb = el.querySelector(".task-rw");
    if (rwb && n) rwb.onclick = (e) => { e.stopPropagation(); rewindToTodo(n.id); };
    _wireJobChips(el, n);
  });
  $("remaining").innerHTML = "";
  _csLabel();
}
function renderTaskList(host) {
  const box = host || $("csBody");
  if (!box) return;
  // JAG-640: when the CURRENT plan has no steps but the session graph still holds
  // nodes, follow renderGraph's JAG-307 fallback — show the LATEST NON-EMPTY plan
  // with a history note. Without it this pane read "no tasks in this session yet"
  // while the strip label above it (fed by renderGraph's counts) said
  // "4/5 tasks Completed": two surfaces on one graph, two answers.
  let nodes = graph ? planNodes(graph) : [];
  let historyNote = "";
  if (!nodes.length && graph && (graph.nodes || []).length) {
    const curP = (graph.plan != null) ? graph.plan : 0;
    const maxP = Math.max.apply(null, graph.nodes.map(n => (n.plan == null ? 1 : n.plan)));
    nodes = graph.nodes.filter(n => (n.plan == null ? 1 : n.plan) === maxP);
    historyNote = "Current plan " + curP + " is empty; showing historical plan " + maxP + ".";
  }
  // After the stored plan AND its latest-non-empty fallback are BOTH empty, show the
  // tasks the CHAT is displaying — the transcript can paint todo groups while the
  // stored graph holds nothing, and this pane used to read "no tasks in this session
  // yet" over a chat full of steps.
  if (!nodes.length) {
    const _chat = _chatPlanNodes();
    if (_chat.length) {
      nodes = _chat;
      historyNote = "The stored plan is empty — showing the " + _chat.length + " task(s) this chat is displaying.";
    }
  }
  box.innerHTML = "";
  if (!nodes.length) {
    const e = document.createElement("div");
    e.className = "cs-empty";
    e.textContent = "no tasks in this session yet";
    box.appendChild(e);
    return;
  }
  if (historyNote) {
    const hn = document.createElement("div");
    hn.className = "cs-empty";
    hn.textContent = historyNote;
    box.appendChild(hn);
  }
  // The done/total COUNT lives in the strip's status label next to this icon (one
  // number, one place); the pane names the task in progress instead of repeating it.
  const cur = nodes.find(n => n.status === "doing") || nodes.find(n => n.status === "blocked")
    || nodes.find(n => n.status === "todo");
  const head = document.createElement("div");
  head.className = "tb-head";
  head.textContent = cur ? "now: " + String(cur.label || cur.title || "") : "all tasks done";
  if (cur) { head.title = _planTitle(cur); _longPress(head, () => _todoPeek(cur, head)); }
  box.appendChild(head);
  nodes.forEach(n => {
    const st = n.status || "todo";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-row " + st;
    b.dataset.id = n.id || "";
    // 2026-12-10: the glyph AND the hover come from the SINGLE plan map above —
    // no second map here (the old ✓●!⊘⊘○ copy drifted on superseded). The title
    // carries the recorded reason: the RH panel's justification, on mouse move.
    // Right-click jumps to the constellation on this node: the RH footer link's
    // power, without duplicating its footer.
    const glyph = PLAN_MARK[st] || "○";
    b.innerHTML = '<span class="tb-st" aria-hidden="true">' + glyph + "</span>"
      + '<span class="tb-lbl">' + esc(String(n.label || n.title || n.id || "task")) + "</span>"
      + (n.id ? '<span class="tb-step">' + esc(String(n.id)) + "</span>" : "");
    b.title = _planTitle(n);
    _longPress(b, () => _todoPeek(n, b));
    b.onclick = () => _taskGo(n.id);
    b.oncontextmenu = (e) => {
      try { e.preventDefault(); } catch (_) {}
      _lastPlanNode = n.id; _showInConstellation(n);
    };
    box.appendChild(b);
  });
}
function _taskGo(id) {
  if (!id) return;
  // Keep the existing behaviour: flash + scroll the step's transcript section.
  let det = null;
  try { det = document.querySelector('#log details.tctree[data-id="' + CSS.escape(String(id)) + '"]'); }
  catch (e) { det = null; }
  if (det) {
    det.open = true;
    det.classList.add("tctree-flash");
    try { det.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (e) { det.scrollIntoView(); }
    setTimeout(() => det.classList.remove("tctree-flash"), 1400);
  }
  // 2026-12-14: selecting a strip row must select the SAME node in the RH plan/todo
  // panel that clicking its own RH row does. ONE selection path — the shared
  // `_focusPlanNode` already used by the deep-link and postMessage entries — so the
  // two surfaces stay one object (webui.md rule 4), never a second copy. Before this
  // the strip click only flashed the transcript and left the panel unchanged.
  _focusPlanNode(id);
  // A node with no row in the RH panel (its plan was deleted, or an unreferenced
  // done/cancelled/superseded step) must still give the operator an explicit,
  // VISIBLE outcome — never a silent no-op (webui.md rule 1: a state is seen,
  // never a blank/mute surface). The row is in the DOM synchronously: both surfaces
  // are painted together from the same node set, so a present row means
  // `_focusPlanNode` already selected it.
  let row = null;
  try { row = document.querySelector('#tasks .task[data-id="' + CSS.escape(String(id)) + '"]'); }
  catch (e) { row = null; }
  if (!row) _taskNotSelectable(id);
}
/* The clicked task has no row in the RH panel. Show the node's own detail from the
   chat registry when the transcript still holds it, otherwise say plainly that it
   cannot be selected. The Plan inspector section is opened first so the outcome is
   SEEN, not written into a collapsed pane. */
function _taskNotSelectable(id) {
  focusInsp("plan");
  const node = _chatData.get(String(id)) || null;
  if (node) { _lastPlanNode = node.id; showNodeDetail(node); return; }
  const box = $("taskDetail");
  if (!box) return;
  box.innerHTML = '<div class="cs-empty" role="status">task ' + esc(String(id))
    + ' is not in the plan panel — its plan was deleted, or it is an old step with no card.</div>';
}
function renderGraph() {
  // ONE renderer for the compact list: while its pane is open in #csBody it follows
  // the same `graph` this function just repainted.
  if (_csIsOpen("plan")) renderTaskList($("csBody"));
  const box = $("tasks"); box.innerHTML = ""; $("taskDetail").innerHTML = "";
  // The tasks the CHAT is displaying, in chat order — the panel's LAST fallback.
  const _chat = _chatPlanNodes();
  if (!graph) {
    // 2026-11-01: "run graph: —" above "no run graph yet — send a request" said
    // the same thing twice in a 140px rail. One line, one truth.
    // But a session whose STORED graph is empty (cleared, graph-less) can still be
    // DISPLAYING todo groups in the transcript: fall back to those.
    if (_chat.length) { _renderChatGraph(box, _chat); return; }
    box.innerHTML = '<div class="remaining">no run graph yet — send a request</div>';
    $("graphHead").textContent = ""; $("taskCount").textContent = "";
    _isum("sPlan", "");
    return;
  }
  // JAG-194: the graph keeps EVERY plan's nodes (so the transcript can resolve
  // old card ids on reload); the panel shows only the CURRENT plan.
  // JAG-307: when the current plan has no steps, keep the latest non-empty plan
  // visible, but label it as history so it cannot be mistaken for current work.
  const _pn = planNodes(graph);
  const _curP = (graph.plan != null) ? graph.plan : 0;
  let _nodes = _pn;
  let _shownP = _curP;
  let _historyNote = "";
  if (!_nodes.length && (graph.nodes || []).length) {
    const _maxp = Math.max.apply(null, graph.nodes.map(n => (n.plan == null ? 1 : n.plan)));
    _nodes = graph.nodes.filter(n => (n.plan == null ? 1 : n.plan) === _maxp);
    _shownP = _maxp;
    _historyNote = "Current plan " + _curP + " is empty; showing historical plan " + _shownP + ".";
  }
  // After that stored-plan fallback is ALSO empty, render the tasks the CHAT displays
  // (the transcript can paint todo groups while the stored graph holds nothing).
  if (!_nodes.length && _chat.length) { _renderChatGraph(box, _chat); return; }
  // JAG-431r8: the panel used to show ONLY the current plan, so a session whose
  // todos span successive plans looked like it had just a couple (the Master showed
  // n18/n19 while 19 todos existed across 5 plans). Show EVERY other plan in a
  // collapsible section (collapsed by default) so nothing is hidden. When a fallback
  // plan is shown, the note above identifies it as history. The MODEL's todo rendering
  // remains scoped to the current plan.
  const _older = (graph.nodes || []).filter(n => (n.plan == null ? 1 : n.plan) !== _shownP);
  const c = countNodes(_nodes);
  // 2286b5279c16: the run goal used to be hard-cut at 40 chars with no ellipsis and no
  // way to read the rest. The header keeps a short preview (80 chars + …) and
  // the FULL goal lives in the usual expandable dropdown, escaped.
  // e040bdd8274a: the preview cuts at a word boundary, not mid-word; and when the
  // plans moved on past the run start (plan > plan_base), the goal is labelled
  // as the run-start goal — the counts are live while the goal text is a fossil.
  const _goalFull = graph.goal || "";
  let _cut = _goalFull.slice(0, 80);
  const _sp = _cut.lastIndexOf(" ");
  if (_goalFull.length > 80 && _sp > 40) _cut = _cut.slice(0, _sp);
  const _goalPrev = _goalFull.length > 80 ? _cut + "…" : _goalFull;
  const _staleGoal = (graph.plan || 1) > (graph.plan_base || 1);
  // 8a74f5953eca: the header carries NO session/job number. The run id identifies the
  // run; the session lives in the sidebar (roster A id or J sequence). A bare
  // "J155"/"J182" prefix read as a team job that does not exist — so it is gone.
  // 2026-12-05 (operator, phone screenshot of the Plan panel: the header read
  // `run architec · 5 nodes · 4 done`). The run id was SLICED to 8 characters, so
  // a real name was cut mid-word. An id is a NAME, not a hash: print it whole, let
  // the panel elide it when the row is narrow, and keep the full text in `title`.
  const _rid = String(graph.run_id || "");
  $("graphHead").innerHTML = '<span class="gh-run" title="' + _attr(_rid) + '">run '
    + esc(_rid) + "</span>"
    + esc(" · " + _nodes.length + " nodes · " + (c.done || 0) + " done") +
    (_goalFull ? ' · <details class="goalfull"><summary title="click to expand the full run goal">' +
      esc(_goalPrev) +
      (_staleGoal ? ' <span class="stale-goal" title="this run started with this goal; the plans above moved on since">· run-start goal</span>' : "") +
      '</summary><div class="goalfull-body">' + esc(_goalFull) + "</div></details>" : "");
  $("taskCount").textContent = (c.done || 0) + "/" + _nodes.length;
  _csLabel();   // ROUND 180: the strip's "X/Y tasks Completed" follows the plan
  _isum("sPlan", planSummary(c, graph.run_id), (c.todo || c.doing || c.blocked) ? "" : "ok");
  let _olderHtml = "";
  if (_older.length) {
    const _byPlan = {};
    _older.forEach(n => { const p = (n.plan == null ? 1 : n.plan); (_byPlan[p] ||= []).push(n); });
    const _keys = Object.keys(_byPlan).sort((a, b) => a - b);
    const _inner = _keys.map(p => {
      const _oc = countNodes(_byPlan[p]);
      // bba0f231393d: a plan is only an ordinal scope, so its STATE is derived from its
      // nodes (never stored): "3 done · 2 open" is what tells the operator that
      // this old plan still has work stranded in it.
      const _op = (_oc.todo || 0) + (_oc.doing || 0) + (_oc.blocked || 0);
      // JAG-514: an old plan can be DELETED for real (the nodes are the plan, and
      // the tasks panel + the Control constellation read the same graph), so the
      // operator is no longer stuck with every plan the session ever opened.
      // The ✕ lives OUTSIDE the <details> (absolutely positioned over the summary
      // line): an interactive control nested in <summary> is the a11y anti-pattern
      // this file already avoids, and children of a CLOSED <details> are not rendered.
      return '<div class="older-wrap"><details class="older-plans">' +
        '<summary class="remaining u-ptr">older plan ' + p +
        ' \u00b7 ' + _byPlan[p].length + ' node(s) \u00b7 ' + (_oc.done || 0) + ' done' +
        (_op ? ' \u00b7 ' + _op + ' open' : '') + '</summary>' +
        taskTree(_byPlan[p]) + '</details>' +
        '<button class="plan-drop" data-plan="' + p + '" title="delete this plan and its ' +
        _byPlan[p].length + ' step(s) — they disappear from this panel AND from the ' +
        'Control constellation; the chat itself is kept" aria-label="delete older plan ' +
        p + '">✕</button></div>';
    }).join("");
    // Single collapsed general OLD PLAN menu nesting every older plan.
    // e70e69a81b16: the count is DISTINCT stored plans, not the max plan id — a deleted
    // plan (✕, JAG-514) leaves a gap (e.g. plans 1-6,8-14 = 13 plans, 7 deleted).
    // Show the gap so "13 vs 14" never reads as a miscount.
    const _tot = _older.length;
    // bba0f231393d: the group line carries the number that matters — how much work is
    // still OPEN in history — so "OLD PLAN" is not a mute label.
    const _openOld = _older.filter(n => ["todo", "doing", "blocked"].includes(n.status)).length;
    let _gap = "";
    if (_keys.length) {
      const _nums = _keys.map(Number);
      const _lo = Math.min.apply(null, _nums), _hi = Math.max.apply(null, _nums);
      const _missing = [];
      for (let _p = _lo; _p <= _hi; _p++) if (!(_byPlan[_p])) _missing.push(_p);
      if (_missing.length) _gap = " (missing: " + _missing.join(", ") + " — deleted)";
    }
    // 28f2ba89bdb8: one gesture deletes ALL old plans (keep current). The ✕ lives
    // OUTSIDE the <details> next to it (same a11y rule as the per-plan ✕):
    // same older-wrap flex row, same ghost plan-drop style — a bare button
    // below the menu is NOT acceptable (it reads as a primary action).
    _olderHtml = '<div class="older-wrap"><details class="older-plans-all"><summary class="remaining u-ptr">OLD PLAN \u00b7 ' +
      _keys.length + ' plan(s) \u00b7 ' + _tot + ' node(s) · ' + (_openOld ? _openOld + ' open' : 'all closed') +
      _gap + '</summary>' + _inner + '</details>' +
      '<button class="plan-drop plan-drop-all" title="delete ALL ' + _keys.length +
      ' old plan(s) (' + _tot + ' step(s)) — the current plan, the Control ' +
      'constellation current nodes and the chat are kept" aria-label="delete all old plans">\u2715</button></div>';
  }
  const _historyHtml = _historyNote
    ? '<div class="plan-history-note" role="status">' + esc(_historyNote) + "</div>"
    : "";
  box.innerHTML = _historyHtml + taskTree(_nodes) + _olderHtml;
  box.querySelectorAll(".task").forEach(el => {
    // JAG-431r8: resolve against ALL nodes (not just the shown plan) so the rows in
    // the collapsible "older plans" sections are clickable too.
    const n = (graph.nodes || []).find(x => String(x.id) === el.dataset.id);
    // JAG-274: clicking a todo shows its detail AND jumps the chat to that step's
    // section (so you can see where that node is in the conversation).
    el.onclick = () => { if (!n) return; showNodeDetail(n); _scrollToNode(n.id); };
    // JAG-424: right-click a todo → a menu to circle it in the Control constellation.
    el.oncontextmenu = (e) => { e.preventDefault(); if (n) _todoCtx(e, n); };
    if (n) { el.title = _planTitle(n) + " · click to show details and jump the chat to this step"; _longPress(el, () => _todoPeek(n, el)); }
    // JAG-431d: per-todo rewind — undo THIS step and everything done after it.
    const rwb = el.querySelector(".task-rw");
    if (rwb && n) rwb.onclick = (e) => { e.stopPropagation(); rewindToTodo(n.id); };
    // b45a709c376e: the J-chip is a bridge into the team job, not inert text — click it
    // for the job text + a button that opens the Job panel in Control. The row
    // click still shows the todo; the chip click shows the job (stopPropagation
    // so the two never fight). Single shared bridge: taskDetail renders the
    // job (same GET /api/jobs/<id> the deck uses), _showJobInControl opens the
    // deck and hands it the job id via postMessage (same pattern as
    // _showInConstellation/_showAgentInOrganigram).
    _wireJobChips(el, n);
    if (n && n.id === graphFresh) el.classList.add("fresh");
    // JAG-465: pulse ONLY the step of a REAL live turn on THIS session. A persisted
    // 'doing' left behind by a finished turn must never look active (the operator's
    // "doing but nothing is running" report).
    if (n && n.status === "doing" && runningSessions[sessionId]) el.classList.add("live");
  });
  // JAG-514: the ✕ on an "older plan" deletes that plan (and its steps) for real.
  // stopPropagation keeps the click from toggling the <details> around it.
  box.querySelectorAll(".plan-drop").forEach(b => {
    b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); dropPlan(Number(b.dataset.plan)); };
  });
  // 28f2ba89bdb8: bulk delete — every plan below the current one, one confirm.
  box.querySelectorAll(".plan-drop-all").forEach(b => {
    b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); dropAllOldPlans(); };
  });
  $("remaining").innerHTML = "";
}
/* JAG-514: remove ONE older plan from the session graph. The graph IS the plan:
   the tasks panel, the model's todo list and the Control constellation all read it,
   so the steps disappear from every surface at once. The chat transcript is kept —
   the conversation happened, and its cards simply stop resolving to a live step. */
async function dropPlan(p) {
  if (!sessionId || !graph) return;
  const n = (graph.nodes || []).filter(x => (x.plan == null ? 1 : x.plan) === p).length;
  if (!(await confirmDelete("delete older plan " + p + " and its " + n +
      " step(s)? They disappear from this panel and from the Control constellation. "
      + "The chat itself is not touched."))) return;
  let r = null;
  try {
    r = await api("POST", "/api/sessions/" + encodeURIComponent(sessionId)
                       + "/graph/plan/drop", { plan: p });
  } catch (e) { r = { error: String(e) }; }
  if (!r || !r.ok) { toast("delete failed — " + ((r && r.error) || "?"), "err"); return; }
  toast("plan " + p + " deleted (" + r.removed + " step(s))", "ok");
  await loadGraph();
}
/* 28f2ba89bdb8: remove ALL older plans at once (keep the current one). Same truth as
   dropPlan — the graph IS the plan, so the steps disappear from the panel,
   the model prompt and the Control constellation together. "Everything"
   (current plan included) is the session reset, not this button. */
async function dropAllOldPlans() {
  if (!sessionId || !graph) return;
  const cur = (graph.plan != null) ? graph.plan : 1;
  const old = (graph.nodes || []).filter(n => (n.plan == null ? 1 : n.plan) !== cur);
  if (!old.length) { toast("no old plans — only the current one", "ok"); return; }
  const plans = [...new Set(old.map(n => (n.plan == null ? 1 : n.plan)))].sort((a, b) => a - b);
  if (!(await confirmDelete("delete ALL " + plans.length + " old plan(s) (" +
      plans.join(", ") + ") and their " + old.length +
      " step(s)? The current plan, the chat and the Control constellation's " +
      "current nodes are kept."))) return;
  let r = null;
  try {
    r = await api("POST", "/api/sessions/" + encodeURIComponent(sessionId)
                       + "/graph/plan/drop-old", {});
  } catch (e) { r = { error: String(e) }; }
  if (!r || !r.ok) { toast("delete failed — " + ((r && r.error) || "?"), "err"); return; }
  toast("deleted plans " + (r.plans || []).join(", ") + " (" + r.removed + " step(s))", "ok");
  await loadGraph();
}
/* JAG-424: right-click menu on a todo — "Show in constellation" circles that task in
   the Control deck's constellation panel (crosses into the iframe via postMessage). */
function _closeTodoCtx() { const m = document.getElementById("todoCtx"); if (m) m.remove(); }
function _todoCtx(ev, n) {
  _closeTodoCtx();
  const m = document.createElement("div");
  m.id = "todoCtx"; m.className = "card";
  m.style.cssText = "position:fixed;z-index:200;padding:4px;min-width:200px";
  m.innerHTML = '<button class="ghost mi">\u25ce Show in constellation</button>';
  document.body.appendChild(m);
  _placeMenu(m, ev.clientX, ev.clientY, false);
  m.querySelector("button").onclick = () => { _closeTodoCtx(); _showInConstellation(n); };
  setTimeout(() => document.addEventListener("mousedown", _closeTodoCtx, { once: true }), 0);
}
/* 2026-12-20 (operator): the strip truncates every label and a `title`
   tooltip never fires on a phone. Long-press (500ms, movement cancels) on a
   todo — strip or RH row — opens this peek card: the FULL label, the step's
   justification (`why`, written at creation) and any recorded reason.
   Desktop keeps the hover title (`_planTitle`, same text). */
function _closeTodoPeek() { const m = document.getElementById("todoPeek"); if (m) m.remove(); }
function _todoPeek(n, anchor) {
  _closeTodoPeek(); _closeTodoCtx();
  n = n || {};
  const m = document.createElement("div");
  m.id = "todoPeek"; m.className = "card";
  m.style.cssText = "position:fixed;z-index:210;padding:10px 12px;max-width:min(420px,92vw);white-space:pre-wrap";
  const st = n.status || "todo";
  const _evN = (n.evidence || []).length;
  const _refs = (n.evidence || []).reduce((a, e) => a + ((e && e.sources) || []).length, 0);
  const _claims = (n.evidence || []).filter(e => e && e.claim && !e.superseded).length;
  m.innerHTML = '<div style="color:var(--txt)">' + esc(String(n.label || n.title || n.id || "task")) + "</div>"
    + '<div style="color:var(--dim);margin-top:4px">' + esc(st) + " — " + esc(PLAN_WHY[st] || "") + "</div>"
    + ((n.deps || []).length ? '<div style="color:var(--dim);margin-top:4px">deps: ' + esc(n.deps.join(", ")) + "</div>" : "")
    + (_evN ? '<div style="color:var(--dim);margin-top:4px">evidence: ' + _evN + " · " + _refs + " source(s)" + (_claims ? " · " + _claims + " claim(s) no source" : "") + "</div>" : "")
    + (n.why ? '<div style="color:var(--dim);margin-top:4px">why: ' + esc(String(n.why)) + "</div>" : "")
    + (n.reason ? '<div style="color:var(--dim);margin-top:4px">reason: ' + esc(String(n.reason)) + "</div>" : "");
  document.body.appendChild(m);
  const r = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
  _placeMenu(m, r ? r.left : 60, r ? r.top : 60, false);
  setTimeout(() => document.addEventListener("mousedown", _closeTodoPeek, { once: true }), 0);
}
function _longPress(el, fn) {
  if (!el || !fn) return;
  let t = null, x = 0, y = 0;
  const clear = () => { if (t) { clearTimeout(t); t = null; } };
  el.addEventListener("pointerdown", e => {
    x = e.clientX; y = e.clientY; clear();
    t = setTimeout(() => { t = null; el.dataset.lp = "1"; fn(); }, 500);
  });
  el.addEventListener("pointermove", e => {
    if (Math.abs(e.clientX - x) > 10 || Math.abs(e.clientY - y) > 10) clear();
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach(ev =>
    el.addEventListener(ev, () => setTimeout(clear, 0)));
  // the release after a long-press still produces a click — swallow THAT
  // one (capture phase, once) so peeking never also triggers the row action.
  el.addEventListener("click", e => {
    if (el.dataset.lp) { delete el.dataset.lp; e.stopPropagation(); e.preventDefault(); }
  }, true);
}
/* JAG-431r10: Plan ↔ constellation navigation.
   Forward — the "◇ constellation" button (and the todo right-click menu) opens the
   Control deck and rings the selected task. Reverse — a double-click on a
   constellation task hops back here, opens the Plan panel and reveals the task row,
   expanding the collapsible "older plan" group when the node lives in one. */
let _lastPlanNode = null;   // the last task the RH Plan panel detailed (button target)
function _planRing(f, tries) {
  // bring the deck's DOCKED constellation panel itself into view, not just a node.
  try {
    const p = f.contentDocument && f.contentDocument.getElementById("constPanel");
    if (p && p.scrollIntoView) p.scrollIntoView({ block: "center", behavior: "smooth" });
  } catch (e) {}
}
function _showInConstellation(n) {
  // 2026-11-16: the constellation now opens in the Sessions page's own window;
  // the deck's panel and focus message are unchanged.
  _ensureDeckPanel("const");
  const f = document.getElementById("panelFrame");
  const id = n && n.id ? String(n.id) : null;
  // 9022704efa18: carry the ACTIVE chat session. The deck's constellation is registry-scoped
  // and a plain chat session is not an org agent, so without this it fell back to the
  // team board (agents[0]) — the operator's "it shows the view, not the constellation".
  const sid = (typeof sessionId === "string" && sessionId) ||
              (graph && (graph.session_id || graph.session)) || null;
  // the iframe boots on first open — post repeatedly so the message lands once the
  // deck is live (and ring the panel on the first successful delivery). The message
  // is sent even with no node so the deck can still switch to the active session.
  let n2 = 0, rang = false;
  const iv = setInterval(() => {
    try {
      if (f.contentWindow && f.contentDocument && f.contentDocument.readyState === "complete") {
        if (!rang) { rang = true; _planRing(f, n2); }
        f.contentWindow.postMessage({ type: "longrun-focus-node", id: id, session: sid }, location.origin);
      }
    } catch (e) {}
    if (++n2 >= 10) clearInterval(iv);
  }, 350);
}
/* JAG-2.9: the Sessions rail's "Show in organigram" — open the Control deck and
   hand the iframe a session id. The deck selects that agent's row AND its org-chart
   node, and REMEMBERS the selection across its 5s polling refresh. */
function _showAgentInOrganigram(sid) {
  if (!sid) return;
  _ensureDeckPanel("org");
  const f = document.getElementById("panelFrame");
  let n = 0;
  const iv = setInterval(() => {
    try {
      if (f && f.contentWindow && f.contentDocument
          && f.contentDocument.readyState === "complete") {
        f.contentWindow.postMessage({ type: "longrun-focus-agent", session: sid, force: true }, location.origin);
      }
    } catch (e) {}
    if (++n >= 10) clearInterval(iv);
  }, 350);
}
/* JAG-431r10: the "◇ constellation" button target — the task the RH panel last
   detailed, else the active (doing) node, else just open the deck. */
function showConstellation() {
  const _nodes = (typeof planNodes === "function" ? planNodes(graph) : ((graph && graph.nodes) || []));
  const n = (_lastPlanNode && _nodes.find(x => String(x.id) === String(_lastPlanNode))) ||
            (_activeNodeId && _nodes.find(x => String(x.id) === String(_activeNodeId))) ||
            _nodes.find(x => x.status === "doing") || null;
  _showInConstellation(n);
}
/* JAG-431r10: focus ONE task row in the RH Plan panel: open the panel, uncollapse any
   ancestor "older plan" group, reveal + flash the row, and fill the detail box. */
function _focusPlanNode(nid) {
  if (!nid) return;
  openTab("tasks");            // reveals + focuses the Plan inspector section (RH panel)
  _scrollToNode(nid);          // keep the chat in sync (JAG-296)
  let tries = 0;
  const go = () => {
    const esc_ = (window.CSS && CSS.escape) ? CSS.escape(String(nid)) : String(nid);
    const task = document.querySelector('#tasks .task[data-id="' + esc_ + '"]');
    if (!task) { if (++tries < 10) setTimeout(go, 250); return; }
    let d = task.closest("details");
    while (d) { d.open = true; d = d.parentElement ? d.parentElement.closest("details") : null; }
    const n = ((graph && graph.nodes) || []).find(x => String(x.id) === String(nid));
    if (n) showNodeDetail(n);
    task.scrollIntoView({ block: "center", behavior: "smooth" });
    task.classList.add("fresh");
    setTimeout(() => task.classList.remove("fresh"), 1600);
  };
  setTimeout(go, 120);
}
function showNodeDetail(n) {
  n = n || {};
  if (n.id) _lastPlanNode = n.id;   // JAG-431r10: the "◇ constellation" button target
  const ev = (n.evidence || []).filter(Boolean).map(e => "• " + (e.text || "") +
    (((e.sources) || []).length ? "  [" + e.sources.map(s => (s.path || "") + (s.start ? ":" + s.start : "")).join(", ") + "]" : "") +
    (e.claim && !e.superseded ? "  (claim — no source)" : "") +
    (e.superseded ? "  (superseded)" : "")).join("\n") || "(no evidence yet)";
  $("taskDetail").innerHTML =
    `<div style="color:var(--txt)">${esc(_todoid(n))}${n.jid ? " · " + esc(_nodeJob(n)) : ""} · ${esc(n.id)} · ${esc(n.status)}` +
    ((n.deps || []).length ? " · deps " + esc(n.deps.join(", ")) : "") + `</div>` +
    // 2026-11-01: the row keeps ONE count chip; the full breakdown lives here, so
    // removing the two extra chips lost no information.
    (function () {
      const items = (n.evidence || []).filter(Boolean);
      if (!items.length) return "";
      const refs = items.reduce((a, e) => a + (((e && e.sources) || []).length), 0);
      const claims = items.filter(e => e && e.claim && !e.superseded).length;
      return `<div style="color:var(--dim);margin:4px 0">evidence: ${items.length} item(s) · ${refs} source reference(s)` +
        (claims ? ` · <span style="color:var(--warn)">${claims} claim(s) with no source</span>` : "") + `</div>`;
    })() +
    `<div style="white-space:pre-wrap;margin:4px 0;color:var(--txt)">${esc(String(n.label || n.title || n.id || "task"))}</div>` +
    (n.why ? `<div style="color:var(--dim);margin:4px 0">why: ${esc(n.why)}</div>` : "") +
    (n.reason ? `<div style="color:var(--dim);margin:4px 0">reason: ${esc(n.reason)}</div>` : "") +
    `<details style="margin:4px 0"><summary class="remaining u-ptr">evidence details</summary><div style="white-space:pre-wrap;margin:4px 0">${esc(ev)}</div></details>` +
    // bba0f231393d: the detail panel is where a step is CLOSED, so it must offer the
    // whole lifecycle — including `superseded` (abandon with a why), which had
    // no control at all while the API silently dropped the reason it requires.
    `<div class="graphrow" title="todo → doing → done (evidence) · superseded (why) · cancel/blocked">` +
    `<button class="ghost" data-a="done">✓ done</button>` +
    `<button class="ghost" data-a="doing">▶ doing</button>` +
    `<button class="ghost" data-a="blocked">✕ blocked</button>` +
    `<button class="ghost" data-a="superseded" title="abandon this step and record WHY it is no longer needed">\u2298 superseded</button>` +
    `<button class="ghost" data-a="cancel">✕ cancel</button>` +
    // 551a31620401: a step left in an OLD plan is invisible to the model (it only reads the
    // current plan), so it can never be closed by it — carrying it back is the one
    // move that makes the step real work again, with its id and evidence intact.
    ((n.plan != null && graph && n.plan !== (graph.plan == null ? 1 : graph.plan))
      ? `<button class="ghost" data-a="carry" title="move this step from older plan ${esc(String(n.plan))} into the current plan ${esc(String(graph.plan))}">→ current plan</button>`
      : "") +
    `</div>` +
    `<div class="remaining">done needs evidence · superseded needs a why · cancel closes silently · blocked waits</div>`;
  $("taskDetail").querySelectorAll("button").forEach(b =>
    b.onclick = () => graphNodeAction(n.id, b.dataset.a));
}
/* b45a709c376e/670b74bf0bd6: job bridge — click a J-chip in the RH Plan panel and see the
   TEAM job (same GET /api/jobs/<id> the Control deck renders), not just the
   todo. Job and subjob are different entities: a subjob chip (J17.4) shows
   the parent job focused on that subjob's own row. */
async function _showJobThread(jid) {
  // JAG-668 (operator: *"clicking it must open that job — not the old single-shot
  // view but the thread, so I can see what that job actually did"*): the SAME
  // GET /api/jobs/<id> the deck renders, but shown as a THREAD — aim, coordinator,
  // workers, every subjob with its status/todos, times, error, cost, comments and
  // products — instead of the two-line summary `_showJobDetail` used to paint. The
  // deck focus stays the EXISTING `_showJobInControl` (one implementation).
  const box = $("taskDetail");
  if (!box) return;
  const full = _fullJ(jid);
  const dot = full.indexOf(".");
  const parent = dot < 0 ? full : full.slice(0, dot);
  const wantSub = dot < 0 ? null : full;
  box.innerHTML = `<div class="remaining">loading ${esc(parent)}…</div>`;
  let j = null;
  try { j = await api("GET", "/api/jobs/" + encodeURIComponent(parent)); } catch (e) { j = { error: String(e) }; }
  if (!j || j.error || j.ok === false) {
    box.innerHTML = `<div style="color:var(--err)">job ${esc(parent)} — ` +
      esc((j && (j.error || j.message)) || "not found (deleted? the registry holds live jobs)") +
      `</div>`;
    return;
  }
  const row = (k, v) => (v === undefined || v === null || v === "")
    ? "" : `<div class="threadrow"><b>${esc(k)}</b> ${esc(String(v))}</div>`;
  const who = (x) => (x && typeof x === "object")
    ? String(x.name || x.id || JSON.stringify(x)) : String(x == null ? "" : x);
  const workers = Array.isArray(j.agents) ? j.agents.map(who).join(", ") : who(j.agents);
  const subs = Object.entries(j.subjobs || {});
  const subHtml = subs.length ? subs.map(([sid, s]) => {
    s = s || {};
    const todos = (s.todos || s.tasks || []);
    const todoHtml = Array.isArray(todos) && todos.length
      ? `<div class="threadsub">` + todos.map(t => `<div>· ${esc(String((t && (t.label || t.title)) || t || ""))}` +
          (t && t.status ? ` <i>${esc(String(t.status))}</i>` : "") + `</div>`).join("") + `</div>` : "";
    const mark = String(sid) === String(wantSub) ? " style=\"border-left-color:var(--acc2)\"" : "";
    // Worker-chat door: handoffs[].to is the worker session (record_handoff receipt).
    const _wto = ((((s.handoffs || []).filter(h => h && h.to).pop()) || {}).to) || s.session || "";
    const openBtn = _wto
      ? ` <button class="ghost subopen" data-open="${esc(String(_wto))}">⇢ worker chat</button>` : "";
    return `<div class="threadcard"${mark}><b>${esc(sid)}</b> · ${esc(String(s.status || "?"))}` + openBtn +
      (s.agent ? ` · agent ${esc(who(s.agent))}` : "") +
      (s.assignment ? `<div class="remaining">tasked: ${esc(String(s.assignment).slice(0, 600))}</div>` : "") +
      (s.result ? `<div>${esc(String(s.result).slice(0, 1200))}</div>` : "") +
      (s.error ? `<div style="color:var(--err)">${esc(String(s.error).slice(0, 600))}</div>` : "") +
      todoHtml +
      (s.started ? `<div class="remaining">start ${esc(String(s.started))} · end ${esc(String(s.ended || "—"))}</div>` : "") +
      `</div>`;
  }).join("") : `<div class="remaining">no subjobs recorded</div>`;
  const comments = (j.comments || []).map(c => `<div class="threadrow">${esc(who((c && (c.by || c.agent)) || c))} — ${esc(String((c && (c.text || c.body)) || ""))}</div>`).join("");
  const products = (j.products || j.outputs || []).map(p => `<div class="threadrow">${esc(who(p))}</div>`).join("");
  // JAG-669 (measured, CDP: `TypeError: (j.deps || []).join is not a function` at
  // :1110): the record's `deps` is LEGITIMATELY an OBJECT — the API contract is
  // {agent: [agents]} worker dependencies (orchestrate/jobs.py:877 keeps it a dict),
  // so `.join` on it explodes ONLY at click time, leaving the panel on 'loading…'.
  // ONE local formatter for the shape-polymorphic fields (deps, blocked_by, labels):
  // array -> "a, b", map -> "k←[v]", scalar -> as-is. The server payload is NOT
  // touched: the shape is correct and other consumers rely on it.
  const shape = (v) => {
    if (v === undefined || v === null || v === "") return "";
    if (Array.isArray(v)) return v.map(String).join(", ");
    if (typeof v === "object") return Object.entries(v)
      .map(([k, d]) => k + "\u2190[" + (Array.isArray(d) ? d.map(String).join(",") : String(d)) + "]")
      .join(", ");
    return String(v);
  };
  box.innerHTML =
    `<div class="threadhead"><b>job ${esc(parent)}</b> · ${esc(String(j.status || ""))}</div>` +
    row("aim", j.aim || j.goal) + row("coordinator", who(j.coordinator)) +
    row("workers", workers) + row("created", j.created) + row("ended", j.ended) +
    row("deps", shape(j.deps)) + row("blocked_by", shape(j.blocked_by)) +
    row("labels", shape(j.labels)) + row("priority", j.priority) +
    row("cost", j.cost) + row("error", j.error) +
    `<div class="threadbody">` + subHtml + comments + products + `</div>` +
    `<div class="graphrow"><button class="ghost" id="jobGoControl">⇢ open ${esc(wantSub || parent)} in Control Jobs</button></div>`;
  const go = $("jobGoControl");
  if (go) go.onclick = () => _showJobInControl(wantSub || parent);
  // Worker-chat door wiring: every .subopen rides the ONE cross-chat door.
  box.querySelectorAll(".subopen").forEach(b => {
    b.onclick = (e) => { e.stopPropagation(); _openSessionAt(b.dataset.open); };
  });
}
/* 2026-12-10 (operator: "on mouse above show the whole job text and metadata,
   assignments etcetera"): ONE delegated hover for every `.jt-job` chip on the
   page — transcript, tool cards, rail, terminal, plan rows. The first hover
   fetches the SAME GET /api/jobs/<id> the thread renders and caches a compact
   multi-line summary as the chip's title; later hovers cost nothing. A failed
   fetch keeps the static title instead of flashing an error. */
const _jobTipCache = new Map(), _jobTipFlight = new Set();
function _jobTipText(full, j) {
  const cut = (s, n) => { s = String(s == null ? "" : s).replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  const who = (x) => (x && typeof x === "object") ? String(x.name || x.id || "") : String(x == null ? "" : x);
  const dot = full.indexOf(".");
  const parent = dot < 0 ? full : full.slice(0, dot);
  const lines = [parent + " · " + String(j.status || "?")];
  if (j.aim || j.goal) lines.push("aim: " + cut(j.aim || j.goal, 140));
  const workers = Array.isArray(j.agents) ? j.agents.map(who).filter(Boolean) : [];
  lines.push("coordinator: " + (who(j.coordinator) || "—") + " · workers: " + (workers.join(", ") || "—"));
  const subs = j.subjobs || {};
  if (dot >= 0) {
    const key = Object.keys(subs).find(k => k === full || String(k).endsWith(full)) || null;
    const s = key ? subs[key] : null;
    if (s) {
      lines.push(full + " · " + String(s.status || "?") + (s.agent ? " · " + who(s.agent) : ""));
      if (s.assignment) lines.push("tasked: " + cut(s.assignment, 160));
      if (s.result) lines.push("result: " + cut(s.result, 160));
      if (s.error) lines.push("error: " + cut(s.error, 120));
    } else lines.push(full + " · subjob not recorded (parent " + parent + " has " + Object.keys(subs).length + ")");
  } else {
    lines.push(Object.keys(subs).length + " subjob(s): " +
      Object.entries(subs).slice(0, 4).map(([k, s]) => k + "=" + String((s && s.status) || "?")).join(", "));
  }
  if (j.created || j.ended) lines.push("created: " + (j.created || "—") + " · ended: " + (j.ended || "—"));
  return lines.join("\n");
}
async function _fillJobTip(el) {
  const full = _fullJ(el.dataset.job);
  if (_jobTipCache.has(full)) { el.title = _jobTipCache.get(full); el.dataset.jtip = "1"; return; }
  if (_jobTipFlight.has(full)) return;
  _jobTipFlight.add(full);
  try {
    const parent = full.split(".")[0];
    const j = await api("GET", "/api/jobs/" + encodeURIComponent(parent));
    if (j && !j.error && j.ok !== false) {
      const text = _jobTipText(full, j);
      _jobTipCache.set(full, text);
      if (el.isConnected) { el.title = text; el.dataset.jtip = "1"; }
    }
  } catch (_) { /* keep the static title */ }
  _jobTipFlight.delete(full);
}
if (typeof window !== "undefined" && !window.__jobTipDelegated) {
  window.__jobTipDelegated = true;
  const _jobTipHover = (e) => {
    const t = e.target && e.target.closest ? e.target.closest(".jt-job") : null;
    if (t && t.dataset && t.dataset.job && !t.dataset.jtip) _fillJobTip(t);
  };
  document.addEventListener("mouseover", _jobTipHover);
  document.addEventListener("focusin", _jobTipHover);
}
/* Kept for the todo-row bridge: `_wireJobChips` no longer uses it, but the RH plan
   tree keeps a one-shot view reachable from a TODO row (no todo argument here). */
async function _showJobDetail(jid, n) {
  n = n || {};
  const box = $("taskDetail");
  const full = _fullJ(jid);
  const dot = full.indexOf(".");
  const parent = dot < 0 ? full : full.slice(0, dot);
  const sub = dot < 0 ? null : full;
  let j = null;
  try { j = await api("GET", "/api/jobs/" + encodeURIComponent(parent)); } catch (e) { j = { error: String(e) }; }
  if (!j || j.error || j.ok === false) {
    box.innerHTML = `<div style="color:var(--err)">job ${esc(parent)} — ` +
      esc((j && (j.error || j.message)) || "not found (deleted? registry holds the live jobs)") +
      `</div><div class="remaining">from todo ${esc(_todoid(n))} · ${esc(n.id || "")}</div>`;
    return;
  }
  const team = (j.agents || []).join(", ");
  let subHtml = "";
  if (sub) {
    const s = (((j.subjobs || {})[sub]) ||
               ((j.subjobs || {})["J" + sub.replace(/^[jJ]/, "")])) || null;
    subHtml = s
      ? `<div style="margin:4px 0 4px 8px;padding-left:8px;border-left:2px solid var(--info)"><b>subjob ${esc(sub)}</b> · ${esc(s.status || "")} · agent ${esc(s.agent || "?")}` +
        (s.assignment ? `<div style="margin-top:2px">tasked: ${esc(String(s.assignment).slice(0, 300))}</div>` : "") +
        (s.result ? `<div class="remaining" style="margin-top:2px">result: ${esc(String(s.result).slice(0, 400))}</div>` : "") +
        (s.error ? `<div style="color:var(--err);margin-top:2px">${esc(String(s.error).slice(0, 400))}</div>` : "") +
        `</div>`
      : `<div class="remaining">subjob ${esc(sub)} not on this job (finished? re-run moved on?) — parent below.</div>`;
  }
  box.innerHTML =
    `<div style="color:var(--txt)"><b>job ${esc(parent)}</b> · ${esc(j.status || "")}` +
    (j.coordinator ? ` · coordinator ${esc(j.coordinator)}` : "") + `</div>` +
    `<div style="margin:4px 0">${esc(j.aim || j.goal || "(no aim text)")}</div>` +
    subHtml +
    (team ? `<div class="remaining">team: ${esc(team)}</div>` : "") +
    `<div class="remaining">seen from todo ${esc(_todoid(n))} · ${esc(n.id || "")}</div>` +
    `<div class="graphrow"><button class="ghost" id="jobGoControl">⇢ open ${esc(sub || parent)} in Control Jobs</button>` +
    `<button class="ghost" id="jobBackTodo">← back to todo</button></div>`;
  $("jobGoControl").onclick = () => _showJobInControl(sub || parent);
  $("jobBackTodo").onclick = () => showNodeDetail(n);
}
/* 2026-11-16 (operator): "clicking on jobs and subjobs in the webui shall cause the
   relevant agents to activate in the AGENTS panel, the session synced, and the org
   aligned". A job is an object with an agent: resolve the subjob's own agent first,
   then the job's coordinator, and make it the ACTIVE object — the rail selection is
   the one state every hosted panel follows (agents rings it, org chart aligns, map
   focuses), so this is a sync, not a second highlight.
   Returns the session id (or null) so the caller can report it. */
async function _jobFocusSession(jid) {
  const full = _fullJ(jid);
  const parent = full.split(".")[0];
  let j = null;
  try { j = await api("GET", "/api/jobs/" + encodeURIComponent(parent)); } catch (e) { return null; }
  if (!j || j.error || j.ok === false) return null;
  const subKey = full.indexOf(".") >= 0
    ? (full in (j.subjobs || {}) ? full : ("J" + full.replace(/^[jJ]/, ""))) : "";
  const sub = (subKey && (j.subjobs || {})[subKey]) || {};
  const candidates = [sub.agent, j.coordinator]
    .concat(j.agents || []).filter(Boolean);
  let sid = null;
  for (const c of candidates) {
    const label = String(c);
    sid = _sessOfAgentLabel(label);
    if (sid) break;
    if (_sessTitle[label] || (_sessList || []).some(x => x.id === label)) { sid = label; break; }
  }
  if (!sid) return null;
  if (sid !== sessionId) {
    const s = (_sessList || []).find(x => x.id === sid) || { id: sid };
    try { selectSession(s); } catch (e) {}
  }
  return sid;
}
/* b45a709c376e: open the Sessions page's Jobs panel and hand it the job (or
   subjob) id — the deck expands + rings that row. The same click also activates the
   agent behind the job, so every panel agrees on the selected object. */
async function _showJobInControl(jid) {
  const full = _fullJ(jid);
  try { await _jobFocusSession(full); } catch (e) {}
  _ensureDeckPanel("jobs");
  /* 2026-12-12 (operator: "it flickers before stabilizing"): the old code posted the
     SAME focus message 10× at 350ms, with no readiness check. Each delivery ran
     `focusJob` -> render + `_loadDetail` + a smooth scroll on the row and the panel,
     so the window visibly jumped for ~3.5s (measured: 10 focus calls, 10 detail GETs,
     24 renders). ONE message, delivered once the frame has booted, is the whole job;
     the deck's own 5s poll keeps the row current afterwards. */
  _dpPostReady([{ type: "longrun-focus-job", id: full }]);
}
/* 2026-12-13 (operator: *"no interactive hyperlink on jobs and AGENTS … the menu …
   put ALL the relations, also the constellation pane"*): the ONE right-click MENU
   for a JOB or an AGENT id, opened by the document capture-net in `01-core` — so it
   works wherever the chip is painted, including inside a tool `<pre>` where the SPA
   object dispatcher deliberately bails. It carries the Control deck's `gatherMenu`
   vocabulary ("Open in Sessions", "Show in Agents/Org", "Show in Constellation")
   PLUS the SPA jumps, and it walks the job's OWN relations (its coordinator and its
   workers) so "which sessions did this call?" is one hover away. */
const _refLabel = (x) => (x && typeof x === "object")
  ? String(x.name || x.id || "") : String(x == null ? "" : x);
async function _refMenu(ev, kind, id) {
  const x = ev.clientX, y = ev.clientY;
  const items = [];
  if (kind === "agent") {
    const sid = _sessOfAgentLabel(id);
    if (sid) items.push({ ic: "\u2197", label: "Open " + id + "'s chat", act: () => selectSession({ id: sid }) });
    if (sid) items.push({ ic: "\u25c6", label: "Show in Agents", act: () => { _ensureDeckPanel("agents"); _dpPostReady([{ type: "longrun-focus-agent", session: sid, force: true }]); } });
    if (sid) items.push({ ic: "\u2b22", label: "Show in the Org chart", act: () => _showAgentInOrganigram(sid) });
    if (sid) items.push({ ic: "\u25c9", label: "Show in Constellation", act: () => { _ensureDeckPanel("const"); _dpPostReady([{ type: "longrun-show-panel", panel: "const" }, { type: "longrun-focus-agent", session: sid, force: true }]); } });
    items.push({ ic: "\u29c9", label: "Copy the id " + id, act: () => _pvCopy(String(id)) });
  } else {
    const full = _fullJ(id);
    items.push({ ic: "\u2263", label: "Open the job thread", act: () => _showJobThread(full) });
    items.push({ ic: "\u25a6", label: "Open in Control \u25b8 Jobs", act: () => _showJobInControl(full) });
    let rec = null;
    try { rec = await api("GET", "/api/jobs/" + encodeURIComponent(full)); } catch (e) { rec = null; }
    if (rec && !rec.error) {
      const csid = rec.coordinator ? _sessOfAgentLabel(_refLabel(rec.coordinator)) : null;
      if (csid) items.push({ ic: "\u2197", label: "Open the coordinator's chat (" + _refLabel(rec.coordinator) + ")", act: () => selectSession({ id: csid }) });
      const workers = Array.isArray(rec.agents) ? rec.agents : (Array.isArray(rec.workers) ? rec.workers : []);
      workers.slice(0, 6).forEach(w => {
        const wsid = _sessOfAgentLabel(_refLabel(w));
        if (wsid) items.push({ ic: "\u2197", label: "Open worker " + _refLabel(w) + "'s chat", act: () => selectSession({ id: wsid }) });
      });
    }
    items.push({ ic: "\u29c9", label: "Copy the id " + full, act: () => _pvCopy(full) });
  }
  _openCtx(x, y, (kind === "agent" ? "agent " : "job ") + id, items);
}
/* LEFT DOUBLE-CLICK on an agent chip: open that agent's chat (the deck's own agent
   gesture). The label may be `A121`, a name, or a session id — `_sessOfAgentLabel`
   resolves all three. */
function _openAgentRef(ref) {
  const sid = _sessOfAgentLabel(ref);
  if (!sid) { toast("no chat session for agent " + ref); return; }
  selectSession({ id: sid });
}
async function graphNodeAction(id, a) {
  let body = { id };
  if (a === "cancel") { body.action = "cancel"; }
  else if (a === "done") {
    const ev = await uiAsk({
      title: "Evidence for " + id,
      hint: "What proves this step is done? A command plus its output plus the number you checked.",
      value: "cmd=... output=... exit=0", okLabel: "mark done" });
    if (ev === null || !String(ev).trim()) return;
    body.action = "update"; body.status = "done"; body.evidence = String(ev);
  } else if (a === "superseded") {
    // bba0f231393d: the step is being ABANDONED, so the why is the payload — the server
    // refuses a reasonless (or "still open") supersede. `cancel` is the silent
    // close; keeping them apart is what makes the lifecycle readable.
    const why = await uiAsk({
      title: "Why is " + id + " no longer needed?",
      hint: "Required — a superseded step carries its reason.", okLabel: "supersede" });
    if (why === null) return;                       // cancelled the dialog
    if (!String(why).trim()) {
      who("ai", "a superseded step needs a why — use cancel to close it without one");
      return;
    }
    body.action = "update"; body.status = "superseded"; body.reason = String(why).trim();
  } else if (a === "blocked") {
    const why = await uiAsk({
      title: "What is blocking " + id + "?",
      hint: "Optional — the reason travels with the step.", okLabel: "block" });
    if (why === null) return;
    body.action = "update"; body.status = "blocked";
    if (String(why).trim()) body.reason = String(why).trim();
  } else if (a === "carry") {
    // 551a31620401: re-tag the step as CURRENT work (id and evidence untouched); the
    // panel re-render moves it out of the OLD PLAN group.
    body.action = "carry";
  } else { body.action = "update"; body.status = a; }
  const rid = listRunId();
  if (!rid) { who("ai", "no task list to update"); return; }
  const r = await api("POST", "/api/runs/" + rid + "/graph/nodes", body);
  if (r && r.error) { who("ai", "⚠ graph: " + r.error); return; }
  if (r && r.id) applyGraphEvent({ run: rid, node: r });
}
async function addTask() {
  const v = $("planInp").value.trim(); if (!v) return;
  // JAG-215: a chat session's graph is keyed by the SESSION id; when no run graph
  // exists yet, create it on the session. (The old fallback wrote to the dead
  // legacy /api/tasks board, so the "+" looked broken on a fresh session.)
  const rid = listRunId() || sessionId;
  if (!rid) { who("ai", "no session selected"); return; }
  $("planInp").value = ""; _growPlan();
  const r = await api("POST", "/api/runs/" + encodeURIComponent(rid) + "/graph/nodes", { action: "add", label: v });
  if (r && r.error) { who("ai", "⚠ graph: " + r.error); return; }
  if (!curRunId) setRun(rid);
  loadPlan();
  if (r && r.id) applyGraphEvent({ run: rid, node: r, session: sessionId });
}
async function replanGraph() {
  const rid = listRunId();
  if (!rid) { who("ai", "no run graph to re-plan yet"); return; }
  const note = await uiAsk({
    title: "Re-plan", hint: "What changed / what is still missing?",
    multiline: true, rows: 3, okLabel: "re-plan" });
  if (note === null) return;                       // cancelled
  const r = await api("POST", "/api/runs/" + rid + "/graph/nodes", { action: "replan", note: String(note) || "" });
  if (r && r.error) { who("ai", "⚠ replan: " + r.error); return; }
  const add = r.added || [], labels = r.added_labels || [];
  // JAG-274: the announcement comes FIRST (chronological, forced top-level), then the
  // new steps are drawn BELOW it — never the replan buried under the list it produced.
  _setActiveNodeId(null); _setActiveScope(null);
  who("ai", "↻ re-plan: +" + add.length + " node" + (add.length === 1 ? "" : "s") +
      (labels.length ? " — " + labels.join("; ") : ""));
  await loadGraph();
  _setActiveNodeId(null); _setActiveScope(null);
  add.forEach(id => { const n = _nodeById(id); if (n) chatNodeAdd(n); });
  _updateNowBar(); scroll();
}
/* 2026-11-24 (operator): ONE guard for every `/` UI command. It resolves the session
   the command was TYPED in (`send()` captures it) and refuses when the screen has moved
   on: a command must never act on a session the operator is not looking at. Returns the
   target id, or "" after saying why. */
function _commandTarget(sid, label) {
  const S = sid || sessionId;
  if (!S) { toast("no session selected", "warn"); return ""; }
  if (S !== sessionId) {
    toast("/" + label + " cancelled — the active session changed", "warn");
    return "";
  }
  return S;
}
/* JAG-125: the user can reset the persistent plan and the current run graph. */
async function clearSession() {
  if (!sessionId) return;
  if (!(await confirmDelete('clear this session?'))) return;
  await api('POST', '/api/sessions/' + encodeURIComponent(sessionId) + '/clear', {});
  document.getElementById('log').innerHTML = '';
  try { _resetChatTree(); } catch (e) {}
  try { loadHistory(); loadPlan(); loadGraph(); } catch (e) {}
}
async function resetPlan() {
  if (!sessionId) { who("ai", "no session selected"); return; }
  if (!(await confirmDelete("reset this session's plan (clear all steps)?"))) return;
  await api("POST", "/api/sessions/" + encodeURIComponent(sessionId) + "/graph/reset", {});
  who("ai", "↺ plan reset");
  loadPlan(); loadGraph();
}
/* 11470fa4b9b7: `reset graph` and `reset list` both ended in taskgraph.reset() on the SAME
   key — a chat run id IS its session id — so the panel offered two destructive
   buttons for one store. One control: resetPlan(). */

// M3: module exports
export { PLAN_MARK, PLAN_WHY, _planTitle, loadPlan, dedupePlan, planGoal, goalRec, _goalVerdictOpen, goalVisible, goalVerdictOk, goalForget, renderGoal, renderGoalVerdict, goalVerdictToggle, goalVerdictClose, loadGoal, _docState, _docPendingCard, _renderDocCard, _docFailCard, DOC_WAIT_MS, _runDocCommand, _docBarForget, loadDocBar, docOpen, docApprove, docImplement, docReject, docUnlock, goalAct, goalToggle, _gbPlaceDropup, goalMenuToggle, goalMenuClose, goalVerify, goalEdit, goalEditCancel, goalEditSave, goalDelete, curRunId, graph, graphFresh, listRunId, countNodes, planSummary, setRun, loadGraph, _applyChatGraphEvent, _applyGraphPanelEvent, applyGraphEvent, planNodes, renderTaskList, _taskGo, renderGraph, dropPlan, dropAllOldPlans, _closeTodoCtx, _todoCtx, _lastPlanNode, _planRing, _showInConstellation, _showAgentInOrganigram, showConstellation, _focusPlanNode, showNodeDetail, _showJobDetail, _showJobThread, _jobFocusSession, _showJobInControl, _refMenu, _openAgentRef, graphNodeAction, addTask, replanGraph, _commandTarget, clearSession, resetPlan, _setGoalVerdictOpen, setCurRunId, setGraph};

// M3: registry for 01-core (leaf module)
Object.defineProperty(R, "_showJobDetail", { get: () => _showJobDetail });
Object.defineProperty(R, "_showJobThread", { get: () => _showJobThread });
Object.defineProperty(R, "_refMenu", { get: () => _refMenu });
Object.defineProperty(R, "_openAgentRef", { get: () => _openAgentRef });

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setGoalVerdictOpen(v) { _goalVerdictOpen = v; return v; }
function setCurRunId(v) { curRunId = v; return v; }
function setGraph(v) { graph = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { addTask, clearSession, docApprove, docImplement, docOpen, docReject, docUnlock, goalDelete, goalEdit, goalEditCancel, goalEditSave, goalMenuToggle, goalToggle, goalVerdictClose, goalVerdictOk, goalVerdictToggle, goalVerify, planGoal, replanGraph, resetPlan, showConstellation });
