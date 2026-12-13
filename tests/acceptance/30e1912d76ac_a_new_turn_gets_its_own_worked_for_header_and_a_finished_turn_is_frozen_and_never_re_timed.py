#!/usr/bin/env python3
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

# --- A: the freeze-and-detach invariant is wired into the real state machine -----
check("A1 _turnEnd FREEZES and DETACHES the finished turn object",
      "_turnHeadEl = null; _turnAnchor = null;" in CARDS
      and "_turnCounts = {}; _turnCards = []; _citeIndex = {};" in CARDS,
      "the finished turn's state is still reachable after _turnEnd")
check("A2 _turnBegin exists (a new turn ALWAYS creates its own fold)",
      "function _turnBegin() {" in CARDS
      and "_turnStart(bub);" in CARDS
      and "_turnHeadPing();" in CARDS,
      "_turnBegin missing")
check("A3 _turnBegin is idempotent and never re-anchors an owned bubble",
      "if (_turnT0) return;" in CARDS
      and "bub.dataset.turnAnchored" in CARDS
      and 'document.querySelectorAll("#log .msg.user")' in CARDS,
      "no open-turn guard / anchor ownership")
check("A4 _turnStart marks the anchor bubble so it can never start a second turn",
      'if (_turnAnchor && _turnAnchor.dataset) _turnAnchor.dataset.turnAnchored = "1";' in CARDS,
      "anchor ownership not recorded")
check("A5 _turnBegin is exported and called at the ONE turn boundary (chat.run)",
      "_turnBegin," in CARDS
      and "_turnBegin();" in SEND and "_turnBegin()" in SEND
      and "if (d.session && d.session === sessionId) _turnBegin();" in FEED,
      "a new turn would still have no own header")
check("A6 replay never starts a turn (the rebuilt folds own the timeline)",
      "if (_historyReplaySession === sessionId) return;" in CARDS,
      "replay could open a spurious turn")

# --- B: EXECUTED invariant — two consecutive turns in ONE session ----------------
# Extracts the REAL turn functions from the shipped source and drives them over a
# tiny DOM stub: turn 1 (own send), then a CONTINUATION turn whose false boundary
# `chat.run` must open its OWN fold. Before the fix this yielded ONE header whose
# time reset; after, TWO headers with the first untouched.
JS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const trans = fs.readFileSync(process.argv[3], "utf8");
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
  this._text = ""; this._html = ""; this.open = false;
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
El.prototype.after = function (node) { const p = this.parentNode; if (!p) return; const i = p._children.indexOf(this); node.parentNode = p; p._children.splice(i + 1, 0, node); };
El.prototype.setAttribute = function (k, v) { this._attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return this._attrs[k]; };
El.prototype._has = function (cls) { return this._class.split(/\s+/).includes(cls); };
El.prototype._all = function () { const out = []; const walk = n => n._children.forEach(c => { out.push(c); walk(c); }); walk(this); return out; };
El.prototype.querySelector = function (sel) { const cs = sel.split(".").filter(Boolean); const r = this._all().filter(e => cs.every(c => e._has(c))); return r[0] || null; };
Object.defineProperty(El.prototype, "isConnected", { get() { let n = this; while (n) { if (n._connected) return true; n = n.parentNode; } return false; } });
Object.defineProperty(El.prototype, "nextSibling", { get() { const p = this.parentNode; if (!p) return null; const i = p._children.indexOf(this); return p._children[i + 1] || null; } });
const log = new El("div"); log.id = "log"; log._connected = true;
function _scanAll() { const out = []; const walk = n => n._children.forEach(c => { out.push(c); walk(c); }); walk(log); return out; }
global.document = { createElement: t => new El(t), querySelectorAll: sel => {
  const target = sel.trim().split(/\s+/).pop(); const cls = target.split(".").filter(Boolean);
  return _scanAll().filter(e => cls.every(c => e._has(c))); } };
function $(id) { return id === "log" ? log : null; }
global.setInterval = function () { return 1; }; global.clearInterval = function () {};
let _turnT0 = 0, _turnElapsed = 0, _turnTimer = null, _turnHeadEl = null;
let _turnCounts = {}, _turnCards = [], _citeIndex = {}; let _turnAnchor = null;
let _sayWork = false; let _historyReplaySession = null; let sessionId = "S1";
const _TALLY_LABEL = { read: ["file read", "files read"], edit: ["file edited", "files edited"],
  list: ["folder listed", "folders listed"], search: ["search", "searches"],
  cmd: ["command", "commands"], web: ["web search", "web searches"],
  open: ["page opened", "pages opened"], delegate: ["delegation", "delegations"], other: ["step", "steps"] };
const _turnDurLabel = eval("(" + (grab(trans, "_turnDurLabel") || "function(s){return String(s)}") + ")");
for (const n of ["_toolClass", "_turnStart", "_turnHeadPing", "_turnKids", "_markSayWork", "_takeSayWork", "_turnTallyText", "_turnPaint", "_turnBump", "_turnEnd", "_turnBegin"]) {
  const body = grab(src, n); if (body) eval(body);
}
const out = {};
// turn 1: the operator's own turn (who() -> _turnStart at the user bubble)
const bubA = document.createElement("div"); bubA.className = "msg user"; log.appendChild(bubA);
_turnStart(bubA); _turnHeadPing(); _turnBump("fs.read"); _turnPaint(); _turnEnd(30);
const headA1 = log._children.find(c => c._has("turnhead"));
out.afterTurn1Count = log._children.filter(c => c._has("turnhead")).length;
out.afterTurn1Text = headA1 ? headA1.querySelector(".twork").textContent : null;
// turn 2: a CONTINUATION turn — its user bubble from the chat.user echo, its own
// boundary is chat.run (the app calls _turnBegin there; absent before the fix).
const bubB = document.createElement("div"); bubB.className = "msg user"; log.appendChild(bubB);
if (typeof _turnBegin === "function") _turnBegin();
_turnBump("shell"); _turnPaint(); _turnEnd(5);
const heads = log._children.filter(c => c._has("turnhead"));
out.headsCount = heads.length;
out.headTexts = heads.map(h => h.querySelector(".twork").textContent);
out.headsFrozen = heads.map(h => h._has("frozen"));
out.head1Untouched30 = !!(headA1 && headA1.querySelector(".twork").textContent.indexOf("30") >= 0);
out.order = log._children.map(c => c._has("turnhead") ? "HEAD" : (c._has("msg") ? "USER" : c.tagName));
console.log(JSON.stringify(out));
"""

if shutil.which("node"):
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(JS)
        jsfile = f.name
    try:
        p = subprocess.run(["node", jsfile,
                            os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
                            os.path.join(REPO, "webui", "assets", "app", "05-transcript.js")],
                           capture_output=True, text=True, timeout=60)
        J = json.loads((p.stdout or "").strip() or "{}")
    except ValueError:
        J = {}
    check("B0 the two-turn harness ran", "headsCount" in J, (p.stderr or p.stdout or "")[:200])
    check("B1 the continuation turn gets its OWN new header",
          J.get("headsCount") == 2, "heads=" + str(J.get("headsCount")))
    check("B2 the finished turn is NOT re-timed (still 30, not the continuation's 5)",
          J.get("head1Untouched30") is True
          and str(J.get("headTexts", [None])[0]).find("30") >= 0,
          str(J.get("headTexts")))
    check("B3 both turns are frozen and the split is chronological (USER,HEAD,USER,HEAD)",
          J.get("headsFrozen") == [True, True]
          and J.get("order") == ["USER", "HEAD", "USER", "HEAD"],
          str(J.get("headsFrozen")) + " / " + str(J.get("order")))
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
