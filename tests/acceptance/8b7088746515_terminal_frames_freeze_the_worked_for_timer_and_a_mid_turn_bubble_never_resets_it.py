#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (terminal frames freeze the worked-for timer and a mid-turn bubble never resets it) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""8b7088746515 — terminal frames freeze the worked-for timer and a mid-turn bubble never resets it

WHY (operator, 2026-12-16): *"'worked for' in chat thread erroneous continues timing
after end of turn. it seems it resets also i want the time total the turn spent when
was running. diagnose and fix."* Measured in the shipped source before the fix:

  * `_turnEnd` (04-toolcards.js) is the ONLY place that clears the 1s
    `setInterval(_turnPaint)` and freezes the header, and it was reached only from
    `chat.final`, `chat.done` and the history replay. A turn that ended on a
    TERMINAL path — `chat.error`, `chat.stream.end`, `endStream()`, the feed's
    `_feedTerminal`, `turn.stalled` — left the interval running for ever: the
    header kept counting after the turn was over.
  * `_turnStart` (04-toolcards.js) unconditionally zeroed `_turnT0`/`_turnElapsed`/
    `_turnCounts`, and `who()` (03-pwa.js) calls it for ANY user bubble carrying
    `rawText` — so a mid-turn steer/echo bubble zeroed the clock of the turn it was
    steered INTO (the observed "resets").

The invariant pinned here: EVERY terminal frame freezes the open turn at the TOTAL
time it ran (server `duration_s` when present, else `Date.now() - _turnT0` at freeze
time), the interval is cleared, a second terminal frame is idempotent, a mid-turn
bubble never zeroes the clock, and a genuinely NEW turn still gets its own header.

Run: python3 tests/acceptance/8b7088746515_terminal_frames_freeze_the_worked_for_timer_and_a_mid_turn_bubble_never_resets_it.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


CARDS = _read("webui", "assets", "app", "04-toolcards.js")
FEED = _read("webui", "assets", "app", "15-feed.js")

# --- A: every TERMINAL frame is wired to the ONE freeze ---------------------
_i = CARDS.index("function _turnStart(anchor) {")
_start = CARDS[_i:CARDS.index("\n}", _i)]
check("A1 _turnStart refuses to re-zero a turn that is already open",
      "if (_turnT0 && _historyReplaySession !== sessionId) return false;" in _start
      and _start.index("if (_turnT0 && _historyReplaySession !== sessionId) return false;")
      < _start.index("_turnT0 = _o ? _o * 1000 : Date.now();"),
      "a mid-turn bubble can still zero _turnT0/_turnCounts")

_i = CARDS.index("function endStream() {")
_endstream = CARDS[_i:CARDS.index("\n}", _i)]
# ai:3:0 (review): pin the EXACT call, not a bare `_turnEnd(` that a commented-out
# or dead call would satisfy.
check("A2 endStream() freezes the turn (covers the SSE error/done + lost-stream paths)",
      "_turnEnd();" in _endstream,
      "endStream tears the stream down without freezing the header")

_i = FEED.index("const _feedTerminal = e => {")
_feedterm = FEED[_i:FEED.index('es.addEventListener("chat.error", _feedTerminal)', _i)]
check("A3 the feed's _feedTerminal (chat.error / chat.stream.end) freezes the turn",
      "_turnEnd(d.duration_s);" in _feedterm,
      "a failed turn leaves the interval running for ever")

_i = FEED.index('es.addEventListener("turn.stalled"')
_stalled = FEED[_i:FEED.index('es.addEventListener("job.finished"', _i)]
check("A4 turn.stalled freezes the turn it declares over",
      "_turnEnd();" in _stalled,
      "a stalled turn keeps counting")

# ai:3:2 (review): the name must describe what is ACTUALLY pinned — the guard was
# kept for a LIVE turn and deliberately relaxed so a replay freezes its own turn.
check("A5 the 2026-12-15 replay guard still protects a LIVE turn",
      "if (fromClock === false && _turnT0 && _historyReplaySession !== sessionId) return;" in CARDS,
      "a history/replay fill could kill a live timer again")
# ai:0:0 (review): the mid-turn bubble must never be dropped — the append is
# UNCONDITIONAL and only the header PING is gated on `_turnStart` having started a
# turn. Pinned so a future edit cannot fold the bubble into the gate.
check("A7 the mid-turn bubble is appended unconditionally (only the ping is gated)",
      "_turnGroupClose(); _turnGroupAppend(d, chapter);" in _read("webui", "assets", "app", "03-pwa.js")
      and "if (rawText != null && _turnStart(d)) _turnGroupAppendWithTurn();" in _read("webui", "assets", "app", "03-pwa.js"),
      "the mid-turn bubble could be dropped with the gated ping")
check("A6 _turnEnd still FREEZES and DETACHES the finished turn",
      "_turnHeadEl.classList.add(\"frozen\");" in CARDS
      and "_turnHeadEl = null; _turnAnchor = null;" in CARDS
      and "_turnT0 = 0;" in CARDS,
      "freeze/detach wiring missing")

# --- B: EXECUTED invariant — freeze total, idempotence, no mid-turn reset ----
JS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const trans = fs.readFileSync(process.argv[3], "utf8");
const todos = fs.readFileSync(process.argv[4], "utf8");
function grab(source, name) {
  const i = source.indexOf("function " + name + "(");
  if (i < 0) return null;
  let d = 0, seen = false;
  for (let k = source.indexOf("{", i); k < source.length; k++) {
    if (source[k] === "{") { d++; seen = true; }
    else if (source[k] === "}") { d--; if (seen && !d) return source.slice(i, k + 1); }
  }
  return null;
}
let _idSeq = 0;
function El(tag) {
  this.tagName = String(tag).toUpperCase(); this._id = ++_idSeq; this._children = [];
  this.parentNode = null; this.dataset = {}; this._class = ""; this._attrs = {};
  this._text = ""; this._html = ""; this.open = false; this.style = {};
}
Object.defineProperty(El.prototype, "className", { get() { return this._class; }, set(v) { this._class = String(v); } });
Object.defineProperty(El.prototype, "classList", { get() {
  const self = this; const set = () => new Set(self._class.split(/\s+/).filter(Boolean));
  return { add() { const s = set(); for (const c of arguments) s.add(c); self._class = [...s].join(" "); },
    remove() { const s = set(); for (const c of arguments) s.delete(c); self._class = [...s].join(" "); },
    contains(c) { return set().has(c); },
    toggle(c, force) { const s = set(); const on = (force === undefined) ? !s.has(c) : !!force; if (on) s.add(c); else s.delete(c); self._class = [...s].join(" "); return on; } };
} });
Object.defineProperty(El.prototype, "innerHTML", { get() { return this._html; }, set(v) { this._html = String(v); this._children = []; this._parse(String(v)); } });
Object.defineProperty(El.prototype, "children", { get() { return this._children; } });
Object.defineProperty(El.prototype, "textContent", { get() {
  if (this._children.length) return this._children.map(c => c.textContent).join("");
  return this._text; }, set(v) { this._text = String(v); this._children = []; } });
El.prototype._parse = function (html) {
  const re = /<(\/?)([a-zA-Z0-9]+)([^>]*?)(\/?)>/g; const stack = [this]; let m;
  while ((m = re.exec(html))) {
    const closing = m[1] === "/", tag = m[2], attrs = m[3] || "", selfClose = m[4] === "/";
    if (closing) { if (stack.length > 1) stack.pop(); continue; }
    const el = new El(tag); const cm = /class="([^"]*)"/.exec(attrs); if (cm) el._class = cm[1];
    stack[stack.length - 1]._children.push(el); el.parentNode = stack[stack.length - 1];
    if (!selfClose) stack.push(el);
  }
};
El.prototype.appendChild = function (c) { c.parentNode = this; this._children.push(c); return c; };
El.prototype.insertBefore = function (c, ref) { c.parentNode = this; const i = ref ? this._children.indexOf(ref) : -1; if (i < 0) this._children.push(c); else this._children.splice(i, 0, c); return c; };
El.prototype.remove = function () { if (this.parentNode) { const i = this.parentNode._children.indexOf(this); if (i >= 0) this.parentNode._children.splice(i, 1); this.parentNode = null; } };
El.prototype.setAttribute = function (k, v) { this._attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return this._attrs[k]; };
El.prototype._has = function (cls) { return this._class.split(/\s+/).includes(cls); };
El.prototype._all = function () { const out = []; const walk = n => n._children.forEach(c => { out.push(c); walk(c); }); walk(this); return out; };
El.prototype.querySelector = function (sel) { const cs = sel.split(".").filter(Boolean); const r = this._all().filter(e => cs.every(c => e._has(c))); return r[0] || null; };
El.prototype.querySelectorAll = function (sel) {
  const groups = sel.split(",").map(s => s.trim().split(".").filter(Boolean));
  return this._all().filter(e => groups.some(cs => cs.length && cs.every(c => e._has(c))));
};
Object.defineProperty(El.prototype, "isConnected", { get() { let n = this; while (n) { if (n._connected) return true; n = n.parentNode; } return false; } });
Object.defineProperty(El.prototype, "nextElementSibling", { get() { const p = this.parentNode; if (!p) return null; const i = p._children.indexOf(this); return p._children[i + 1] || null; } });
const log = new El("div"); log.id = "log"; log._connected = true;
function _scanAll() { const out = []; const walk = n => n._children.forEach(c => { out.push(c); walk(c); }); walk(log); return out; }
global.document = { createElement: t => new El(t), querySelectorAll: sel => {
  const target = sel.trim().split(/\s+/).pop(); const cls = target.split(".").filter(Boolean);
  return _scanAll().filter(e => cls.every(c => e._has(c))); } };
function $(id) { return id === "log" ? log : null; }
// A controllable clock: the pin must prove the FROZEN total, so time is advanced
// by hand and the interval is never really scheduled.
let NOW = 1000000;
Date.now = () => NOW;
let _intervals = [];
global.setInterval = function (fn, ms) { const id = { fn: fn, ms: ms, dead: false }; _intervals.push(id); return id; };
global.clearInterval = function (id) { if (id) id.dead = true; };
let _turnT0 = 0, _turnElapsed = 0, _turnTimer = null, _turnHeadEl = null;
let _turnCounts = {}, _turnCards = [], _citeIndex = {}; let _turnAnchor = null;
let _turnOrigins = {};
let _sayWork = false; let _historyReplaySession = null; let sessionId = "S1";
let _turnN = 0, _turnGroup = null, _activeNodeId = null, _activeScope = null;
let _chatNodes = {}, _chatSections = {}, _chatData = new Map(), graph = null;
const _TALLY_LABEL = { read: ["file read", "files read"], edit: ["file edited", "files edited"],
  list: ["folder listed", "folders listed"], search: ["search", "searches"],
  cmd: ["command", "commands"], web: ["web search", "web searches"],
  open: ["page opened", "pages opened"], delegate: ["delegation", "delegations"], other: ["step", "steps"] };
const _nodeIds = () => ""; const _wireJobChips = () => {}; const _attr = s => String(s);
function _nodeDepth() { return 0; }
function _logParent() { return $("log"); }
function _updateNowBar() {}
const _turnDurLabel = eval("(" + (grab(trans, "_turnDurLabel") || "function(s){return String(s)}") + ")");
for (const n of ["_toolClass", "_turnStart", "_turnHeadPing", "_turnKids", "_turnTallyText", "_turnPaint", "_turnBump", "_turnEnd", "_turnBegin"]) {
  const body = grab(src, n); if (body) eval(body);
}
for (const n of ["_turnGroupMeta", "_turnGroupPaint", "_turnGroupNew", "_turnGroupAppend", "_turnGroupKids", "_turnGroupClose"]) {
  const body = grab(todos, n); if (body) eval(body);
}
const out = {};
function mkMsg(cls) { const d = document.createElement("div"); d.className = cls; return d; }

// --- turn 1: opens at the user bubble, counts one tool, then a MID-TURN bubble
const bubA = mkMsg("msg user"); _turnGroupAppend(bubA);
_turnStart(bubA); _turnHeadPing(); _turnBump("fs.read");
out.t1HasTimer = _turnTimer !== null;
NOW += 7000;
const t0Before = _turnT0, elBefore = _turnElapsed, countsBefore = _turnCounts.read;
// the mid-turn steer/echo bubble, exactly as `who()` paints it: the append is
// UNCONDITIONAL, only the header ping is gated on `_turnStart` having started one.
const midBub = mkMsg("msg user");
_turnGroupAppend(midBub);
if (_turnStart(midBub)) _turnHeadPing();
out.midBubbleInDom = (midBub.parentNode !== null);
out.midTurnT0Kept = (_turnT0 === t0Before);
out.midTurnElapsedKept = (_turnElapsed === elBefore);
out.midTurnCountsKept = (_turnCounts.read === countsBefore);

// --- a TERMINAL frame with NO server duration: freeze at the wall-clock TOTAL
NOW += 3000;                     // 10s of turn
_turnEnd();
const g1 = log._children.filter(c => c._has("tgroup"))[0];
const txt1 = g1.querySelector(".twork").textContent;
out.frozenText = txt1;
out.frozenClass = g1._has("frozen");
out.timerCleared = (_turnTimer === null);
out.t0Zeroed = (_turnT0 === 0);
out.headDetached = (_turnHeadEl === null);
out.liveIntervals = _intervals.filter(i => !i.dead).length;

// --- idempotence: a SECOND terminal frame must not re-time a frozen header
NOW += 60000;
_turnEnd();
out.secondEndText = g1.querySelector(".twork").textContent;
out.secondEndSame = (out.secondEndText === txt1);
// and the frozen header can never tick again, even if a stale paint runs
_intervals.filter(i => !i.dead).forEach(i => i.fn());
_turnPaint();
out.paintAfterFreeze = g1.querySelector(".twork").textContent;
out.paintAfterFreezeSame = (out.paintAfterFreeze === txt1);

// --- a genuinely NEW turn (after the freeze) gets its OWN header + total
const bubB = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubB);
_turnStart(bubB); _turnHeadPing();
NOW += 4000;
_turnEnd();
const gs = log._children.filter(c => c._has("tgroup"));
out.turns = gs.length;
out.t1AfterT2 = gs[0] ? gs[0].querySelector(".twork").textContent : null;
out.t2Text = gs[1] ? gs[1].querySelector(".twork").textContent : null;
out.t2Frozen = gs[1] ? gs[1]._has("frozen") : false;

// --- ai:2:4 (review): the two riskiest NEW edges, executed.
// (a) a terminal frame carrying a SERVER duration wins over the wall clock
const bubC = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubC);
_turnStart(bubC); _turnHeadPing();
NOW += 2000;                       // 2s of wall clock...
_turnEnd(42);                      // ...but the server says the turn took 42s
const g3 = log._children.filter(c => c._has("tgroup"))[2];
out.serverDurText = g3 ? g3.querySelector(".twork").textContent : null;

// (b) the REPLAY branch freezes its OWN replayed turn (it used to tick for ever)
_historyReplaySession = sessionId;
const bubD = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubD);
_turnStart(bubD); _turnHeadPing();
NOW += 5000;
_turnEnd(7, false);                // the replay path passes fromClock === false
const g4 = log._children.filter(c => c._has("tgroup"))[3];
out.replayText = g4 ? g4.querySelector(".twork").textContent : null;
out.replayFrozen = g4 ? g4._has("frozen") : false;
out.replayTimerCleared = (_turnTimer === null);
_historyReplaySession = null;

// (c) ...and the 2026-12-15 guard STILL protects a live turn from a replay fill
const bubE = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubE);
_turnStart(bubE); _turnHeadPing();
NOW += 9000;
_turnEnd(3, false);                // a replay fill while a live turn is open
out.liveGuardKept = (_turnT0 !== 0) && (_turnTimer !== null);
_turnEnd();                        // the REAL terminal frame still freezes
const g5 = log._children.filter(c => c._has("tgroup"))[4];
out.liveTotalText = g5 ? g5.querySelector(".twork").textContent : null;
console.log(JSON.stringify(out));
"""

if shutil.which("node"):
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(JS)
        jsfile = f.name
    p = None
    try:
        p = subprocess.run(["node", jsfile,
                            os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
                            os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"),
                            os.path.join(REPO, "webui", "assets", "app", "02-chat-todos.js")],
                           capture_output=True, text=True, timeout=60)
        J = json.loads((p.stdout or "").strip() or "{}")
    except (ValueError, subprocess.SubprocessError):
        J = {}
    finally:
        # ai:2:2 (review): never leak the temp harness file.
        try:
            os.unlink(jsfile)
        except OSError:
            pass
    check("B0 the timer harness ran", "turns" in J,
          (getattr(p, "stderr", "") or getattr(p, "stdout", "") or "")[:300])
    check("B1 a mid-turn bubble does NOT zero _turnT0/_turnElapsed/_turnCounts",
          J.get("midTurnT0Kept") is True and J.get("midTurnElapsedKept") is True
          and J.get("midTurnCountsKept") is True,
          "t0=%s elapsed=%s counts=%s" % (J.get("midTurnT0Kept"), J.get("midTurnElapsedKept"),
                                          J.get("midTurnCountsKept")))
    check("B2 a terminal frame freezes the header at the TOTAL time the turn ran",
          J.get("frozenText") == "Worked for 10.0s" and J.get("frozenClass") is True,
          str(J.get("frozenText")) + " frozen=" + str(J.get("frozenClass")))
    check("B7 the mid-turn bubble is still painted (only the header ping is gated)",
          J.get("midBubbleInDom") is True, str(J.get("midBubbleInDom")))
    check("B8 a server duration_s wins over the wall clock at freeze",
          J.get("serverDurText") == "Worked for 42.0s", str(J.get("serverDurText")))
    check("B9 the REPLAY branch freezes its own replayed turn (never ticks)",
          J.get("replayText") == "Worked for 7.0s" and J.get("replayFrozen") is True
          and J.get("replayTimerCleared") is True,
          "%s frozen=%s cleared=%s" % (J.get("replayText"), J.get("replayFrozen"),
                                       J.get("replayTimerCleared")))
    check("B10 a replay fill still cannot kill a LIVE turn, which then freezes at its total",
          J.get("liveGuardKept") is True and J.get("liveTotalText") == "Worked for 9.0s",
          "kept=%s text=%s" % (J.get("liveGuardKept"), J.get("liveTotalText")))
    check("B3 the interval is cleared and the finished turn is detached",
          J.get("timerCleared") is True and J.get("t0Zeroed") is True
          and J.get("headDetached") is True and J.get("liveIntervals") == 0,
          "timer=%s t0=%s head=%s live=%s" % (J.get("timerCleared"), J.get("t0Zeroed"),
                                              J.get("headDetached"), J.get("liveIntervals")))
    check("B4 a second terminal frame is idempotent (no re-time)",
          J.get("secondEndSame") is True, str(J.get("secondEndText")))
    check("B5 the frozen header never ticks again",
          J.get("paintAfterFreezeSame") is True, str(J.get("paintAfterFreeze")))
    check("B6 a NEW turn after the freeze gets its OWN header with its OWN total",
          J.get("turns") == 2 and J.get("t2Text") == "Worked for 4.0s" and J.get("t2Frozen") is True
          and J.get("t1AfterT2") == "Worked for 10.0s",
          "turns=%s t2=%s t1=%s" % (J.get("turns"), J.get("t2Text"), J.get("t1AfterT2")))
else:
    # ai:3:1 (review): a skipped executed half must never look like a pass.
    check("B0 the timer harness ran", False, "node is not available — the executed half did not run")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
