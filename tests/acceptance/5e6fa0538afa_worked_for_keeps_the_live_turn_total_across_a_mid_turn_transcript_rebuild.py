#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract ('worked for' keeps the LIVE turn's total across a mid-turn rebuild) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""5e6fa0538afa — 'worked for' keeps the LIVE turn's total across a mid-turn rebuild

WHY (operator, 2026-12-16): *"il worked for è rotto: non si resetta mentre live in
run si resetta … anche se il turno è lo stesso"*. Screenshot: the Turn.N header of a
turn that had been running for minutes read "WORKED FOR 6.0S".

Measured in the shipped source before the fix: a transcript REBUILD runs while the
turn is STILL WORKING — a mid-turn compaction publishes `context.compact`
(`core/httpapi.py` `compact_session`, driven by `agent._midturn_compact`) and the
WebUI handler does `$("log").innerHTML = ""; _resetChatTree(); loadHistory();`.
`_resetChatTree` (05-transcript.js) zeroes `_turnT0`/`_turnElapsed`/`_turnCounts` and
detaches `_turnHeadEl`, then the replay re-arms `_turnStart` at the LIVE turn's own
prompt — and the 2026-12-16 guard (`_historyReplaySession !== sessionId`) is OFF
during a replay, so the clock restarted at 0 for the very turn the operator watched.

The invariant pinned here: the clock of an OPEN turn survives a DOM rebuild — it is
held before the tree is thrown away and put back on the rebuilt header — while a
rebuild for ANOTHER session never adopts it.

Run: python3 tests/acceptance/5e6fa0538afa_worked_for_keeps_the_live_turn_total_across_a_mid_turn_transcript_rebuild.py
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
TRANS = _read("webui", "assets", "app", "05-transcript.js")
SESS = _read("webui", "assets", "app", "10-session-actions.js")

# --- A: the hold is taken where the clock is destroyed, returned where it is rebuilt
_i = TRANS.index("function _resetChatTree()")
_reset = TRANS[_i:TRANS.index("\n}", _i)]
check("A1 _resetChatTree HOLDS the live clock before it zeroes _turnT0",
      "_turnClockHold();" in _reset
      and _reset.index("_turnClockHold();") < _reset.index("_setTurnT0(0)"),
      "the rebuild would lose the running turn's start time")

_i = SESS.index("async function loadHistory()")
_load = SESS[_i:]
check("A2 loadHistory RELEASES the held clock on the rebuilt transcript",
      "_turnClockRelease(_historySid);" in _load,
      "the rebuilt header would keep the replay's 0s clock")

_i = CARDS.index("function _turnStart(anchor) {")
_start = CARDS[_i:CARDS.index("\n}", _i)]
check("A3 _turnStart records the session the open clock belongs to",
      "_liveTurnSid = sessionId;" in _start,
      "a rebuild of another session could adopt this clock")

check("A4 _turnClockRelease refuses a foreign session and a replay with no open turn",
      "h.sid !== sid" in CARDS and "!_turnT0" in CARDS,
      "the release has no ownership guard")

# --- B: EXECUTED invariant --------------------------------------------------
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
let NOW = 1000000;
Date.now = () => NOW;
let _intervals = [];
global.setInterval = function (fn, ms) { const id = { fn: fn, ms: ms, dead: false }; _intervals.push(id); return id; };
global.clearInterval = function (id) { if (id) id.dead = true; };
let _turnT0 = 0, _turnElapsed = 0, _turnTimer = null, _turnHeadEl = null;
let _turnCounts = {}, _turnCards = [], _citeIndex = {}; let _turnAnchor = null;
let _sayWork = false; let _historyReplaySession = null; let sessionId = "S1";
let _turnN = 0, _turnGroup = null, _activeNodeId = null, _activeScope = null;
let _chatNodes = {}, _chatSections = {}, _chatData = new Map(), graph = null;
let _turnHold = null, _liveTurnSid = null;
let _turnOrigins = {};
const _TALLY_LABEL = { read: ["file read", "files read"], edit: ["file edited", "files edited"],
  list: ["folder listed", "folders listed"], search: ["search", "searches"],
  cmd: ["command", "commands"], web: ["web search", "web searches"],
  open: ["page opened", "pages opened"], delegate: ["delegation", "delegations"], other: ["step", "steps"] };
const _nodeIds = () => ""; const _wireJobChips = () => {}; const _attr = s => String(s);
function _nodeDepth() { return 0; }
function _logParent() { return $("log"); }
function _updateNowBar() {}
const _turnDurLabel = eval("(" + (grab(trans, "_turnDurLabel") || "function(s){return String(s)}") + ")");
for (const n of ["_toolClass", "_turnStart", "_turnHeadPing", "_turnKids", "_turnTallyText", "_turnPaint",
                 "_turnBump", "_turnEnd", "_turnBegin", "_turnClockHold", "_turnClockRelease"]) {
  const body = grab(src, n); if (body) eval(body);
}
for (const n of ["_turnGroupMeta", "_turnGroupPaint", "_turnGroupNew", "_turnGroupAppend",
                 "_turnGroupAppendWithTurn", "_turnGroupKids", "_turnGroupClose"]) {
  const body = grab(todos, n); if (body) eval(body);
}
const out = {};
function mkMsg(cls) { const d = document.createElement("div"); d.className = cls; return d; }

// --- the LIVE turn: opens at the operator's prompt, counts one tool, runs 6s
const bubA = mkMsg("msg user"); _turnGroupAppend(bubA);
_turnStart(bubA); _turnGroupAppendWithTurn(); _turnBump("fs.read");
const t0Live = _turnT0;
NOW += 6000;

// --- MID-TURN REBUILD: what the compaction handler + `_resetChatTree` do
_turnClockHold();
_turnHeadEl = null; _turnT0 = 0; _turnElapsed = 0; _turnCounts = {}; _turnCards = [];
if (_turnTimer) { clearInterval(_turnTimer); _turnTimer = null; }
_turnN = 0; _turnGroup = null;

// --- the REPLAY of the same session re-arms `_turnStart` at the live prompt
_historyReplaySession = sessionId;
const bubB = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubB);
_turnStart(bubB); _turnGroupAppendWithTurn(); _turnBump("fs.read");
NOW += 1000;
_historyReplaySession = null;
out.released = _turnClockRelease(sessionId);
_turnPaint();
const gs = log._children.filter(c => c._has("tgroup"));
out.totalText = gs[gs.length - 1].querySelector(".twork").textContent;
out.t0Restored = (_turnT0 === t0Live);
out.timerAlive = (_turnTimer !== null);
NOW += 4000;                       // 11s total — the header must keep counting on
_turnPaint();
out.afterText = gs[gs.length - 1].querySelector(".twork").textContent;

// --- a rebuild of ANOTHER session must never adopt the live clock
_turnClockHold();                  // a hold is pending for S1
const before = _turnT0;
out.foreignRefused = (_turnClockRelease("S2") === false) && (_turnT0 === before);
out.holdSurvivesForeign = (_turnHold !== null);   // the owner's clock is never destroyed

// --- a rebuild with NO turn open holds nothing
_turnT0 = 0; _turnHold = null; _liveTurnSid = null;
_turnClockHold();
out.noTurnHold = (_turnHold === null) && (_turnClockRelease(sessionId) === false);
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
        try:
            os.unlink(jsfile)
        except OSError:
            pass
    check("B0 the timer harness ran", "totalText" in J,
          (getattr(p, "stderr", "") or getattr(p, "stdout", "") or "")[:300])
    check("B1 the rebuilt header keeps the LIVE turn's TOTAL (6s before + 1s after the rebuild)",
          J.get("totalText") == "Worked for 7.0s" and J.get("t0Restored") is True,
          "%s t0=%s" % (J.get("totalText"), J.get("t0Restored")))
    check("B2 the clock keeps counting on from that total",
          J.get("afterText") == "Worked for 11.0s" and J.get("timerAlive") is True,
          "%s timer=%s" % (J.get("afterText"), J.get("timerAlive")))
    check("B3 a rebuild of ANOTHER session never adopts — nor destroys — the live clock",
          J.get("foreignRefused") is True and J.get("holdSurvivesForeign") is True,
          "refused=%s survives=%s" % (J.get("foreignRefused"), J.get("holdSurvivesForeign")))
    check("B4 a rebuild with no turn open holds nothing",
          J.get("noTurnHold") is True, str(J.get("noTurnHold")))
else:
    check("B0 the timer harness ran", False, "node is not available — the executed half did not run")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
