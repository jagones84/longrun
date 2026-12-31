/* JAG-166: in-chat task tree state. activeScope = the container of the node
   currently 'doing'; every thought/tool/injection is appended there (indented). */

// M3: cross-module imports
import { $, _todoid, sessionId } from './01-core.js';
import { _stick, scroll, who, _setStick} from './03-pwa.js';
import { _historyGraphPending, _historyReplaySession, _turnHeadPing, _turnKids, _takeSayWork } from './04-toolcards.js';
import { _mkSection, chatNodeAdd } from './05-transcript.js';
import { toast } from './06-composer.js';
import { api } from './08-slash-send.js';
import { selectSession } from './09-sessions.js';
import { doRewind } from './10-session-actions.js';
import { applyGraphEvent, graph, planNodes } from './13-plan-goal.js';
import { loadApprovals } from './14-models-approvals.js';
import { _namingBtn, runningSessions } from './15-feed.js';
import { openSettings } from './17-settings-window.js';
import { _inspJumpToggle, _inspSecOf, toggleInsp } from './18-inspector.js';
import { esc } from './19-knowledge-docs.js';
import { loadEdits } from './20-git.js';
import { _pageScale, _settleHandles, _toggleMobileDrawer, _vw } from './23-layout-boot.js';

let _chatNodes = {}, _chatSections = {}, _activeScope = null, _activeNodeId = null, _sysInjectEl = null;
/* JAG-431g: "turn" chat threads — user turns and harness output that sit BETWEEN
   task groups. They are wrapped in a collapsible <details class="tgroup"> ("Turn.N")
   so they collapse/expand with the same ⊞/⊟ buttons as the todo groups. */
/* The node DATA the transcript has painted, keyed by id, in chat order (a Map keeps
   insertion order). `_chatNodes` holds the rendered <details class="tctree"> ELEMENT;
   this holds the node itself, so the Plan panel and the compact strip can render the
   tasks the CURRENT chat displays even when the session's stored graph is empty. */
let _chatData = new Map();
let _turnGroup = null, _turnN = 0;
/* 2026-12-28 (operator: chat window): the number of turn groups that PRECEDE the
   rendered window. `/api/history?limit=N` returns a TAIL of the transcript, so the
   k-th Turn group on screen is really Turn.(k+base). `_turnN` is seeded with it (a
   freshly created group is labelled absolutely); `applyThreadTitles` and
   `rewindTurnGroup` offset their DOM index by it, or a windowed load would relabel
   Turn.6 as Turn.1 and rewind the wrong turn. Zero unless the window actually trimmed. */
let _turnNBase = 0;
/* JAG-431j/m: the ledger's TURN groups of THIS session, in order (each carries its
   id, agent title, request text and the rewind anchor). The k-th turn group on screen
   maps to the k-th turn group in the ledger. */
let _threadGroups = [];
function _turnGroupKids() { return (_turnGroup && _turnGroup.isConnected) ? _turnGroup.querySelector(".tg-kids") : null; }
function _turnGroupClose() { _turnGroup = null; }
/* JAG-431p: a turn group's TITLE/SUMMARY is the CHAPTER metadata carried on the
   message that STARTS it (`m.chapter`, written by the harness; it rides the
   transcript so it survives compaction). The ledger ordinal (`_threadGroups[n-1]`)
   is a fallback used ONLY by `applyThreadTitles` and ONLY when the rendered and
   ledger turn-group counts MATCH — after a compaction they don't, and an ordinal
   would stamp an old (compacted-away) group's title onto a new group. */
function _turnGroupMeta(chapter) {
  chapter = chapter || {};
  return { title: chapter.title || "", summary: chapter.summary || "",
           req_from: (chapter.req_from != null ? chapter.req_from : null) };
}
function _turnGroupPaint(det, n) {
  const st = det._chapter || {};
  const lbl = det.querySelector(".tglabel");
  if (lbl) lbl.textContent = "Turn." + n + (st.title ? " · " + st.title : "");
  const sum = det.querySelector(".tgsum");
  if (sum) { sum.textContent = st.summary || ""; sum.hidden = !st.summary; }
  const hd = det.querySelector("summary");
  if (hd) { if (st.summary) hd.title = st.summary; else hd.removeAttribute("title"); }
  const rw = det.querySelector(".tgroup-rw");
  if (rw) { rw.hidden = (st.req_from == null); rw.dataset.n = String(n); }
}
/* 2026-12-14 (operator: one header per turn): a Turn.N group is ALWAYS top-level —
   it opens at the turn's starting USER/AUTO prompt and closes when the next turn's
   prompt arrives. Everything the turn emits (prompt, thoughts, tool cards, harness
   rows, the todo sections it worked, the answer) nests inside it, in time order.
   Nothing is ever born inside another group, so the tree cannot invert. */
function _logParent() {
  return $("log");
}
function _turnGroupNew(chapter) {
  _turnN += 1;
  const n = _turnN;
  const det = document.createElement("details");
  det.className = "tgroup"; det.open = true;
  det.dataset.chapter = "turn#" + n;   // JAG-431j: stable slot for the ledger title
  det._chapter = _turnGroupMeta(chapter);
  det.innerHTML = '<summary><span class="tglabel"></span><span class="twork"></span><span class="tally"></span><span class="tgsum" hidden></span></summary>' +
    '<button class="tgroup-rw" title="rewind to just before this turn (it starts with a request)" aria-label="rewind to before this turn">⏮</button>' +
    '<div class="tg-kids"></div>';
  const rw = det.querySelector(".tgroup-rw");
  rw.onclick = (e) => { e.stopPropagation(); e.preventDefault(); rewindTurnGroup(+(rw.dataset.n || n)); };
  _turnGroupPaint(det, n);
  _logParent().appendChild(det);
  _turnGroup = det;
  return det.querySelector(".tg-kids");
}
function _turnGroupAppend(el, chapter) {
  // 2026-12-31 (operator): a row must NEVER nest inside the compacted-history
  // head — the head holds only the summary, the retained answer and the
  // `compact` marker. A steered user row arriving while the head is still the
  // active group used to land inside it, so folding the head hid a real
  // post-compaction message. Close the head first; the row then opens (or
  // joins) a real Turn.N group at the root.
  if (_turnGroup && _turnGroup.classList && _turnGroup.classList.contains("head")) _headGroupClose();
  const k = _turnGroupKids();
  if (k) { k.appendChild(el); return; }
  _turnGroupNew(chapter).appendChild(el);
}
/* 2026-12-14: the timer is BORN WITH the operator's turn group — every user
   message is its OWN turn with its own group, and the group's own summary row
   carries the live Worked-for clock. Called from `who()` right after
   `_turnStart`, so the clock starts with the turn. The group then stays the
   OUTERMOST container of everything the turn emits: the todo sections, the tool
   cards, the thoughts, the narration, the harness rows and the delegations. */
function _turnGroupAppendWithTurn() {
  _turnHeadPing();
}
/* JAG-486: after a compaction the transcript no longer STARTS with a user turn —
   its first item is the summary of the compacted-away turns, followed by the
   retained answer and the `compact` marker, and only then a real user turn. Those
   head items used to float at the ROOT, outside every group ("text out of a
   Turn.X session"). Wrap them in ONE collapsible "compacted history" group that
   the summary opens and the first retained user turn closes (it creates the first
   real Turn.N). It is NOT a Turn.N: it has no ledger counterpart, so it must not
   consume an ordinal and must not be renamed by `applyThreadTitles`. */
/* 2026-11-29: the compaction's magnitude as ONE string ("10k → 2k tokens"), the same
   rule the server's `_short_tokens` writes (>= 10k -> Nk). Read from the durable
   `session.compaction` record, so the header survives a reload and matches Telegram. */
function _shortTok(n) {
  n = Math.max(0, Math.round(Number(n) || 0));
  return n >= 10000 ? Math.round(n / 1000) + "k" : String(n);
}
function _cmpStr(c) {
  if (!c || typeof c.tokens_before !== "number") return "";
  return _shortTok(c.tokens_before) + " \u2192 " + _shortTok(c.tokens_after) + " tokens";
}
function _headGroup(tok) {
  const det = document.createElement("details");
  det.className = "tgroup head"; det.open = true;
  det.dataset.chapter = "compacted-history";
  det._chapter = { title: "compacted history" };
  det.innerHTML = '<summary><span class="tglabel"></span><span class="tgtok" hidden></span>' +
    '<span class="tgsum" hidden></span></summary>' +
    '<div class="tg-kids"></div>';
  det.querySelector(".tglabel").textContent = "compacted history";
  const tk = det.querySelector(".tgtok");
  if (tk) { if (tok) { tk.textContent = tok; tk.hidden = false; } else { tk.hidden = true; } }
  _logParent().appendChild(det);
  _turnGroup = det;
  return det.querySelector(".tg-kids");
}
/* 2026-12-31 (operator): close the compacted-history head so NOTHING after
   the compaction boundary nests inside it. Called when the `compact` marker
   has been painted (replay) and defensively from `_turnGroupAppend`. The
   head element stays in the log, foldable, holding only its own rows. */
function _headGroupClose() {
  if (_turnGroup && _turnGroup.classList && _turnGroup.classList.contains("head")) _turnGroup = null;
}
/* JAG-431j: pull the turn groups (titles + rewind anchors) from the durable ledger. */
async function loadThreadTitles(sid) {
  _threadGroups = [];
  if (!sid) return;
  try {
    const r = await api("GET", "/api/threads?session=" + encodeURIComponent(sid));
    _threadGroups = ((r && r.groups) || []).filter(g => g.kind === "turn" || g.kind === "free");
  } catch (e) { _threadGroups = []; }
}
/* JAG-431r3: fill any gap in the rendered groups from the ledger. Strategy:
   1. EXACT match by chapter gid (a group whose start message carries chapter
      metadata with a gid gets the ledger title for THAT gid — safe, no
      mislabeling).
   2. For groups without a gid, fill from the ledger by position, but ONLY
      when counts match (the original guard — after a compaction counts differ
      and an ordinal could stamp an old group's title onto a new group).
   The result: every rendered turn group that CAN be titled gets titled, and
   groups that genuinely can't be matched (e.g. a compaction-summary system
   message that created a turn group) stay as plain "Turn.N" with no title. */
function _normTxt(s) { return String(s || "").replace(/\s+/g, " ").trim(); }
/* JAG-474: the user REQUEST that starts a rendered turn group, read from its own DOM. */
function _turnGroupReqText(det) {
  const b = det.querySelector(".msg.user .bubble") || det.querySelector(".msg.user");
  return _normTxt(b ? b.textContent : "");
}
function applyThreadTitles() {
  const log = $("log"); if (!log) return;
  const dets = [...log.querySelectorAll("details.tgroup:not(.head)")];
  const same = dets.length === _threadGroups.length;
  // index ledger groups by gid for exact matching
  const byGid = {};
  (_threadGroups || []).forEach(g => { if (g && g.id) byGid[g.id] = g; });
  // JAG-474: JAG-431p's ordinal fallback dies the moment a compaction makes the
  // counts differ (coder 1: 13 rendered vs 18 in the ledger -> NOTHING was ever
  // matched, so the 🏷 button reported "named 11" while no label changed). Match
  // by the group's OWN user request instead — compaction-proof and index-free,
  // the same rule `threads._anchor_index` uses server-side.
  const byReq = (_threadGroups || [])
    .filter(g => g && g.id && _normTxt(g.req))
    .map(g => ({ g: g, k: _normTxt(g.req).slice(0, 60) }));
  const used = {};
  dets.forEach((det, i) => {
    const ch = det._chapter || {};
    // 1. exact match by gid (if the rendered group carries a chapter gid)
    let lg = (ch.gid && byGid[ch.gid] && !used[ch.gid]) ? byGid[ch.gid] : null;
    // 2. match by the user request text (survives compaction)
    if (!lg) {
      const own = _turnGroupReqText(det).slice(0, 60);
      if (own) {
        for (const c of byReq) {
          if (used[c.g.id]) continue;
          if (own === c.k || own.startsWith(c.k) || c.k.startsWith(own)) { lg = c.g; break; }
        }
      }
    }
    // 3. last resort: position match only when counts are identical
    if (!lg && same && _threadGroups[i + _turnNBase] && !used[_threadGroups[i + _turnNBase].id]) lg = _threadGroups[i + _turnNBase];
    // 3b. 72e626dcba52 (operator: TURN.2 stayed blank): a group whose first item is a
    // [harness] system message has NO user request, so match 2 never fires and
    // the group stays untitled even though the ledger HAS its title. Fall back
    // to the i-th TURN ledger group by turn-ordinal (rendered turn groups and
    // ledger turn groups are both chronological). Guarded: only when the ledger
    // holds at least as many turn groups as rendered ones, and only an UNUSED
    // candidate that actually carries a title/summary.
    if (!lg) {
      // 2026-12-05 (operator: "turn.14 … non viene etichettato"): index the ledger
      // by the turn groups the UI ACTUALLY RENDERS. A `[harness]` turn with no
      // user request is stored as its own turn group with an EMPTY req, but the
      // renderer SKIPS `internal` messages — so it never paints that group. Using
      // the RAW ledger list drifted one slot per harness-only group (this session:
      // 18 ledger vs 16 rendered), so the i-th rendered group pointed at an
      // ALREADY-USED ledger entry and stayed "Turn.N". Align on the groups that
      // carry a request: the i-th rendered group IS the i-th such ledger group.
      const turnLedger = (_threadGroups || []).filter(g => g && g.id && _normTxt(g.req));
      const cand = turnLedger[i + _turnNBase];   // i = the i-th RENDERED turn group (no .head here)
      if (cand && !used[cand.id] && (cand.title || cand.summary)) lg = cand;
    }
    if (!lg) lg = {};
    if (lg.id) used[lg.id] = true;
    /* The LEDGER is the one truth for a MATCHED group: a chapter written before a
       rename (or before the copy titles were purged, 2026-11-07) must not win over
       it, otherwise pressing 🏷 repaints nothing and a copied prompt survives a fix.
       An unmatched rendered group still falls back to its own chapter. */
    det._chapter = {
      gid: ch.gid || lg.id || "",
      title: lg.id ? (lg.title || "") : (ch.title || ""),
      summary: lg.id ? (lg.summary || "") : (ch.summary || ""),
      req_from: (ch.req_from != null ? ch.req_from
                : (lg.req_from != null ? lg.req_from : null)),
    };
    _turnGroupPaint(det, _turnNBase + i + 1);
  });
  _updateTreeTools();
}
/* JAG-431m: rewind to just before a turn (its first user request). */
function rewindTurnGroup(n) {
  const det = $("log").querySelectorAll("details.tgroup:not(.head)")[n - 1 - _turnNBase];
  const st = (det && det._chapter) || {};
  const rf = (st.req_from != null ? st.req_from : null);
  if (rf == null) { who("ai", "⚠ this turn has no rewind point"); return; }
  doRewind(sessionId, rf);
}
/* JAG-473: the 🏷 button names every UNTITLED Turn.* group with ONE LLM subroutine
   (the session's own chat model, server-side, like a compaction) — NOT a normal
   agent turn. The old version only PROMPTED the agent to loop `chapters
   action=untitled`: that always stopped after one page (the tool shows ≤8 ids and a
   turn may spend only 8 real tool calls before the keepgoing loop stops, since
   renaming creates no todo). Naming is bookkeeping, so it must not ride that budget.
   The server loops until none remain; labels repaint live via the `threads.updated`
   feed (and we also force a refresh here as a belt-and-braces). */
async function nameThreads() {
  if (!sessionId) return;
  // 4a1c5cc7f47e: the control's state is the BACKEND's: it animates in place while the run
  // is in flight and is cleared by that run's own close (`threads.named`, or a list
  // that no longer reports `naming`). Nothing here writes the glyph.
  _namingBtn(sessionId, true);
  try {
    const r = await api("POST", "/api/sessions/" + sessionId + "/chapters/autoname", {});
    if (r && r.error) { _namingBtn(sessionId, false); toast("title failed: " + r.error, "err"); return; }
    if (r && r.started === false) { toast("🏷 already naming this chat", "warn"); return; }
    // The naming call runs in the BACKGROUND (minutes on a local model): the labels
    // arrive one by one through `threads.updated`, and `threads.named` closes the run.
    toast("🏷 naming… the labels appear as they are written", "ok");
  } catch (e) {
    _namingBtn(sessionId, false);
    toast("title failed: " + ((e && e.message) || e), "err");
  }
}
function _scope() { return _activeScope || _turnGroupKids() || $("log"); }
function _nodeById(id) { return ((graph && graph.nodes) || []).find(n => n.id === id) || null; }
function _queueHistoryGraphEvent(d) {
  const sid = d && (d.session || _historyReplaySession);
  if (!sid || sid !== _historyReplaySession || !d.node || !d.node.id) return;
  const key = sid + "\u0000" + d.node.id;
  _historyGraphPending.set(key, Object.assign({}, d, {session: sid}));
}
function _flushHistoryGraphEvents(sid) {
  if (!sid || _historyReplaySession === sid) return;
  const events = [];
  for (const [key, event] of _historyGraphPending) {
    if (event.session === sid) {
      events.push(event);
      _historyGraphPending.delete(key);
    }
  }
  events.forEach(event => applyGraphEvent(event));
}
/* 2026-11-15 (operator: "i don't see the chat workflow under the todo/
   justifications, only if i press the refresh button"): a live render event now
   carries the STEP its persisted card belongs to (`node`, stamped by the chat
   loop with the same `_cur_node()` that `persist_tool_card`/`persist_inject`
   store). Point the next `_logAppend` at that step, so the live stream nests the
   work under its todo exactly like a reload — instead of piling it into the free
   group ABOVE the todo cards. `_logAppend` -> `_openSection` creates/moves the
   section itself. */
function _atNode(nid) {
  if (!nid) return;
  _activeNodeId = nid;
  _activeScope = null;
}
/* JAG-274: the chat is a CHRONOLOGICAL stream (newest always at the bottom). A todo
 * step is an inline section created where the step is first referenced; its cards/
 * thoughts/injects append into that section so the step's work stays together.
 * A step can be referenced again after other content landed (interleaved tool cards,
 * a resumed run): the section is MOVED back to the bottom (newest stays last) and
 * REUSED instead of opening a second copy — a fresh copy duplicated the whole todo
 * tree in the render ("todo duplicati"). `_chatNodes[id]` is the single live section
 * (repaint + sidebar scroll); legacy sessions with extra copies keep using the latest. */
function _openSection(nid) {
  // 2026-12-14 (operator: remove EVERY todo grouping from the chat thread —
  // positioning under a TODO looked random): the chat is now a deterministic
  // timeline — Turn.N groups outermost, sequential work batches inside, prose
  // outside. A todo node is still tracked (`_activeNodeId` for the now-bar) but
  // never wraps chat rows in a `tctree` section again: work appends to the
  // current turn in stream order, so its position is always chronological.
  if (!nid) { _activeNodeId = null; _activeScope = null; return $("log"); }
  _activeNodeId = nid; _activeScope = null;
  _updateNowBar();
  return _turnGroupKids() || $("log");
}
/* 2026-12-14 (operator: TRAE-style nesting — consecutive tool calls and harness
   messages between two prose rows collapse as ONE batch): a sequential group
   (`details.seqgroup`) holds a run of WORK rows inside one Turn.N. Deterministic
   rule: a work row joins the batch iff the previous sibling in the same turn is
   already a batch; ANY other row (user bubble, prose/answer, verdict, HITL)
   breaks the run, so the next work row starts a fresh batch. Live and reload
   share `_logAppend`, so both group identically. */
const _SEQ_WORK_SEL = ".toolcard, details.hinj, .msg.ai.think, div.hnote, details.subgroup";
function _isSeqWork(el) {
  return !!(el && el.matches && el.matches(_SEQ_WORK_SEL));
}
/* TRAE-style summary: counts by kind in first-seen order —
   "Read 1 file, Searched files 2 times". Harness rows count as harness
   messages. A single row keeps its own head text. */
const _SEQ_KIND = [
  ["fs.read", "file read", "files read"],
  ["fs.write", "file written", "files written"],
  ["fs.edit", "file edited", "files edited"],
  ["glob", "folder listed", "folders listed"],
  ["grep", "search", "searches"],
  ["search", "search", "searches"],
  ["shell", "command", "commands"],
  ["web.search", "web search", "web searches"],
  ["web.fetch", "page opened", "pages opened"],
];
function _seqKindLabel(el) {
  if (!el) return ["step", "steps"];
  if (el.matches("details.hinj") || el.matches("div.hnote")) return ["harness message", "harness messages"];
  if (el.matches(".msg.ai.think")) return ["thought", "thoughts"];
  const t = String(el.dataset && el.dataset.tool || "");
  for (const [k, one, many] of _SEQ_KIND) if (t === k || t.indexOf(k + ".") === 0) return [one, many];
  // Unknown tools keep their raw name unchanged ("2 agent.get") — a naive +s
  // printed "toolss"/"gets" and hid the batch's contents instead of naming them.
  return [t || "tool call", t || "tool calls"];
}
function _seqLabel(kids) {
  if (!kids || !kids.length) return "steps";
  if (kids.length === 1) {
    const one = kids[0];
    const nm = one.querySelector && one.querySelector(".tc-name");
    if (nm && nm.textContent.trim()) return nm.textContent.trim();
    const h = one.querySelector && one.querySelector("details.hinj > summary, .hinj > summary");
    if (h) return h.textContent.trim().replace(/\s+/g, " ").slice(0, 80);
    const [sg, pl] = _seqKindLabel(one);
    return "1 " + sg;
  }
  const order = [];
  const count = {};
  kids.forEach(el => {
    const [one, many] = _seqKindLabel(el);
    const key = one;
    if (!(key in count)) { count[key] = { n: 0, one, many }; order.push(key); }
    count[key].n += 1;
  });
  return order.map(k => count[k].n + " " + (count[k].n === 1 ? count[k].one : count[k].many)).join(", ");
}
function _seqPaint(det) {
  const lbl = det && det.querySelector(".seqlabel");
  if (lbl) lbl.textContent = _seqLabel([...det.querySelectorAll(":scope > .seq-kids > *")]);
}
function _seqAppend(el) {
  const parent = _turnKids() || _turnGroupKids() || $("log");
  let last = parent && parent.lastElementChild;
  if (last && last.classList && last.classList.contains("seqgroup")) {
    last.querySelector(".seq-kids").appendChild(el);
    _seqPaint(last);
    return;
  }
  const det = document.createElement("details");
  det.className = "seqgroup"; det.open = true;
  det.innerHTML = '<summary><span class="seqlabel"></span></summary><div class="seq-kids"></div>';
  parent.appendChild(det);
  det.querySelector(".seq-kids").appendChild(el);
  _seqPaint(det);
}
/* 2026-12-14 (operator: a finished turn showed its Thought AFTER the answer, under the
   "turn took …" footer — nonsense chronology): a chain-of-thought is agent WORK and
   must fold with the turn's work, ABOVE the reply. `_seqAppend` reuses only the LAST
   `.seqgroup` and otherwise opens a NEW one at the end of the container — and
   `_logAppend` appends the reply to that SAME container (`_turnGroupKids()`), so the
   moment the answer sits last the CoT opened a fresh batch BELOW the reply.
   This places the row in the last batch that PRECEDES `answer`, and anchors it
   immediately BEFORE the answer when no such batch exists. ONE owner, so the live
   (`ensureThink`) and the reload (`loadHistory`) path can never drift. Returns true
   when the row landed. */
function _placeWork(el, answer) {
  if (!el) return false;
  const kids = _turnKids() || _turnGroupKids();
  // 2026-12-14 (operator: an EMPTY fold labelled "1 thought" hung BELOW the answer
  // and below its "turn took …" footer): this function MOVES a row that its caller —
  // `renderThink` -> `_logAppend` -> `_seqAppend` — already appended, and the append
  // may itself have opened a batch BELOW the reply. Capture the row's own batch
  // BEFORE the move, so the shell it vacates never survives as an orphan.
  const src = (el.closest && el.closest("details.seqgroup")) || null;
  // The batch is only a valid home when it still sits ABOVE the reply. Reading only
  // the LAST child was the defect: when the answer sits last, the valid batch above
  // it was invisible and a fresh one below it looked like a home.
  if (src && (!answer || (src.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING))) {
    _seqPaint(src);   // already at home: nothing moves, the label is re-derived
    return true;
  }
  let grp = null;
  if (kids) {
    const batches = [...kids.querySelectorAll(":scope > details.seqgroup")];
    for (let i = batches.length - 1; i >= 0; i--) {
      const b = batches[i];
      if (b === src) continue;
      if (!answer || (b.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING)) { grp = b; break; }
    }
    // Proved a second time, so no branch can leave a batch that sits BELOW the
    // reply as the chosen home.
    if (grp && answer && !(grp.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING)) grp = null;
  }
  let landed = false;
  if (grp) { grp.querySelector(".seq-kids").appendChild(el); _seqPaint(grp); landed = true; }
  else if (answer && answer.parentNode) { answer.parentNode.insertBefore(el, answer); landed = true; }
  else if (kids) { kids.appendChild(el); landed = true; }
  // The vacated shell: removed when the move emptied it, repainted when it survives.
  if (landed && src && !src.contains(el)) {
    const body = src.querySelector(".seq-kids");
    if (!body || !body.children.length) src.remove();
    else _seqPaint(src);
  }
  return landed;
}
function _logAppend(el, chapter) {
  // 2026-12-13: consume the one-shot NARRATION mark FIRST — even on the early returns
  // below — so a "this row is agent work" hint can never leak to a later, unrelated row.
  const _sayWork = _takeSayWork();
  _turnHeadPing();   // 2026-11-16: the turn header lands above the first work item
  _openSection(_activeNodeId);
  // Deterministic timeline (2026-12-14): work rows go into the current sequential
  // batch; every other row lands directly in the turn, breaking the run. No todo
  // wrapper ever intercepts the append (see `_openSection`). Narration rows
  // (`_sayWork`) are prose: they land in the turn like any answer, never inside
  // a batch — exactly the TRAE shape (prose outside, tool run inside).
  if (_isSeqWork(el)) { _seqAppend(el); return; }
  // JAG-431r3: only USER messages create a new Turn.N group. Assistant/system
  // messages that arrive with no active turn group are appended directly to the
  // log — otherwise a compaction-summary system message would create a spurious
  // untitled "Turn.1" group that no ledger entry can title.
  const k = _turnGroupKids();
  if (k) { k.appendChild(el); return; }
  _logParent().appendChild(el);
}
function _latestSection(nid) {
  const secs = _chatSections[nid] || [];
  return secs.length ? secs[secs.length - 1] : null;
}
/* JAG-274/JAG-455: align a todo's section with #log's content top.
   getBoundingClientRect is zoomed while scrollTop is not, so divide the
   measured rectangle delta by the live page scale. */
function _alignChatNodeTop(log, det) {
  const scale = _pageScale();
  const logRect = log.getBoundingClientRect();
  const detRect = det.getBoundingClientRect();
  const paddingTop = parseFloat(getComputedStyle(log).paddingTop) || 0;
  const scrollportTop = logRect.top + (log.clientTop + paddingTop) * scale;
  const nextTop = log.scrollTop + (detRect.top - scrollportTop) / scale;
  log.scrollTo({ top: Math.max(0, nextTop), behavior: "smooth" });
}
/* JAG-465: the same top-alignment for an ARBITRARY element (a tool card or a
   message), so a cross-chat link can land on the exact point it points at. */
function _alignElTop(log, el) {
  if (!log || !el) return;
  const scale = _pageScale();
  const logRect = log.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  const paddingTop = parseFloat(getComputedStyle(log).paddingTop) || 0;
  const scrollportTop = logRect.top + (log.clientTop + paddingTop) * scale;
  log.scrollTo({ top: Math.max(0, log.scrollTop + (r.top - scrollportTop) / scale),
                 behavior: "smooth" });
}
function _findLastIn(sel, pred) {
  const list = Array.from(document.querySelectorAll(sel));
  for (let i = list.length - 1; i >= 0; i--) if (pred(list[i])) return list[i];
  return null;
}
/* JAG-465: open ANOTHER session and reveal the exact point a dispatch link refers
   to — the last card of a given tool, a given todo node, or the message whose text
   contains `text`. Used in BOTH directions (dispatcher <-> teammate). */
async function _openSessionAt(sid, want) {
  want = want || {};
  if (!sid) return;
  if (sid !== sessionId) selectSession({ id: sid });
  const deadline = Date.now() + 7000;
  let el = null;
  while (Date.now() < deadline) {
    if (want.tool) el = _findLastIn("#log .toolcard", c => (c.dataset.tool || "") === want.tool);
    else if (want.node) el = _latestSection(want.node) || _chatNodes[want.node] || null;
    else if (want.text) el = _findLastIn("#log .msg.user", m => (m.textContent || "").includes(want.text));
    if (el) break;
    await new Promise(r => setTimeout(r, 150));
  }
  if (!el) { toast("the linked item is not in that chat yet"); return; }
  const sec = el.closest("details"); if (sec) sec.open = true;
  _alignElTop($("log"), el);
  el.classList.add("dotflash");
  setTimeout(() => el.classList.remove("dotflash"), 1400);
}
function _xlinkBtn(label, title, fn) {
  const b = document.createElement("button");
  b.className = "ghost xlink"; b.type = "button";
  b.textContent = label; b.title = title;
  b.style.cssText = "font-size:10px;padding:1px 7px;border-radius:6px";
  b.onclick = e => { e.stopPropagation(); e.preventDefault(); fn(); };
  return b;
}
/* JAG-465: attach the "back to the dispatch" link to a delegated user bubble. */
function _whoLink(msgEl, senderSession) {
  const wh = msgEl.querySelector(".who");
  if (!wh) return;
  wh.insertBefore(_xlinkBtn("↗ dispatch", "open the dispatch card in the sender's chat",
    () => _openSessionAt(senderSession, { tool: "dispatch" })),
    wh.querySelector(".copy"));
}
function _scrollToNode(nid) {
  const det = _latestSection(nid) || _chatNodes[nid];
  // 2026-12-14: todo sections are detached records, never in the chat — a node
  // has no chat position to jump to, so there is nothing to align.
  if (!det || !det.isConnected) return false;
  det.open = true;
  _setStick(false);
  const log = $("log");
  if (log) _alignChatNodeTop(log, det);
  det.classList.add("dotflash");
  setTimeout(() => det.classList.remove("dotflash"), 900);
  return true;
}
/* JAG-274: sticky bar = the ACTIVE (doing/blocked) step + its latest activity. */
let _nowLast = "";
function _updateNowBar() {
  _updateTreeTools();   // JAG-427: keep the chat tree controls in sync (cheap)
  const bar = $("nowbar"); if (!bar) return;
  // A "doing" step means a turn is WORKING it. With no turn running it is a
  // leftover — the plan was closed, the process restarted, or the node was ended
  // elsewhere — and pinning the bar on it claims work that is not happening
  // (live 2026-10-30: `A1.n39 (doing)` stayed on screen after the step was done).
  // Only "blocked" is a real state without a running turn.
  const _running = !!(sessionId && runningSessions[sessionId]);
  let n = _activeNodeId && _nodeById(_activeNodeId);
  if (n && n.status === "doing" && !_running) n = null;
  if (!n) {
    const nodes = (typeof planNodes === "function" ? planNodes(graph) : ((graph && graph.nodes) || []));
    n = (_running ? nodes.find(x => x.status === "doing") : null)
        || nodes.find(x => x.status === "blocked") || null;
  }
  if (!n) { bar.hidden = true; return; }
  bar.hidden = false;
  bar.dataset.id = n.id;
  bar.innerHTML = '<span class="nid">' + esc(_todoid(n)) + '</span>' +
    '<span class="nst ' + esc(n.status || "todo") + '">' + esc(n.status || "todo") + '</span>' +
    '<span class="nlbl">' + esc(n.label || "") + '</span>' +
    (_nowLast ? '<span class="nlast">' + esc(_nowLast) + '</span>' : '');
  bar.onclick = () => _scrollToNode(n.id);
}
/* JAG-427: chat todo-group expand / collapse ALL (mirrors the sessions rail ▲/▼).
 * The groups are <details class="tctree"> appended to #log; setting `.open` is enough.
 * A manual expand/collapse is an explicit user intent, so it deliberately overrides
 * the harness's per-node auto-open (which re-opens the active "doing" node on update). */
function _allSeqs() { const l = $("log"); return l ? [...l.querySelectorAll("details.seqgroup")] : []; }
function _allTodos() { return _allSeqs(); }   // 2026-12-14: the foldable level IS the sequential batch (no todo sections in chat anymore)
/* JAG-431g: ⊞/⊟ also drive the "Turn.N" turn groups, not just the batch groups. */
function _allGroups() { const l = $("log"); return l ? [...l.querySelectorAll("details.seqgroup, details.tgroup")] : []; }
/* 2026-12-14 (operator: gradual collapse by levels): the sidebar group button
   walks THREE levels, one nester at a time, so the operator can fold as deep
   as he wants without losing the headers:
   0 expanded       — turns open, batches open (individual cards visible);
   1 batches folded — turns open, every batch CLOSED: Turn.N headers + one
                      summary row per tool run show, the run's cards hidden;
   2 turns folded   — turns CLOSED (batches closed too): only the Turn.N headers
                      with their frozen timers show.
   Successive clicks walk 0 -> 1 -> 2 -> 0. The state is kept per session in
   localStorage (`sf_group_cycle`) and re-applied after every history rebuild
   (`_restoreGroupCycle`). A manual single-group toggle does not move the cycle:
   the next button click still applies the next cycle state to every group. */
const _groupCycleStorageKey = "sf_group_cycle";
const _GROUP_CYCLE_LABELS = [
  "collapse tool sequences — keep Turn.N headers",
  "collapse turns — show only Turn.N headers",
  "expand all turns and sequences",
];
function _groupCycleMap() {
  try {
    const map = JSON.parse(localStorage.getItem(_groupCycleStorageKey) || "{}");
    return map && typeof map === "object" && !Array.isArray(map) ? map : {};
  } catch (e) { return {}; }
}
function _groupCycleState(sid) {
  const map = _groupCycleMap();
  const v = Object.prototype.hasOwnProperty.call(map, sid || "") ? Number(map[sid]) : 0;
  return Number.isFinite(v) ? Math.min(2, Math.max(0, v)) : 0;
}
function _saveGroupCycleState(sid, state) {
  if (!sid) return;
  const map = _groupCycleMap();
  map[sid] = state;
  try { localStorage.setItem(_groupCycleStorageKey, JSON.stringify(map)); } catch (e) {}
}
function _allTurnHeads() { return []; }   // 2026-12-14: no second fold exists anymore
function _applyGroupCycle(state) {
  const seqsOpen = state === 0;
  const turnsOpen = state < 2;
  _allSeqs().forEach(d => { d.open = seqsOpen; });
  const l = $("log");
  if (l) [...l.querySelectorAll("details.tgroup")].forEach(d => { d.open = turnsOpen; });
  _updateTreeTools();
}
/* Called after a history rebuild (10-session-actions, next to
   `_restoreTodoOpenState`): the saved cycle state wins over the per-group ids. */
function _restoreGroupCycle(sid) {
  if (!sid) return false;
  const map = _groupCycleMap();
  if (!Object.prototype.hasOwnProperty.call(map, sid)) return false;
  _applyGroupCycle(_groupCycleState(sid));
  return true;
}
/* d2e58ffba442 (operator): ONE control per job. ⊞/⊟ were the same meaning twice and the eye
   could only CLOSE the reasoning. A single fold toggle and a single eye toggle now
   carry their STATE on the glyph, and `_updateTreeTools` paints both from the real
   DOM — opening ONE group (or one CoT) by hand is reflected at once. The two
   concerns are separate again: collapsing groups no longer hides the reasoning,
   the eye owns that. */
function toggleGroups() {
  const next = (_groupCycleState(sessionId) + 1) % 3;
  _saveGroupCycleState(sessionId, next);
  _applyGroupCycle(next);
}
function toggleThoughts() {
  const l = $("log");
  const all = l ? [...l.querySelectorAll("details.think")] : [];
  const open = all.some(d => d.open);
  all.forEach(d => { d.open = !open; });
  _updateTreeTools();
}
/* JAG-457: the vertical tools bar holds the reveal-session control (visible with an
   open session) plus the todo expand/collapse/title buttons (shown only when groups
   exist). Lives between the chat and the right inspector. */
function _updateTreeTools() {
  const t = $("toolsBar"); if (!t) return;
  const wasHidden = t.hidden;
  // RH-27 (operator, 2026-11-03): only the rail's MID cluster is session-scoped. Its
  // FOOT — settings and the ✨ AI draft — must stay reachable with NO session: settings
  // is how a fresh install gets configured, and the ✨ writes the OPENING message of an
  // empty chat. So the rail itself is never hidden; the session tools inside it are.
  const mid = t.querySelector(".tb-mid");
  if (mid) mid.hidden = !sessionId;
  t.hidden = false;
  // 2026-11-15 (operator: "the sidebar shall not disappear when editor is opened"):
  // the rail is a real 44px flex column and it appears when a session loads — AFTER
  // the boot re-fit. Without a second fit the dock keeps the room the rail needs and
  // the inspector is pushed 44px past the right edge (clipped away). Only the
  // visibility CHANGE re-fits; the routine transcript updates must not.
  if (wasHidden && typeof _settleHandles === "function") _settleHandles();
  const groups = _allGroups();
  t.querySelectorAll("[data-tree-todos]").forEach(b => { b.hidden = !groups.length; });
  // d2e58ffba442: the glyph is the STATE, the name is the ACTION (one control, one name).
  // 2026-12-14: the name is the NEXT cycle step — state 0 (expanded) collapses
  // the sequences, state 1 collapses the turns, state 2 expands everything.
  const gState = _groupCycleState(sessionId);
  const gBtn = t.querySelector('[data-call="toggleGroups"]');
  if (gBtn) {
    gBtn.classList.toggle("is-open", gState === 0);
    const gl = _GROUP_CYCLE_LABELS[gState];
    gBtn.title = gl; gBtn.setAttribute("aria-label", gl);
  }
  const thinks = $("log") ? [...$("log").querySelectorAll("details.think")] : [];
  const tShown = thinks.some(d => d.open);
  const tBtn = t.querySelector('[data-call="toggleThoughts"]');
  if (tBtn) {
    tBtn.hidden = !thinks.length;
    tBtn.classList.toggle("is-off", !tShown);
    const tl = tShown ? "hide every thought block"
                      : "show every thought block";
    tBtn.title = tl; tBtn.setAttribute("aria-label", tl);
  }
}
/* 2026-11-03 (operator): the rail shows the two PENDING STATES that otherwise require
   hunting through panels. `_setRailBadge` is the one place a rail count is painted:
   chip value + the number inside the control's accessible name (a screen reader must
   hear "3 pending", not "button"). Zero collapses the chip — never an empty slot. */
function _setRailBadge(btnId, n) {
  const btn = document.getElementById(btnId);
  if (!btn) return;
  const chip = btn.querySelector(".tb-badge");
  const base = btn.dataset.label || btn.getAttribute("aria-label") || "";
  if (chip) { chip.textContent = n > 99 ? "99+" : String(n || 0); chip.hidden = !n; }
  // axe (2026-11-07): the count must NOT sit in parentheses — `label-content-name-mismatch`
  // strips parenthetical text before comparing, so "(5 pending)" read as a mismatch while
  // the visible chip said 5. A comma form keeps the number in the name.
  btn.setAttribute("aria-label", n ? base + ", " + n + " pending" : base);
}
/* Open one inspector section ON SCREEN — the drawer rules live in CSS, so the class is
   what makes it visible on a narrow viewport; on desktop the panel is only collapsed. */
function _railOpenInsp(name) {
  if (_vw() <= 1100) {
    if (!document.body.classList.contains("show-right")) _toggleMobileDrawer("right");
  } else if (document.body.classList.contains("collapsed-right")) {
    document.body.classList.remove("collapsed-right");
  }
  const sec = document.querySelector('#inspector section[data-insp="' + name + '"]');
  if (!sec) return null;
  const body = sec.querySelector(".insp-body");
  if (body && body.hidden) toggleInsp(name);
  sec.scrollIntoView({ block: "center" });   // a7231e0c1e17: center, not "just visible"
  return sec;
}
function openChanges() {
  // 2026-11-03: the section KEY is `files` (its header word is "Workspace") — the
  // first draft opened `data-insp="workspace"`, which does not exist, so the list
  // was fetched and never shown.
  // 2026-11-15 (operator): "the side bars button relevant to the RH panel (opening
  // them) when re-clicked shall collapse their objects in RH panel". This button and
  // `openApprovals` were the only rail controls that opened unconditionally, so a
  // second click did nothing; both now use the same two-way helper as the jumps.
  if (!_railToggleInsp("files")) return;
  loadEdits();
  const box = $("editsList");
  if (box) box.scrollIntoView({ block: "nearest" });
}
function openApprovals() {
  if (!_railToggleInsp("approvals")) return;
  loadApprovals();
}
/* 2026-11-21 (operator): "approvals shall open the settings → Tools & approvals menu,
   focused on the specific approval part, scrolled to". The `approvals: <mode>` chip
   reports the MODE, so clicking it lands on the control that SETS that mode —
   Settings ▸ Tools & approvals ▸ "Approval mode" — scrolled to and flashed. It is
   NOT the Permissions page (a different fact, which never sets the mode) and NOT the
   pending-decisions inbox (that is the rail's #apprBtn → `openApprovals`). */
function openApprovalSettings() {
  openSettings("tools");
  // the Tools & approvals panel paints from an async fetch — wait for the row, then
  // scroll to it, flash it and move focus to its control.
  let n = 0;
  const tick = () => {
    const row = $("apModeRow");
    if (row) {
      try { row.scrollIntoView({ block: "center" }); } catch (_) {}
      row.classList.remove("flash-hit");
      void row.offsetWidth;                 // restart the animation
      row.classList.add("flash-hit");
      const b = row.querySelector('button[data-pol="mode"]');
      if (b) { try { b.focus({ preventScroll: true }); } catch (_) {} }
      return;
    }
    if (n++ < 60) setTimeout(tick, 60);
  };
  tick();
}
/* ONE helper for every rail button that targets an Inspector section (2026-11-15):
   closed -> open + centre (`_railOpenInsp`), open -> collapse in place. Re-clicking a
   rail button is now the way BACK from the panel it opened, on desktop and phone. */
function _railToggleInsp(name) {
  const sec = _inspSecOf(name);
  const body = sec && sec.querySelector(".insp-body");
  if (sec && body && !body.hidden) { _inspJumpToggle(name); return false; }
  _railOpenInsp(name);
  return true;
}
let cursorEl = null;

// M3: module exports
export { _chatNodes, _chatData, _chatSections, _activeScope, _activeNodeId, _sysInjectEl, _turnGroup, _turnN, _threadGroups, _turnGroupKids, _turnGroupClose, _turnGroupMeta, _turnGroupPaint, _turnGroupNew, _turnGroupAppend, _turnGroupAppendWithTurn, _shortTok, _cmpStr, _headGroup, _headGroupClose, loadThreadTitles, _normTxt, _turnGroupReqText, applyThreadTitles, rewindTurnGroup, nameThreads, _scope, _nodeById, _queueHistoryGraphEvent, _flushHistoryGraphEvents, _atNode, _openSection, _logAppend, _isSeqWork, _seqLabel, _seqPaint, _seqAppend, _placeWork, _latestSection, _alignChatNodeTop, _alignElTop, _findLastIn, _openSessionAt, _xlinkBtn, _whoLink, _scrollToNode, _nowLast, _updateNowBar, _allSeqs, _allTodos, _allGroups, _allTurnHeads, _groupCycleStorageKey, _GROUP_CYCLE_LABELS, _groupCycleMap, _groupCycleState, _saveGroupCycleState, _applyGroupCycle, _restoreGroupCycle, toggleGroups, toggleThoughts, _updateTreeTools, _setRailBadge, _railOpenInsp, openChanges, openApprovals, openApprovalSettings, _railToggleInsp, cursorEl, _setActiveNodeId, _setActiveScope, _setChatNodes, _setChatData, _setChatSections, _setTurnGroup, _setTurnN, _setTurnNBase, _setNowLast, _setSysInjectEl, setCursorEl};
// M3: exported setters — imported bindings are immutable, so cross-module writers
// reassign through these. Each returns the value, keeping `a = b = c` chains identical.
function _setActiveNodeId(v) { _activeNodeId = v; return v; }
function _setActiveScope(v) { _activeScope = v; return v; }
function _setChatNodes(v) { _chatNodes = v; return v; }
function _setChatData(v) { _chatData = v; return v; }
function _setChatSections(v) { _chatSections = v; return v; }
function _setTurnGroup(v) { _turnGroup = v; return v; }
function _setTurnN(v) { _turnN = v; return v; }
/* 2026-12-28 (operator: chat window): seed the turn-number base for a windowed
   transcript. Called right after `_resetChatTree()` (which zeroes it with `_turnN`)
   on every load, with the server's `turn_base`. */
function _setTurnNBase(v) { _turnNBase = v; return v; }
function _setNowLast(v) { _nowLast = v; return v; }
function _setSysInjectEl(v) { _sysInjectEl = v; return v; }
function setCursorEl(v) { cursorEl = v; return v; }

// M3: window exposure (dispatcher/inline targets) — the delegated dispatcher
// (_bindInlineActions: data-call/data-change/data-key-fn) and the remaining inline
// on* handlers resolve on window; classic-script top-level functions used to be globals.
Object.assign(window, { nameThreads, openApprovalSettings, openApprovals, openChanges, toggleGroups, toggleThoughts });
