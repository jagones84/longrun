#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a new turn gets its own worked-for header and a finished turn is frozen and never re-timed) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""30e1912d76ac — a new turn gets its own worked-for header and a finished turn is frozen and never re-timed

WHY (operator, 2026-12-14): *"the 'worked for XX seconds' on chat thread reset …
shall not once run cannot reset. reset means another session turn has started? …
in that case a NEW 'worked for' object shall be created in chat session!!! not
remain the same and reset time"*. Measured before the fix: in ONE session, an
operator turn ends with a frozen "Worked for 30s" header; a following CONTINUATION
turn (a verifier/job/nudge CONTINUE with no operator message, so no `_turnStart`)
then adopted that SAME fold — the transcript held ONE header and `_turnEnd` wrote
the continuation's duration into it ("Worked for 5.0s"), i.e. the row the operator
saw RESET instead of a second row appearing.

The invariant pinned here: a turn object is FROZEN and DETACHED at `_turnEnd`
(module state stops pointing at it), and a later turn ALWAYS creates its own fold,
anchored at its own user bubble, in chronological position. `chat.run` is the one
turn boundary that `_turnBegin` uses to give a foreign/continuation turn its header.

Run: python3 tests/acceptance/30e1912d76ac_a_new_turn_gets_its_own_worked_for_header_and_a_finished_turn_is_frozen_and_never_re_timed.py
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
SEND = _read("webui", "assets", "app", "08-slash-send.js")
FEED = _read("webui", "assets", "app", "15-feed.js")

# --- A: the single-tree invariant is wired into the real state machine -----
# 2026-12-14 SUPERSEDE (operator: one header per turn — the Turn.N group IS the
# turn, the Worked-for timer lives in its header): the separate `details.turnhead`
# fold is gone. The checks below replace the old fold checks (A1/A2 verified the
# fold's freeze+detach and its creation); the detach/freeze semantics they proved
# are preserved verbatim (`_turnHeadEl = null; _turnAnchor = null;` + `.frozen`).
TODOS = _read("webui", "assets", "app", "02-chat-todos.js")
check("A1 one header per turn: the Turn.N summary carries the timer slots",
      '<span class="twork"></span><span class="tally"></span>' in TODOS,
      "the group summary has no timer slots")
check("A2 no second fold is ever created",
      'className = "turnhead"' not in CARDS and 'class="turnhead"' not in CARDS
      and "turn-kids" not in CARDS,
      "a turnhead fold is still created somewhere")
check("A3 the timer binds to the turn's OWN group (never the compacted head)",
      "_turnHeadEl = _turnGroup" in CARDS
      and '!_turnGroup.classList.contains("head")' in CARDS,
      "the timer binding is missing or head-unguarded")
check("A4 turn contents target the group's OWN kids",
      'return _turnHeadEl.querySelector(".tg-kids");' in CARDS,
      "_turnKids does not target .tg-kids")
check("A5 _turnEnd FREEZES the group and DETACHES the finished turn",
      "_turnHeadEl = null; _turnAnchor = null;" in CARDS
      and "_turnHeadEl.classList.add(\"frozen\");" in CARDS
      and "_turnCounts = {}; _turnCards = []; _citeIndex = {};" in CARDS,
      "freeze/detach wiring missing")
_TR05 = _read("webui", "assets", "app", "05-transcript.js")
_mksec = __import__("re").search(r"function _mkSection\(node\) \{[\s\S]*?\n\}", _TR05)
check("A6 todo sections are RECORDED, never appended to the chat thread",
      _mksec is not None
      and "_chatNodes[node.id] = det;" in _mksec.group(0)
      and "appendChild" not in _mksec.group(0)
      and "_logAppend" not in _mksec.group(0),
      "_mkSection still appends the section into the chat")
check("A7 turn groups are always top-level (never nested)",
      "function _logParent() {\n  return $(\"log\");" in TODOS,
      "_logParent can still nest a group inside another container")
check("A8 _turnBegin still gives a continuation turn its OWN turn (idempotent)",
      "function _turnBegin() {" in CARDS
      and "_turnStart(bub);" in CARDS
      and "if (_turnT0) return;" in CARDS
      and "bub.dataset.turnAnchored" in CARDS,
      "_turnBegin missing or not idempotent")
check("A9 replay never starts a turn (the rebuilt groups own the timeline)",
      "if (_historyReplaySession === sessionId) return;" in CARDS,
      "replay could open a spurious turn")
TR05 = _read("webui", "assets", "app", "05-transcript.js")
_imp05 = [ln for ln in TR05.splitlines()
         if ln.startswith("import {") and "./04-toolcards.js" in ln]
check("A10 every turn binding 05 uses is imported (live ReferenceError guard)",
      len(_imp05) == 1 and "_turnTimer" in _imp05[0]
      and "_setTurnTimer" in _imp05[0],
      "05-transcript uses _turnTimer without importing it — the live page throws")

# --- B: EXECUTED invariant — ONE header per turn, everything inside it ----
# Extracts the REAL turn/group functions from the shipped source (02 + 04 + 05)
# and drives two turns over a tiny DOM stub: user bubble, tool card, todo
# section, thought, answer, end. Asserts the single tree: log > Turn.N group >
# everything; no second fold anywhere; the second turn is separate and the first
# keeps its frozen timer.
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
Object.defineProperty(El.prototype, "isConnected", { get() { let n = this; while (n) { if (n._connected) return true; n = n.parentNode; } return false; } });
Object.defineProperty(El.prototype, "nextElementSibling", { get() { const p = this.parentNode; if (!p) return null; const i = p._children.indexOf(this); return p._children[i + 1] || null; } });
const log = new El("div"); log.id = "log"; log._connected = true;
function _scanAll() { const out = []; const walk = n => n._children.forEach(c => { out.push(c); walk(c); }); walk(log); return out; }
global.document = { createElement: t => new El(t), querySelectorAll: sel => {
  const target = sel.trim().split(/\s+/).pop(); const cls = target.split(".").filter(Boolean);
  return _scanAll().filter(e => cls.every(c => e._has(c))); } };
function $(id) { return id === "log" ? log : null; }
global.setInterval = function () { return 1; }; global.clearInterval = function () {};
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
for (const n of ["_turnGroupMeta", "_turnGroupPaint", "_turnGroupNew", "_turnGroupAppend", "_turnGroupKids", "_turnGroupClose", "_nodeById", "_whyOf", "_paintNode", "_mkSection"]) {
  const body = grab(n === "_whyOf" || n === "_paintNode" || n === "_mkSection" || n === "_nodeById" ? trans : todos, n); if (body) eval(body);
}
const out = {};
function mkMsg(cls) { const d = document.createElement("div"); d.className = cls; return d; }
// turn 1: user bubble opens the group; card + todo + thought + answer all inside
const bubA = mkMsg("msg user"); _turnGroupAppend(bubA);
_turnStart(bubA); _turnHeadPing(); _turnBump("fs.read");
const cardA = mkMsg("toolcard"); _turnKids().appendChild(cardA);
const secA = _mkSection({ id: "n1", label: "A", status: "doing" });
const thA = mkMsg("msg ai think"); _turnKids().appendChild(thA);
const ansA = mkMsg("msg ai"); _turnGroupKids().appendChild(ansA);
_turnEnd(30);
const g1 = log._children.filter(c => c._has("tgroup"));
out.turnsAfterT1 = g1.length;
out.t1kids = g1[0] ? g1[0].querySelector(".tg-kids")._children.length : -1;
out.t1timer = g1[0] ? g1[0].querySelector(".twork").textContent : null;
out.t1frozen = g1[0] ? g1[0]._has("frozen") : false;
out.secInT1 = !!(secA.parentNode && secA.parentNode._has("tg-kids"));
// turn 2: continuation — closes t1, opens its OWN group; t1 untouched
const bubB = mkMsg("msg user"); _turnGroupClose(); _turnGroupAppend(bubB);
if (typeof _turnBegin === "function") _turnBegin();
_turnBump("shell"); const cardB = mkMsg("toolcard"); _turnKids().appendChild(cardB);
_turnEnd(5);
const gs = log._children.filter(c => c._has("tgroup"));
out.turnsTotal = gs.length;
out.t1timerAfterT2 = gs[0] ? gs[0].querySelector(".twork").textContent : null;
out.t2timer = gs[1] ? gs[1].querySelector(".twork").textContent : null;
out.t2kids = gs[1] ? gs[1].querySelector(".tg-kids")._children.length : -1;
out.noSecondFold = !_scanAll().some(e => e._has("turnhead"));
out.topShape = log._children.map(c => c._has("tgroup") ? "TURN" : "?").join(",");
console.log(JSON.stringify(out));
"""

if shutil.which("node"):
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(JS)
        jsfile = f.name
    try:
        p = subprocess.run(["node", jsfile,
                            os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
                            os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"),
                            os.path.join(REPO, "webui", "assets", "app", "02-chat-todos.js")],
                           capture_output=True, text=True, timeout=60)
        J = json.loads((p.stdout or "").strip() or "{}")
    except ValueError:
        J = {}
    check("B0 the two-turn harness ran", "turnsTotal" in J, (p.stderr or p.stdout or "")[:200])
    check("B1 ONE header per turn: two top-level Turn.N groups, nothing else",
          J.get("turnsTotal") == 2 and J.get("topShape") == "TURN,TURN",
          str(J.get("turnsTotal")) + " / " + str(J.get("topShape")))
    check("B2 turn 1 holds its bubble, card, thought and answer (4 kids)",
          J.get("turnsAfterT1") == 1 and J.get("t1kids") == 4,
          "turns=" + str(J.get("turnsAfterT1")) + " kids=" + str(J.get("t1kids")))
    check("B3 the todo section is a DETACHED record (never in the chat, never in a fold)",
          J.get("secInT1") is False, str(J.get("secInT1")))
    check("B4 the finished turn keeps its frozen timer (30, not the next turn's 5)",
          J.get("t1frozen") is True and str(J.get("t1timer", "")).find("30") >= 0
          and str(J.get("t1timerAfterT2", "")).find("30") >= 0,
          str(J.get("t1timer")) + " / " + str(J.get("t1timerAfterT2")))
    check("B5 the continuation turn gets its OWN group with its OWN frozen timer",
          str(J.get("t2timer", "")).find("5") >= 0 and J.get("t2kids") == 2,
          str(J.get("t2timer")) + " kids=" + str(J.get("t2kids")))
    check("B6 no second fold exists anywhere in the tree",
          J.get("noSecondFold") is True, "a turnhead fold was created")
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
