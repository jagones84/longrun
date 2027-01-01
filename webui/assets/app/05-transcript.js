/* 2026-11-11 (operator: "i messaggi non appaiono nella sessione, l'agente li vede
   ma io no"): the bubble for a message THIS tab sent was painted by `send()`
   alone, and the turn's OWN stream never carries `chat.user` (the server
   generator publishes it to the feed only). So a transcript repaint that fetched
   its snapshot BEFORE the server appended the message wiped the bubble and left
   the operator's own words missing from a chat the agent was answering. These
   entries are the messages this tab sent and whose bubble must survive any
   repaint; `loadHistory` re-appends the ones the snapshot does not contain. */

// M3: cross-module imports
import { $, _nodeIds, _wireJobChips, curAns, sessionId } from './01-core.js';
import { _activeNodeId, _activeScope, _chatNodes, _chatData, _chatSections, _turnGroupKids, _turnGroup, _turnN, _logAppend, _seqPaint, _nowLast, _sysInjectEl, _updateNowBar, _setChatNodes, _setChatData, _setChatSections, _setActiveScope, _setActiveNodeId, _setSysInjectEl, _setTurnGroup, _setTurnN, _setTurnNBase, _setNowLast} from './02-chat-todos.js';
import { OPERATOR_SRC, _stampWho, buildDotRail, itemCopyBtn, scroll, who } from './03-pwa.js';
import { TOOL_SVG, _attachSources, _citeIndex, _turnCards, _turnCounts, _turnElapsed, _turnEnd, _turnTimer, _turnClockHold, ensureThink, _proseFold, _draftClear, _draftSaveSoon, _setTurnHeadEl, _setTurnT0, _setTurnElapsed, _setTurnCounts, _setTurnCards, _setCiteIndex, _setTurnTimer} from './04-toolcards.js';
import { toast } from './06-composer.js';
import { _openAttachment, api, send } from './08-slash-send.js';
import { loadHistory } from './10-session-actions.js';
import { _renderPendingCtxItems } from './11-context-costs.js';
import { graph } from './13-plan-goal.js';
import { stopLabel } from './14-models-approvals.js';
import { refreshSendBtn, turnSSE, _renderGoalVerdict } from './15-feed.js';
import { _csIsOpen, _csPaint, _csReturn } from './18-inspector.js';
import { esc } from './19-knowledge-docs.js';
import { _attr } from './20-git.js';
import { _carryPreviewRequest, _inlineImages, _isImage, _previewRequested, renderAnswerBubble } from './21-diff-markdown.js';

let _pendingUser = [];   // [{sid, text, ts, id}] newest last
let _pendingSeq = 0;
function _pendingUserAdd(sid, text, ts) {
  text = String(text || "").trim();
  if (!text) return null;
  const id = "p" + (++_pendingSeq) + "-" + Date.now().toString(36);
  _pendingUser.push({ sid: sid || null, text: text, ts: ts || (Date.now() / 1000), id: id });
  if (_pendingUser.length > 8) _pendingUser.shift();   // bounded: the last turns only
  return id;
}
/* 2026-12-29: a send the server REFUSED must not leave its optimistic entry
   behind — `_reconcilePendingUser` would re-paint it on every history load
   (operator screenshot: a YOU bubble for a message that reached nobody). */
function _pendingDrop(sid, text, id) {
  // Finding 9: prefer stable pending id captured at add-time; text re-derived
  // from _splitAttBlock may differ from stored text.
  if (id) {
    const j = _pendingUser.findIndex(p => p.id === id);
    if (j >= 0) _pendingUser.splice(j, 1);
    return;
  }
  // Finding 6: only most recent matching entry for EXACT sid; falsy sid wipes nothing.
  const t = String(text || "").trim();
  if (!t || !sid) return;
  for (let i = _pendingUser.length - 1; i >= 0; i--) {
    const p = _pendingUser[i];
    if (p.sid === sid && String(p.text || "").trim() === t) { _pendingUser.splice(i, 1); return; }
  }
}
function _userBubblesText() {
  return [...document.querySelectorAll("#log .msg.user .bubble")]
    .map(b => (b.textContent || ""));
}
/* True when the transcript on screen already shows this text (a user bubble
   CONTAINS it — a steer renders "🎯 steer: <text>", never the bare text). */
function _userBubblePresent(text) {
  const t = String(text || "").trim();
  if (!t) return true;
  const bubs = _userBubblesText();
  return bubs.some(b => b.indexOf(t) >= 0);
}
function _reconcilePendingUser(sid) {
  if (!sid) return;
  const _now = Date.now() / 1000;
  for (let i = _pendingUser.length - 1; i >= 0; i--) {
    const p = _pendingUser[i];
    // 2026-12-29 (operator screenshot: a queued message was reproduced EVERY
    // TURN, each repaint opening a new TURN group): a pending entry that the
    // server never accepted was re-painted on every history load — forever.
    // A pending snapshot is a bridge for a send that is still in flight: it
    // expires with age and is painted AT MOST ONCE.
    if ((_now - (p.ts || 0)) > 120) { _pendingUser.splice(i, 1); continue; }
    if (!p.sid && (_now - (p.ts || 0)) > 120) { _pendingUser.splice(i, 1); continue; }
    if (p.sid && p.sid !== sid) continue;
    // Finding 7: do NOT splice a painted entry on first reconcile — the
    // bubble would vanish until the server persists the message. Keep the
    // entry until expiry (120s above); if a repaint dropped the bubble
    // before the server snapshot includes it, paint it again.
    if (_userBubblePresent(p.text)) continue;
    // 2026-01-01: the pending snapshot IS a message this tab (the operator) sent.
    if (p._painted) { who("user", p.text, p.ts, OPERATOR_SRC); continue; }
    p.sid = sid;
    p._painted = true;
    who("user", p.text, p.ts, OPERATOR_SRC);   // the painted snapshot predates the send: keep it
  }
}
/* 2026-11-15 (operator: "after a work of the session i need to know how much time
   that turn took … i don't like things that appear and disappear from the chat
   history"): the summary is a line UNDER the assistant answer, rebuilt from the
   message's own meta (`duration_s`/`iterations`/`steps`/`tokens`, written by
   `append_message`) — the same fields `chat.final` carries live. One shape for the
   live turn and the reloaded transcript, so it can never vanish. */
function _turnDurLabel(s) {
  const n = Number(s);
  if (!isFinite(n) || n < 0) return "";
  if (n < 60) return n.toFixed(1) + "s";
  const m = Math.floor(n / 60), r = Math.round(n - m * 60);
  return m + "m " + (r < 10 ? "0" : "") + r + "s";
}
function _turnTokLabel(n) {
  const v = Number(n);
  if (!isFinite(v) || v <= 0) return "";
  if (v >= 1000000) return (v / 1000000).toFixed(2) + "M";
  if (v >= 1000) return (v / 1000).toFixed(v >= 10000 ? 0 : 1) + "k";
  return String(Math.round(v));
}
function _turnFoot(el, m) {
  if (!el || !el.appendChild) return;
  m = m || {};
  // The persisted message nests the turn stats under `meta`; the live events carry
  // them at the top level. Read BOTH, so a reload and the live turn agree.
  const meta = (m.meta && typeof m.meta === "object") ? m.meta : {};
  const dur = (m.duration_s != null) ? m.duration_s : meta.duration_s;
  const stop = m.stop_reason || meta.stop_reason;
  const iters = (m.iterations != null) ? m.iterations : meta.iterations;
  const steps = (m.steps != null) ? m.steps : meta.steps;
  const toks = (m.tokens != null) ? m.tokens : meta.tokens;
  // 2026-12-13 (operator: "the goal verified disappears changing session and returning
  // … shall remain, also colored green"): the goal verdict rides THIS footer, and it is
  // PERSISTED on the message meta (`httpapi._stamp_goal_verdict`), so a session switch
  // or a reload rebuilds it exactly as the live turn showed it — green when verified.
  const gv = m.goal_verdict || meta.goal_verdict;
  if (dur == null && !gv) return;
  const bits = [];
  // The stop line ("✓ work complete", "⏸ stopped with open steps", …) used to be a
  // `plan.stopped` bubble that vanished on reload; it is part of this summary now.
  const goalTurn = (m.goal_turn != null) ? m.goal_turn : meta.goal_turn;
  if (stop) bits.push(stopLabel(stop, goalTurn));
  if (dur != null) bits.push("turn took " + _turnDurLabel(dur));
  if (iters != null) bits.push(Number(iters) + (Number(iters) === 1 ? " round" : " rounds"));
  if (steps != null) bits.push(Number(steps) + (Number(steps) === 1 ? " step" : " steps"));
  const tok = _turnTokLabel(toks);
  if (tok) bits.push(tok + " tok");
  if (bits.length) {
    let f = el.querySelector(":scope > .turnfoot");
    if (!f) { f = document.createElement("div"); f.className = "turnfoot"; el.appendChild(f); }
    f.textContent = bits.join(" · ");
    f.title = "this turn: " + bits.join(" · ");
  }
  if (gv) _renderGoalVerdict(el, gv);
}
/* 2026-12-13 (operator: "il goal mi pare lo ha nella webui in location apposita anche
   quello andrebbe messo pure nella chat thread … espandibile come harness messages …
   o meglio come verifier message forse"): the goal's INDEPENDENT verdict belongs in
   the THREAD too, as an expandable harness-style row tagged `harness Verifier` —
   not only as the one-line `.goalverdict` inside the answer bubble. `el` is the turn's
   answer; the row lands right after it, outside the turn fold (it is a verdict ABOUT
   the turn, printed when the turn closes). `detail` carries the live event's
   `{objective, how, missing}`; on a reload only the persisted boolean survives, so
   the row degrades to the one-liner. */
function _goalVerdictRow(el, ok, detail) {
  if (!el || !el.parentNode) return null;
  // One verdict row per answer: the live event AND the reload both reach this
  // renderer for the same turn, so a second call must not stack a second row.
  const _next = el.nextElementSibling;
  if (_next && _next.classList && _next.classList.contains("verdictrow")) return null;
  const state = ok
    ? "goal verified — the independent check passed"
    : "goal NOT verified — the independent check did not pass";
  const lines = [];
  if (detail && detail.objective) lines.push("objective: " + detail.objective);
  if (detail && detail.how) lines.push(detail.how);
  const miss = (detail && detail.missing) || [];
  if (miss.length) lines.push("missing:\n" + miss.map(m => "  • " + m).join("\n"));
  if (!lines.length) {
    // 2026-12-16 (operator screenshot: the `harness Verifier` row opened onto a VOID
    // body): a verdict with NO detail has nothing to unfold, so the chevron and the
    // fold are a lie — render the SAME row as a plain line. A `<details>` whose body
    // can never fill is a menu that opens onto nothing.
    const flat = document.createElement("div");
    flat.className = "verdictrow vflat " + (ok ? "ok" : "warn");
    flat.innerHTML = '<span class="vtag">harness Verifier</span><span class="vstate"></span>';
    flat.querySelector(".vstate").textContent = state;
    flat.appendChild(itemCopyBtn(() => state, "copy this verdict"));
    el.parentNode.insertBefore(flat, el.nextSibling);
    return flat;
  }
  const det = document.createElement("details");
  det.className = "verdictrow " + (ok ? "ok" : "warn");
  det.innerHTML = '<summary><span class="vtag">harness Verifier</span><span class="vstate"></span></summary><pre class="vbody" hidden></pre>';
  det.querySelector(".vstate").textContent = state;
  det.querySelector("summary").appendChild(itemCopyBtn(() => state + "\n" + lines.join("\n"), "copy this verdict"));
  const body = det.querySelector(".vbody");
  body.textContent = lines.join("\n");
  body.hidden = false;
  det.open = false;
  el.parentNode.insertBefore(det, el.nextSibling);
  return det;
}
/* 2026-11-11 (operator: "in sessione devo vedere tutto quello che succede"): the
   answer deltas carry the MODEL's words; `chat.final` carries the reply the server
   STORED — the same text a reload shows. They differ when the harness synthesises
   the ending (goal incomplete, no answer, a JSON action replaced by a summary):
   the live chat used to keep the model's draft while the session held the verdict.
   One owner: replace the open answer's text in place; append a bubble only when
   this turn produced no answer at all; a HITL stop is skipped because its card
   (hitl.request) already carries the decision. */
function _applyFinalReply(d) {
  d = d || {};
  if (!d.session || d.session !== sessionId) return;
  if (d.hitl) return;
  const t = String(d.text || "");
  if (!t.trim()) return;
  // 2026-11-15: the frame also carries the turn summary — pin it to the answer.
  const _foot = el => { _attachSources(el, t); _turnFoot(el, d); _turnEnd(d.duration_s); };
  if (curAns) {
    const b = curAns.querySelector(".bubble");
    if (b) {
      _stampWho(curAns, d.ts || (Date.now() / 1000));
      // 2026-12-05 (operator: "l'ho vista per pochi secondi poi e' sparita"): the
      // STREAMED answer asked for the picture, but this frame carries the reply the
      // server STORED, and that text need not repeat the opt-in marker (the harness
      // may synthesise the ending, and a stored reply is not required to carry UI
      // syntax). Overwriting `dataset.raw` verbatim therefore dropped the request:
      // `_previewRequested` turned false and `_inlineImages` — which removes
      // `.chatimgs` on entry — took the picture back down, leaving the bare link.
      // The bubble already owns the request, so CARRY it onto the stored text: the
      // marker stays in `dataset.raw` (its source of truth) and never reaches the
      // screen, because the renderer builds the body from a stripped copy.
      b.dataset.raw = _carryPreviewRequest(b.dataset.raw, t);
      renderAnswerBubble(b); _foot(curAns); return;
    }
  }
  // The feed may echo a turn this tab already finalized: same text, no second bubble.
  // (`_foot` is not re-applied here: the call that drew the bubble already did it.)
  const last = [...document.querySelectorAll("#log .msg.ai .bubble")].pop();
  if (last && String(last.dataset.raw || "").trim() === t.trim()) return;
  _foot(who("ai", t, d.ts || null));
}
function _resetChatTree() { _setChatNodes({}); _setChatData(new Map()); _setChatSections({}); _setActiveScope(null); _setActiveNodeId(null); _setSysInjectEl(null); _setTurnGroup(null); _setTurnN(0); _setTurnNBase(0); _setNowLast(""); _turnClockHold(); _setTurnHeadEl(null); _setTurnT0(0); _setTurnElapsed(0); _setTurnCounts({}); _setTurnCards([]); _setCiteIndex({}); if (_turnTimer) { clearInterval(_turnTimer); _setTurnTimer(null); } _updateNowBar(); buildDotRail(); }
function _nodeDepth(id, d) {
  // JAG-170: depth from the GRAPH hierarchy, independent of draw order, so the
  // indentation stays aligned even when the parent has not been rendered yet.
  d = d || 0;
  if (d > 12) return d;
  const n = ((graph && graph.nodes) || []).find(x => x.id === id);
  if (n && n.parent && n.parent !== id) return _nodeDepth(n.parent, d + 1);
  return d;
}
/* 1ff7d486083f: a todo's justification, for EVERY status (not only superseded/cancelled).
   Same rule as threads._why(): the node's latest evidence text, else its close
   reason. Live events may carry a slim node, so fall back to the loaded graph. */
function _whyOf(node) {
  if (!node) return "";
  let n = node;
  const hasEv = (n.evidence || []).some(e => e && String(e.text || "").trim());
  if (!hasEv && graph) {
    const g = (graph.nodes || []).find(x => x.id === node.id);
    if (g) n = g;
  }
  const ev = (n.evidence || []).filter(e => e && String(e.text || "").trim());
  if (ev.length) return String(ev[ev.length - 1].text || "").trim();
  return String(n.reason || "").trim();
}
function _paintNode(node, det) {
  det = det || _chatNodes[node.id]; if (!det) return;
  // The transcript's OWN node data (id -> node), in chat order: what the Plan panel
  // and the compact strip fall back to when the session's stored graph is empty.
  _chatData.set(node.id, node);
  det.dataset.st = node.status || "todo";
  const st = det.querySelector(".st");
  if (st) { st.textContent = node.status || "todo"; st.className = "st " + (node.status || "todo"); }
  const idEl = det.querySelector(".tids");
  if (idEl) { idEl.innerHTML = _nodeIds(node); _wireJobChips(idEl, node); }
  const lb = det.querySelector(".tclabel"); if (lb) lb.textContent = node.label || "";
  // 1ff7d486083f: the justification is a full-width line UNDER the row for EVERY group,
  // done included — the old inline `.tcreason` showed it only for
  // superseded/cancelled and squeezed it beside the label.
  const why = _whyOf(node);
  let wy = det.querySelector(":scope > .tcwhy");
  if (why) {
    if (!wy) {
      wy = document.createElement("div"); wy.className = "tcwhy";
      det.insertBefore(wy, det.querySelector(":scope > .tc-kids"));
    }
    if (wy.textContent !== why) wy.textContent = why;
    wy.title = why;
  } else if (wy) { wy.remove(); }
}
function _mkSection(node) {
  const det = document.createElement("details");
  det.className = "tctree"; det.dataset.id = node.id;
  det.style.marginLeft = (_nodeDepth(node.id) * 14) + "px";
  det.innerHTML = '<summary><span class="tcmeta"><span class="st"></span><span class="tids"></span></span><span class="tclabel"></span></summary><button class="tc-rw" data-rw="' + _attr(node.id) + '" title="rewind to just before this todo — undo it and everything done after" aria-label="rewind to before this todo">⏮</button><div class="tc-kids"></div>';
  // 2026-12-14 (operator: remove EVERY todo grouping from the chat thread):
  // the section record is still registered (`_chatNodes`/`_chatSections` /
  // `_chatData`) so the Plan panel + compact strip can fall back to the chat's
  // todo data, but it is NEVER appended to the chat log — the chat is a
  // Turn.N + sequential-batch timeline, not a todo tree.
  (_chatSections[node.id] = _chatSections[node.id] || []).push(det);
  _chatNodes[node.id] = det;
  _paintNode(node, det);
  return det;
}
function chatNodeAdd(node) {
  if (!node || !node.id) return;
  if (_chatNodes[node.id]) { chatNodeUpdate(node); return; }
  const det = _mkSection(node);
  if (node.status === "doing") {
    // 2026-12-14: no chat wrapper anymore (see `_openSection`) — only the node
    // id is tracked, for the now-bar. Work routes by turn + sequence.
    det.open = true; _setActiveNodeId(node.id); _setActiveScope(null);
    _updateNowBar();
  }
  scroll();
}
function chatNodeUpdate(node) {
  if (!node || !node.id) return;
  if (!_chatNodes[node.id]) { chatNodeAdd(node); return; }
  const secs = _chatSections[node.id] || [];
  secs.forEach(det => _paintNode(node, det));
  if (node.status === "doing") {
    secs.forEach(d => { d.open = true; });
    _setActiveNodeId(node.id); _setActiveScope(null);
    // 2026-12-14: no chat wrapper anymore — the turn owns the work.
  } else if (node.status === "done" || node.status === "cancelled" || node.status === "superseded") {
    // Detached records: open/close no longer affects the chat. Keep the
    // empty-step close so the Plan-panel record state stays as it was.
    secs.forEach(d => {
      const kids = d.querySelector(".tc-kids");
      if (!kids || !kids.children.length) d.open = false;
    });
  }
  _updateNowBar();
  scroll();
}
/* JAG-465: repaint every already-rendered chat todo section from the LOADED graph.
   A section created before the graph arrived (or from a replayed feed event) used
   to keep an empty label/status forever — the "doing with no description" rows —
   and only a full page reload repaired it. This is a PAINT-ONLY pass: no
   open/close, no scrolling, so it can run after any graph load. */
function _repaintChatNodes() {
  if (!graph) return;
  const seen = new Set();
  (graph.nodes || []).forEach(n => {
    if (!n || !n.id || seen.has(n.id)) return;
    seen.add(n.id);
    (_chatSections[n.id] || []).forEach(det => _paintNode(n, det));
  });
}
/* 2026-11-05 (operator: "what i see in UI in the chat under harness label shall be
   EXACTLY what the LLM receives not else"): ONE chip == ONE message the provider
   got. `d.text` is the wire `content` verbatim (`[harness] …`) and `d.role` the
   wire role — the chip never summarises, never merges and never invents.
   `d.repeat` is NOT a message: the same bytes were already sent, so it becomes a
   counter on the message it repeats instead of a block of its own. */
const _HARNESS_SCOPE = {
  observation: "Observation", nudge: "Nudge", continue: "Continue",
  system: "System", inject: "Inject", "compacted history": "Compacted history",
  verifier: "Verifier"
};
function _harnessScope(k) {
  const s = String(k || "");
  return _HARNESS_SCOPE[s] || (s ? s.charAt(0).toUpperCase() + s.slice(1) : "Inject");
}
function harnessInject(d) {
  if (!d) return;
  const kind = d.inject_kind || "inject";
  const text = d.text || "";
  // 2026-11-10: a MODEL FALLBACK is not a message the model received — it says WHICH
  // model answered. Render it as a visible notice line, never as the `harness → LLM`
  // chip (that label promises the exact wire bytes). Same renderer for the live
  // event and the reloaded record, so the two can never disagree.
  // 2027-01-01: the VISION notice is the same kind of thing — it reports that the
  // operator's images could NOT reach this session's model as pixels (no surrogate
  // configured), or that they were delivered as machine captions. It is harness
  // observability about the turn, not a wire message, so it takes the same line.
  // 2027-01-01 (mandate B): so does the REASONING RETRY — a heavy attachment made
  // the model exhaust its envelope, and the harness asked it once more to think
  // less. The operator must SEE that, not infer it from a 300 s turn.
  // 2027-01-01 (mandate E): and so does the POST-RESTART RESUME — a turn the harness
  // put back on its feet looks exactly like a turn that restarted by itself.
  if (kind === "model-fallback" || kind === "vision" || kind === "reasoning-retry"
      || kind === "restart-resume") {
    const n = document.createElement("div");
    n.className = "hnote";
    n.setAttribute("role", "status");
    n.textContent = "⚠ " + text;
    n.appendChild(itemCopyBtn(() => "⚠ " + text, "copy this harness message"));
    _logAppend(n);
    scroll();
    return;
  }
  // 2027-01-01 (mandate Case 3): the PEER-WAIT notice. A session blocked on a
  // worker used to look identical to a DEAD one — the operator could not tell
  // "waiting for A44 (job J9) since 18:44" from "stopped". These two kinds are the
  // live, readable state of that wait, so they take the same notice line.
  if (kind === "peer-wait" || kind === "peer-wait-end") {
    const n = document.createElement("div");
    n.className = "hnote peerwait";
    n.setAttribute("role", "status");
    const mark = kind === "peer-wait" ? "\u23f3 " : "\u2713 ";
    n.textContent = mark + text;
    n.appendChild(itemCopyBtn(() => mark + text, "copy this harness message"));
    _logAppend(n);
    scroll();
    return;
  }
  // 2026-12-13 (operator: "why after final answers appear a sticking and blocking
  // harness Report.audit? what is that?"): the WORK-REPORT audit is NOT the goal
  // verifier — it checks the answer's OWN claims against the turn's tool record and
  // warns when the record does not establish one. Its note is a WARNING SENTENCE
  // about the text above, so it renders as a readable rail line, never as a collapsed
  // `harness Report.audit · user` chip nobody can identify. Same renderer live and on
  // reload (the note is persisted as an inject).
  if (kind === "report.audit") {
    const n = document.createElement("div");
    n.className = "hnote audit";
    n.setAttribute("role", "status");
    const _auditText = "\u26a0 report audit: " + text.replace(/^harness:\s*/i, "");
    n.textContent = _auditText;
    n.appendChild(itemCopyBtn(() => _auditText, "copy this harness message"));
    _logAppend(n);
    scroll();
    return;
  }
  // 2026-12-13 (operator: "il verifier message non lo vedo nell harness ci vuole un
  // tag verifier (tipo harness) o meglio harness Verifier"): the independent
  // post-turn verifier's verdict — the CONTINUE text it injected when it found the
  // turn INCOMPLETE — used to render as the generic collapsed `harness Verifier · user`
  // chip, born closed, so nobody could find it. Like the work-report audit above it
  // is a verdict SENTENCE, so it renders as the same readable rail line — visible
  // immediately, carrying its tag (the `[harness] ` wire prefix is dropped, like the
  // audit's — the operator reads the sentence, never the wire tag).
  if (kind === "verifier") {
    const body = text.replace(/^\[harness\]\s*/i, "");
    const n = document.createElement("div");
    n.className = "hnote verifier";
    n.setAttribute("role", "status");
    n.innerHTML = '<span class="vtag">harness Verifier</span> <span class="vtxt"></span>';
    n.querySelector(".vtxt").textContent = body;
    n.appendChild(itemCopyBtn(() => "harness Verifier " + body, "copy this harness message"));
    _logAppend(n);
    scroll();
    return;
  }
  if (d.repeat) {
    const prev = $("log") ? $("log").querySelectorAll(".hinj") : [];
    const last = prev.length ? prev[prev.length - 1] : null;
    const c = last && last.querySelector("summary .hsupp");
    if (c) {
      last.dataset.supp = String((+last.dataset.supp || 0) + 1);
      c.textContent = "· " + last.dataset.supp + " identical not re-sent";
    }
    return;
  }
  const det = document.createElement("details");
  det.className = "hinj";
  det.dataset.chipKind = kind;   // tags the chip's kind for the latest-only rule below
  det.dataset.k = kind + "\u0000" + text;
  det.innerHTML = '<summary><span class="tc-ic" aria-hidden="true">' + TOOL_SVG.inbox + '</span>' +
    'harness <span class="hrole"></span><span class="hsupp"></span></summary><pre class="hbody"></pre>';
  det.querySelector(".hrole").textContent =
    _harnessScope(kind) + " · " + (d.role || (kind === "system" || kind === "compacted history" ? "system" : "user"));
  det.querySelector(".hbody").textContent = text;   // verbatim wire content
  // 2026-12-28 (operator TURN.3): copy at the right end of the chip's summary row —
  // for the system-prompt chip this copies the FULL prompt from the fold body.
  det.querySelector("summary").appendChild(itemCopyBtn(() => det.querySelector(".hbody").textContent || "", "copy this harness message"));
  // 2026-12-23 (operator: "why two harness messages?"): the SYSTEM-prompt chip is
  // LATEST-ONLY, exactly like the persisted record (`publish_system_prompt` drops
  // every prior `system` inject). A new chip REPLACES the previous one, so the live
  // transcript shows the ONE current prompt — the same picture a reload rebuilds.
  // Without this the two chips ACCUMULATED: the prompt's `## Runtime (model and
  // provider)` line changes when the answering model does, a fresh `system` inject
  // fires, and the older chip stayed on screen — two identical-looking
  // `harness System · system` rows the operator reads as a duplicate.
  if (kind === "system") {
    const _prev = [...($("log") ? $("log").querySelectorAll('details.hinj[data-chip-kind="system"]') : [])];
    _prev.forEach(old => {
      const seq = old.closest("details.seqgroup");
      old.remove();
      // a batch emptied by the replace must not linger as an empty fold (same rule
      // `harnessDrop` applies below).
      if (seq && !seq.querySelector(".seq-kids").children.length) seq.remove();
      else if (seq) _seqPaint(seq);
    });
  }
  // JAG-431r7: render EVERY harness injection CHRONOLOGICALLY via _logAppend, so it
  // lands inside the current turn's group (Turn.N / task section) in stream order.
  _logAppend(det);
  if (kind === "system") _setSysInjectEl(det);
  scroll();
}
/* 2026-11-05: the harness DROPPED this message before the model call (mid-turn
   trim) — it was never received, so its chip is removed live. The persisted
   record is withdrawn server-side, so a reload agrees with the wire too. */
function harnessDrop(d) {
  if (!d || !d.text || !$("log")) return;
  const blocks = [...$("log").querySelectorAll(".hinj")];
  for (let i = blocks.length - 1; i >= 0; i--) {
    const b = blocks[i].querySelector(".hbody");
    if (b && b.textContent === d.text) {
      const seq = blocks[i].closest("details.seqgroup");
      blocks[i].remove();
      // A batch emptied by the drop must not linger as an empty fold.
      if (seq && !seq.querySelector(".seq-kids").children.length) seq.remove();
      else if (seq) _seqPaint(seq);
      scroll(); return;
    }
  }
}
/* JAG-170: a persisted chain-of-thought block (the reasoning that preceded a
   tool call) so the COTs BETWEEN tools survive a reload, exactly like live.
   2026-12-13 (operator: one thread style): the SAME `_proseFold` row as live
   and as a child's prose — returns the row so a caller can place it. */
function renderThink(text) {
  if (!text) return null;
  const d = document.createElement("div"); d.className = "msg ai think";
  d.appendChild(_proseFold("Thought", text));
  _logAppend(d); scroll();
  return d;
}
/* JAG-171: HUMAN IN THE LOOP — when the turn stops with open todos the harness
   does not end on prose: it asks the operator how to proceed (options + Other +
   an "additional info" field). The choice is sent as a NEW message that resumes
   the turn; the open task list is still there, so the loop continues. */
function hitlCard(d) {
  d = d || {};
  const card = document.createElement("div"); card.className = "msg ai";
  const open = (d.open || []).filter(Boolean).map(t => "• " + (t.label || t.id || "") + (t.id ? "  (" + t.id + ")" : "")).join("\n");
  // JAG-425 (#2): the two free-text fields carry a `name` (Chrome flagged the missing
  // one) and an aria-label — a placeholder alone is not an accessible name.
  card.innerHTML =
    '<div class="who">HUMAN IN THE LOOP</div><div class="bubble"><div class="hitl">' +
    '<div class="hitl-title">⏸ Stopped with ' + ((d.open || []).length) + ' open steps (' + esc(d.reason || "stop") + '). How should I proceed?</div>' +
    '<div class="hitl-q" hidden></div>' +
    '<div class="hitl-opts" hidden></div>' +
    '<pre class="hitl-open"></pre>' +
    '<div class="hitl-row">' +
      '<button class="ghost" data-a="continue">▶ Continue</button>' +
      '<button class="ghost" data-a="close">✓ Close one step</button>' +
      '<button class="ghost" data-a="replan">♻ Re-plan</button>' +
      '<button class="ghost" data-a="stop">⏹ Stop</button>' +
    '</div>' +
    '<input class="hitl-other" name="hitl-other" aria-label="Other: what should I do? (optional)" placeholder="Other: what should I do? (optional)">' +
    '<input class="hitl-note" name="hitl-note" aria-label="Additional info for the agent (optional)" placeholder="additional info for the agent (optional)">' +
    '<button class="hitl-send">send choice</button></div></div>';
  card.querySelector(".hitl-open").textContent = open;
  // 2026-11-11 (operator: "quando esce la finestra human in the loop la domanda fatta
  // scompare dalla chat history"): the QUESTION and the OPTIONS the agent proposed ARE
  // the decision. The card showed neither — and the synthesized "⏸ Your decision is
  // needed: …" reply is persisted, never streamed, so the live chat showed a generic
  // form over a decision the operator could not read (it appeared only after a reload).
  const _q = String(d.question || "").trim();
  if (_q) {
    const qe = card.querySelector(".hitl-q");
    qe.textContent = _q; qe.hidden = false;
  }
  // 2026-11-21 (operator): "additional info of human in the loop doesn't merge, [it]
  // queues another different message — make that choice panel correct". The panel used
  // to fire a SEPARATE message per click: an option button SENT, then "send choice"
  // SENT again, so a choice plus its extra info became TWO queued messages. Now it is
  // ONE decision — a proposed option and a quick action SELECT (one at a time),
  // "send choice" merges the choice + Other + additional info into a SINGLE message,
  // and the card LOCKS so it can never queue a second one.
  const ACT = {
    continue: "Continue: execute and close the open steps with concrete evidence.",
    close: "Close the next step as 'done' ONLY if you have the evidence (command run + output); otherwise tell me what is missing.",
    replan: "Re-plan the task list based on what is really needed and then continue.",
    stop: "Stop: that is enough for now. Summarize the state and what is still open in one line.",
  };
  const _otherEl = card.querySelector(".hitl-other");
  const _noteEl = card.querySelector(".hitl-note");
  let _choice = "";   // the SELECTED choice's text (a proposed option OR a quick action)
  const _paint = () => card.querySelectorAll(".hitl-opt, .hitl-act").forEach(x => {
    const on = x.dataset.val === _choice;
    x.classList.toggle("sel", on);
    x.setAttribute("aria-pressed", on ? "true" : "false");
  });
  const _select = (val) => { _choice = (_choice === val ? "" : val); _paint(); };
  // ONE message = the chosen option/action (an override typed in "Other" wins) + the note
  const _build = () => {
    const other = (_otherEl.value || "").trim();
    const note = (_noteEl.value || "").trim();
    let s = other || _choice;
    if (note) s += (s ? " — " : "") + "additional info: " + note;
    return s.trim();
  };
  const _opts = (d.options || []).map(o => String(o || "").trim()).filter(Boolean);
  if (_opts.length) {
    const ow = card.querySelector(".hitl-opts"); ow.hidden = false;
    _opts.forEach(o => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "ghost hitl-opt"; b.textContent = o;
      b.dataset.val = o;
      b.setAttribute("aria-label", "answer: " + o);
      b.setAttribute("aria-pressed", "false");
      b.onclick = () => _select(o);
      ow.appendChild(b);
    });
  }
  card.querySelectorAll(".hitl-row [data-a]").forEach(b => {
    const a = String(b.dataset.a || "");
    if (!ACT[a]) return;
    b.classList.add("hitl-act"); b.dataset.val = ACT[a];
    b.setAttribute("aria-pressed", "false");
    b.onclick = () => _select(ACT[a]);
  });
  card.querySelector(".hitl-send").onclick = () => {
    const t = _build();
    if (!t) { toast("pick an option, or type your own answer", "warn"); return; }
    send(t);
    // ONE decision per card — a second click can never queue another message.
    card.querySelectorAll("button, input").forEach(el => { el.disabled = true; });
    card.querySelector(".hitl").classList.add("answered");
    const ttl = card.querySelector(".hitl-title");
    if (ttl) ttl.textContent = "✔ answered — your choice was sent";
  };
  _logAppend(card); scroll();
}
// JAG-265: coalesce chain-of-thought deltas into ONE DOM write per animation
// frame. A fast reasoning model emits dozens of `chat.delta`/`agent.think` chunks
// per second; `textContent +=` on each forced a layout per chunk and the page
// LOOKED frozen while the server was healthy. Buffer the text and flush on rAF.
// RH-26 (2026-11-03): the live block keeps the WHOLE thought. It used to trim to
// the last 40000 chars, so a long monologue showed "…" and a body that started
// mid-sentence (the head was silently gone) while the persisted block was complete
// — one turn spelled two ways, and the operator could not read all of it.
let _thinkPending = "", _thinkRAF = 0;
function _writeThink() {
  if (!_thinkPending) return;
  const chunk = _thinkPending; _thinkPending = "";
  const el = ensureThink();
  el.textContent += chunk;
}
function flushThink() {
  if (_thinkRAF) { cancelAnimationFrame(_thinkRAF); _thinkRAF = 0; }
  _writeThink();
}
function pushThink(text) {
  _thinkPending += text;
  if (!_thinkRAF) _thinkRAF = requestAnimationFrame(() => { _thinkRAF = 0; _writeThink(); });
}

/* JAG-127b: queue / steer — messages typed while a turn is still running.
 * Default: they wait in a visible queue and are flushed one-by-one when the
 * turn ends. The "⇢" chip steers them into the RUNNING turn instead (injected
 * server-side at the next loop boundary — no second turn). */
let msgQueue = {};   // JAG-174: sessionId -> [{raw,text,atts}] waiting for THAT session
/* 2026-11-11 (operator: "i messaggi in queue devono essere accumulabili"): the
   queue used to live in this JS object only, so a reload, a tab switch or the
   phone lost every message still waiting — the operator had typed them and they
   were neither sent nor shown anywhere. The waiting list now belongs to the
   SESSION (one localStorage slot per session, the same mechanism the composer
   drafts already use), so it survives a reload and keeps accumulating. */
function _qKey(sid) { return "sf_queue:" + (sid || ""); }
function _q(sid) {
  const k = (sid === undefined ? sessionId : sid) || "";
  if (!msgQueue[k]) {
    let v = [];
    try { v = JSON.parse(localStorage.getItem(_qKey(k)) || "[]") || []; } catch (e) { v = []; }
    msgQueue[k] = Array.isArray(v) ? v : [];
  }
  return msgQueue[k];
}
function _qSave(sid) {
  const k = (sid === undefined ? sessionId : sid) || "";
  try {
    const v = msgQueue[k] || [];
    if (v.length) localStorage.setItem(_qKey(k), JSON.stringify(v));
    else localStorage.removeItem(_qKey(k));
  } catch (e) { /* quota / private mode: the in-memory queue still works */ }
}
function enqueueMsg(m) { _q().push(m); _qSave(); renderQueue(); }
/* W2 (orchestrator protocol): a steer is a BOUNDARY INJECTION, never an
   interrupt. It is POSTed as a typed `steer_redirect` to the RUNNING turn, which
   the server applies at the next step boundary — the step in flight is never
   killed. To an IDLE session the server starts a real turn with it. The message
   does NOT enter the client outbox: it is already delivered, so it must not also
   flush as a second turn. On a transport failure it falls back to the durable
   queue so the operator's words are never lost. Only the Stop control (■ / Esc)
   aborts a turn. */
function steerNow(m) {
  const it = _qNorm(m);
  api("POST", "/api/chat/steer",
      { session: sessionId, message: it.raw, kind: "steer_redirect" })
    .then(r => { if (r && r.error) enqueueMsg(it); })
    .catch(() => { enqueueMsg(it); });
  return it;
}
/* JAG-364: a queued message is now {raw,text,atts} — `raw` is what the model gets
   (the attachment block + the text), `text` is what the user typed, `atts` the
   attachment snapshot. A bare string (older code paths) is tolerated. */
function _qNorm(m) {
  if (m && typeof m === "object") return m;
  const s = String(m == null ? "" : m);
  return { raw: s, text: s, atts: [] };
}
/* JAG-364: a short marker for the attachments carried by a message, e.g.
   "🖼 1 image · 📄 2 files" — the queue chip must show WHAT is attached, not just
   the text (the user asked for parity with the composer). */
function _attMark(atts) {
  if (!atts || !atts.length) return null;
  let img = 0, file = 0, txt = 0;
  atts.forEach(a => {
    const v = (a && a.value) ? String(a.value) : "";
    const p = v.indexOf("file: ") === 0 ? v.slice(6).trim() : "";
    if (!p) txt++; else if (_isImage(p)) img++; else file++;
  });
  const parts = [];
  if (img) parts.push("🖼 " + img + (img > 1 ? " images" : " image"));
  if (file) parts.push("📄 " + file + (file > 1 ? " files" : " file"));
  if (txt) parts.push("📝 " + txt + (txt > 1 ? " texts" : " text"));
  if (!parts.length) return null;
  return { text: parts.join(" · "), title: atts.map(a => (a && a.label) || "").filter(Boolean).join("\n") };
}
function renderQueue() {
  const bar = $("queueBar"); if (!bar) return;
  const q = _q();
  // ROUND 180: the chips are the strip's queue panel, never a row of their own.
  if (!q.length && _csIsOpen("queue")) _csReturn();
  bar.innerHTML = "";
  bar.hidden = !(q.length && _csIsOpen("queue"));
  if (q.length && _csIsOpen("queue")) {
    const e = $("csBody") && $("csBody").querySelector(".cs-empty");
    if (e) e.remove();   // the borrowed chips replace the empty hint
  }
  refreshSendBtn();   // JAG-463: keep the queue dot on the composer button in sync
  q.forEach((m, i) => {
    const it = _qNorm(m);
    const chip = document.createElement("span"); chip.className = "qchip";
    const t = document.createElement("span"); t.textContent = (i + 1) + ". " + it.text; t.title = it.text;
    chip.appendChild(t);
    const mk = _attMark(it.atts);
    if (mk) {
      const a = document.createElement("span"); a.className = "qatt";
      a.textContent = mk.text; a.title = mk.title; chip.appendChild(a);
    }
    const ed = document.createElement("button"); ed.className = "ghost"; ed.textContent = "✎";
    ed.title = "edit this queued message — it returns to the message box (with its attachments), no second editor";
    ed.onclick = () => editQueued(i);
    const st = document.createElement("button"); st.className = "ghost"; st.textContent = "⇢";
    st.title = "steer into the running turn — applied at the next step, no interruption · Esc stops the turn";
    st.onclick = () => steerQueued(i);
    const x = document.createElement("button"); x.className = "ghost"; x.textContent = "×";
    x.title = "remove from queue";
    x.onclick = () => { q.splice(i, 1); _qSave(); renderQueue(); };
    chip.appendChild(ed); chip.appendChild(st); chip.appendChild(x); bar.appendChild(chip);
  });
  _csPaint();   // ROUND 180/181: the strip follows the queue (label + the count badge)
}
/* The ✎ of a queue chip: the message goes BACK into the composer instead of
   opening a second editor (that is what "editable like the goal" means here), and
   its attachment snapshot returns with it so the re-sent message still carries
   them. The item leaves the queue: it is now the message being written again. */
function editQueued(i) {
  const q = _q();
  if (i < 0 || i >= q.length) return renderQueue();
  const it = _qNorm(q.splice(i, 1)[0]);
  _qSave();
  renderQueue();
  const inp = $("inp");
  if (inp) {
    inp.value = it.text || "";
    if (inp.style) inp.style.height = "";
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    inp.focus();
  }
  if (it.atts && it.atts.length) {
    const have = new Set(_attachments.map(a => (a && a.value) || ""));
    it.atts.forEach(a => { if (a && !have.has(a.value || "")) { _attachments.push(a); have.add(a.value || ""); } });
    _renderAttach(); _renderPendingCtxItems();
  }
}
function steerQueued(i) {
  const q = _q(); const it = _qNorm(q.splice(i, 1)[0]);
  _qSave();
  if (!it.raw) return renderQueue();
  // JAG-431r4b: the chip was spliced out but the bar never re-rendered — the stale
  // chips kept their render-time indexes and the NEXT click spliced/sent the WRONG
  // message. Always re-render after the splice.
  renderQueue();
  const done = steerNow(it);
  const mk = _attMark(done.atts);
  who("user", "🎯 steer: " + done.text + (mk ? "  " + mk.text : ""), null, OPERATOR_SRC);
}
function flushQueue(sid) {
  // JAG-174: never flush a message queued in session A into session B — only the
  // session the message belongs to, and only when it is idle and on screen.
  const s = sid || sessionId;
  if (sessionId !== s || turnSSE[s]) return;
  const q = _q(s);
  if (!q.length) return;
  // 2026-12-29 (operator screenshot: a queued message was reproduced EVERY TURN):
  // an item that already FAILED to send was put back at the front and re-flushed
  // on the next `done` — for ever. A failed item stays in the queue, flagged,
  // and is never auto-flushed again (the operator re-sends or removes it).
  // Finding 8: a failed head must not block the queue forever — park it
  // (move to end, keep _failed) and flush the next live item instead.
  let _guard = 0;
  while (q[0] && q[0]._failed && _guard++ < q.length) { q.push(q.shift()); }
  if (q[0] && q[0]._failed) { _qSave(s); renderQueue(); return; }  // all failed
  const it = _qNorm(q.shift()); _qSave(s); renderQueue();
  if (it.raw) {
    // 2026-12-08 (operator: *"if i send the queued message it doesn't disappear from
    // the msg box!!!! error very severe"*): while the message WAITED, its text stayed
    // in the box on purpose (a queued message must remain visible — 2555bbad), but
    // `send()` only clears the box's VALUE and clears the DRAFT solely when
    // `text === undefined` (08-slash-send.js:452) — which a flushed item never is. So
    // the saved draft survived and put the text straight back: it looked unsent. The
    // composer releases the message HERE, the moment it leaves the queue for the
    // transcript. Only a box that still carries EXACTLY this text is emptied —
    // anything typed since the enqueue belongs to the operator.
    const inp = $("inp");
    const _before = inp ? String(inp.value || "") : "";
    const _mine = !!inp && !!_before.trim()
      && _before.trim() === String(it.text || "").trim();
    if (_mine) {
      inp.value = "";
      if (inp.style) inp.style.height = "";
      try { refreshSendBtn(); } catch (e) {}
      _draftClear(s);
    }
    // JAG-431r4b: `send(it.raw, it.text)` keeps the visible bubble and the
    // model-facing payload separate; `it.atts` carries the queue's attachment
    // snapshot so a flushed item still shows 📎 chips/note.
    const p = send(it.raw, it.text, it.atts);
    // A flush that FAILS must not eat the message: the item is back at the FRONT of
    // the queue (its own place) and, when this box carried it, back in the box too.
    if (p && typeof p.catch === "function") p.catch(err => {
      // 2026-12-29: flag it — a failed item must NOT be auto-flushed again on
      // the next `done` (that loop reproduced the message every turn).
      const qq = _q(s); qq.unshift({ raw: it.raw, text: it.text, atts: it.atts, _failed: true });
      _qSave(s); renderQueue();
      if (_mine && inp) { inp.value = _before; _draftSaveSoon(s); }
      console.debug("flushQueue: send failed, message restored: " + err);
    });
  }
}

/* ---- JAG-278/279: composer extras — attachments, "+" menu, pickers, voice ---- */
let _attachments = [];   // [{kind, label, value}] — CURRENT session only
const _attachmentsBySession = Object.create(null);  // sid -> [{kind,label,value}]
function _attachSwap(fromSid, toSid) {
  // Attachments belong to the session they were attached in (like drafts):
  // switching sessions must not carry them over. Save outgoing, restore incoming.
  if (fromSid) _attachmentsBySession[fromSid] = _attachments.slice();
  _attachments = toSid && _attachmentsBySession[toSid] ? _attachmentsBySession[toSid].slice() : [];
  _renderAttach();
  try { _renderPendingCtxItems(); } catch (_) {}
}
const _attachmentBusyBySession = Object.create(null);

function _attachmentPending(sid) { return !!(sid && _attachmentBusyBySession[sid]); }
function _syncAttachmentBusyUI() {
  const busy = _attachmentPending(sessionId);
  const inp = $("inp");
  // 2026-12-17 (operator: "if i attach an attachment to chat and then type keyboard
  // the focus is OUT of msg box"): while an upload runs the composer is DISABLED, so
  // `addAttachment`'s focus() on it silently failed and the caret stayed on the
  // hidden file input. Remember that we took it away and hand it back on release.
  const wasDisabled = !!(inp && inp.disabled);
  if (inp) {
    if (!inp.dataset.readyPlaceholder)
      inp.dataset.readyPlaceholder = inp.getAttribute("placeholder") || "";
    inp.disabled = busy;
    inp.setAttribute("aria-busy", String(busy));
    inp.placeholder = busy ? "Indexing attachments into this session's Knowledge…"
                           : inp.dataset.readyPlaceholder;
  }
  if (wasDisabled && !busy && inp) inp.focus();
  ["plusBtn", "attachInput", "micBtn", "qmodeBtn"].forEach(id => {
    const el = $(id); if (el) el.disabled = busy;
  });
  refreshSendBtn();
}
function _setAttachmentBusy(sid, delta) {
  if (!sid) return;
  const next = Math.max(0, (_attachmentBusyBySession[sid] || 0) + delta);
  if (next) _attachmentBusyBySession[sid] = next;
  else delete _attachmentBusyBySession[sid];
  if (sid === sessionId) _syncAttachmentBusyUI();
}

function _attPath(a) {
  return (a && a.value && a.value.indexOf("file: ") === 0) ? a.value.slice(6).trim() : "";
}
function _renderAttach() {
  const row = $("attachRow"); if (!row) return;
  row.hidden = !_attachments.length;
  row.innerHTML = _attachments.map((a, i) => {
    const p = _attPath(a);
    const isImg = !!p && (a.visual || _isImage(p));
    const ic = a.ingestError ? "⚠ " : (!p ? "📝" : (isImg ? "🖼" : "📎"));
    // v1051c: a chip with a REAL path opens like its transcript twin (image →
    // preview window, file → editor). The composer chips had no handler at all,
    // so clicking an attached image did nothing ("no si apre più", 2026-11-16).
    // The chip is a CONTAINER of two sibling buttons — `role="button"` around the
    // ✕ would be a nested interactive control (axe), the defect fixed in v851.
    const title = a.ingestError || (p ? ("open " + p) : String(a.value || ""));
    const body = ic + " " + esc(a.label);
    const main = p
      ? '<button type="button" class="attopen" data-i="' + i + '" title="' + _attr(title) + '">' + body + '</button>'
      : '<span class="attlabel" title="' + _attr(title) + '">' + body + '</span>';
    return '<span class="attchip" data-i="' + i + '">' + main +
      ' <button type="button" class="x" data-i="' + i + '" aria-label="remove attachment">✕</button></span>';
  }).join("");
  row.querySelectorAll(".attopen").forEach(b => {
    const a = _attachments[+b.dataset.i];
    const p = _attPath(a);
    b.onclick = () => _openAttachment((a.visual || _isImage(p)) ? "img" : "file", p);
  });
  row.querySelectorAll(".x").forEach(x => x.onclick =
    () => { _attachments.splice(+x.dataset.i, 1); _renderAttach(); _renderPendingCtxItems(); });
}
function addAttachment(a) {
  _attachments.push(a); _renderAttach(); _renderPendingCtxItems(); $("inp").focus();
}
function _attachBlock() {
  if (!_attachments.length) return "";
  const lines = _attachments.map(a => "- " + a.value);
  // JAG-565: an image is delivered as PIXELS to a vision model on this turn; it
  // is no longer auto-indexed into the knowledge base. Sending the model to
  // `knowledge.search` for an image was what made an agent invent an OCR story
  // and then fail on read_source.
  const img = _attachments.filter(a => a.visual || /\.(png|jpe?g|gif|bmp|webp|tiff?)\b/i.test(a.label || a.value));
  const docs = _attachments.filter(a => !img.includes(a));
  let hint = "";
  if (img.length) {
    hint += "\n\n" + img.map(a => a.label).join(", ") + (img.length > 1 ? " are IMAGE attachments." : " is an IMAGE attachment.")
      + " The harness delivers the pixels to this turn when the session model can see them;"
      + " if it tells you that you cannot see them, say so plainly and never invent a description."
      + " Do NOT search the knowledge base for these images and do NOT run OCR on the raw path.";
  }
  const idx = docs.filter(a => a.ingested);
  if (idx.length) {
    hint += "\n\nThese attached document(s) are ALREADY indexed into THIS session's knowledge "
      + "base: " + idx.map(a => a.label).join(", ")
      + ". Read them with the `knowledge` tool (action=search) — do NOT shell out to "
      + "pdftotext/OCR/tr on the raw file first. Example: "
      + '{"tool":"knowledge","args":{"action":"search","query":"<topic>"}}.';
  } else {
    const bin = docs.filter(a => /\.(pdf|docx?|odt|rtf|pptx|xlsx|epub)\b/i.test(a.label || a.value));
    if (bin.length) hint += "\n\n" + bin.map(a => a.label).join(", ")
      + " is a binary document. If it is large, prefer the `knowledge` tool (action=search) "
      + "over raw shell text extraction.";
  }
  return "The user attached the following — read/consider them FIRST:\n" + lines.join("\n") + hint;
}

// M3: module exports
export { _pendingUser, _pendingUserAdd, _pendingDrop, _userBubblesText, _userBubblePresent, _reconcilePendingUser, _turnDurLabel, _turnTokLabel, _turnFoot, _goalVerdictRow, _applyFinalReply, _resetChatTree, _nodeDepth, _whyOf, _paintNode, _mkSection, chatNodeAdd, chatNodeUpdate, _repaintChatNodes, _attachSwap, _HARNESS_SCOPE, _harnessScope, harnessInject, harnessDrop, renderThink, hitlCard, _thinkPending, _thinkRAF, _writeThink, flushThink, pushThink, msgQueue, _qKey, _q, _qSave, enqueueMsg, _qNorm, _attMark, renderQueue, editQueued, steerQueued, steerNow, flushQueue, _attachments, _attachmentBusyBySession, _attachmentPending, _syncAttachmentBusyUI, _setAttachmentBusy, _attPath, _renderAttach, addAttachment, _attachBlock, _setAttachments};

// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setAttachments(v) { _attachments = v; return v; }
