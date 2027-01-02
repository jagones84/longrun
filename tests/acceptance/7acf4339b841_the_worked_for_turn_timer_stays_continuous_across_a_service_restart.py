#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the 'worked for' turn timer stays continuous across a service restart) — pins wording/structure/call-shape in agent, core, src/longrun/agent; drift reddens it with the behaviour intact
"""7acf4339b841 — the 'worked for' turn timer stays continuous across a service restart

WHY (operator, 2026-12-26): *"The turn time is not continuous, it resets at
restart … for that turn. Shall be continuous."* A turn that had been running for
minutes reads "WORKED FOR <a few>s" after the service restarts and resumes it.

Root cause: the timer's origin lives ONLY in the tab (`_turnT0 = Date.now()`,
webui/assets/app/04-toolcards.js). A restart reloads the page, `inflight.recover`
resumes the SAME turn through a FRESH bracket (`events.turn_begin`), and the replay
re-opens the header's clock at the page-load instant — so the counter restarts at
0s. Nothing durable carries the turn's ORIGINAL start time, and `chat.run` carries
no origin, so the client cannot adopt one.

The invariant pinned here (server persists + publishes the turn ORIGIN; the client
adopts it instead of restarting at 0):
  * `turnstate.begin` / `inflight.begin` record `started_ts` (the turn origin);
  * `events.turn_begin(sid, started_ts=…)` stores it and publishes it on `chat.run`;
  * `events.turn_end` measures the WHOLE turn from `started_ts`;
  * the resume path (`inflight._continue_turnstate` + `agent.chat_once`) carries it
    so the persisted `duration_s` is the whole turn, not the post-restart segment;
  * `/api/chat/live` `turns[sid]` and the frontend replay/feed adopt it.

Run: python3 tests/acceptance/7acf4339b841_the_worked_for_turn_timer_stays_continuous_across_a_service_restart.py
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


TURNSTATE = _read("src", "longrun", "core", "turnstate.py")
INFLIGHT = _read("src", "longrun", "core", "inflight.py")
EVENTS = _read("src", "longrun", "core", "events.py")
AGENT = _read("src", "longrun", "agent", "agent.py")
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")
FEED = _read("webui", "assets", "app", "15-feed.js")

# --- A: the server persists + publishes the turn ORIGIN ---------------------
check("A1 turnstate.begin records the turn origin `started_ts`",
      "def begin(sid, iters=0, work_steps=0, total_work_steps=0, nudges=0, started_ts=None,"
      in TURNSTATE and '"started_ts": round(_o, 3)' in TURNSTATE,
      "the durable checkpoint must carry the turn's ORIGINAL start time")
check("A2 inflight.begin records the turn origin `started_ts`",
      "def begin(sid, tok=None, started_ts=None)" in INFLIGHT
      and '"started_ts": round(_o, 3)' in INFLIGHT,
      "the durable inflight mirror must carry the turn's ORIGINAL start time")
check("A3 events.turn_begin stores + publishes the origin",
      "def turn_begin(sid, started_ts=None)" in EVENTS
      and '"started_ts": _origin' in EVENTS
      and "_inflight.begin(sid, tok, started_ts=_origin)" in EVENTS
      and 'publish("chat.run", session=sid, started_ts=_origin)' in EVENTS,
      "a resumed turn's chat.run must carry the whole-turn origin")
check("A4 events.turn_end measures the WHOLE turn from `started_ts`",
      '_base = (cur or {}).get("started_ts")' in EVENTS,
      "chat.done duration must span the whole turn, not the post-restart segment")
check("A5 the resume path hands the origin to turn_begin",
      "tok = _events.turn_begin(sid, started_ts=" in INFLIGHT,
      "a resumed turn re-opens its bracket at the SAME origin")
check("A6 agent.chat_once adopts the origin for its clock + checkpoint",
      "started_ts=_turn_origin" in AGENT
      and "_turn_t0 = _turn_origin or time.time()" in AGENT,
      "the persisted duration_s must be the whole turn")
check("A7 /api/chat/live exposes the origin",
      '"started_ts": info.get("started_ts")' in HTTPAPI,
      "the re-attach client needs the origin to resume the clock")

# --- B: the client adopts a server origin -----------------------------------
check("B1 _turnStart can open at the session's known origin",
      "_turnOrigins[sessionId]" in CARDS,
      "the replayed in-flight turn must open at the server origin, not Date.now()")
check("B2 _setTurnOrigin records the origin the server published",
      "function _setTurnOrigin(" in CARDS, "no way for the feed to record the origin")
check("B3 _turnRebase re-bases an already-open clock onto the true origin",
      "function _turnRebase(" in CARDS,
      "an origin learned AFTER the clock opened must still re-base it")
check("B4 the feed chat.run carries the origin into the timer",
      "_setTurnOrigin(" in FEED, "the feed must hand chat.run.started_ts to the timer")

# --- C: EXECUTED invariant --------------------------------------------------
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
let _turnOrigins = {};
let _turnN = 0, _turnGroup = null, _activeNodeId = null, _activeScope = null;
let _chatNodes = {}, _chatSections = {}, _chatData = new Map(), graph = null;
let _turnHold = null, _liveTurnSid = null;
const _TALLY_LABEL = { read: ["file read", "files read"], edit: ["file edited", "files edited"],
  list: ["folder listed", "folders listed"], search: ["search", "searches"],
  cmd: ["command", "commands"], web: ["web search", "web searches"],
  open: ["page opened", "pages opened"], delegate: ["delegation", "delegations"], other: ["step", "steps"] };
function _logParent() { return $("log"); }
function _updateNowBar() {}
const _turnDurLabel = eval("(" + (grab(trans, "_turnDurLabel") || "function(s){return String(s)}") + ")");
for (const n of ["_toolClass", "_turnStart", "_turnHeadPing", "_turnKids", "_turnTallyText", "_turnPaint",
                 "_turnBump", "_turnEnd", "_turnBegin", "_turnRebase", "_setTurnOrigin"]) {
  const body = grab(src, n); if (body) eval(body);
}
for (const n of ["_turnGroupMeta", "_turnGroupPaint", "_turnGroupNew", "_turnGroupAppend",
                 "_turnGroupAppendWithTurn", "_turnGroupKids", "_turnGroupClose"]) {
  const body = grab(todos, n); if (body) eval(body);
}
const out = {};
function mkMsg(cls) { const d = document.createElement("div"); d.className = cls; return d; }
function lastWork() { const gs = log._children.filter(c => c._has("tgroup")); return gs[gs.length - 1].querySelector(".twork").textContent; }

// --- C1: restart resume — the replay knows the origin BEFORE the clock opens
NOW = 1000000;
_setTurnOrigin("S1", (NOW - 300000) / 1000);     // the turn truly started 300s ago
_historyReplaySession = "S1";
const bubA = mkMsg("msg user"); _turnGroupAppend(bubA);
_turnStart(bubA); _turnGroupAppendWithTurn();
_historyReplaySession = null;
_turnPaint();
out.replayText = lastWork();

// --- C2: the origin is learned AFTER the clock opened → _turnRebase re-bases it
_turnT0 = 0; _turnHeadEl = null; _turnN = 0; _turnGroup = null; _turnHold = null;
log.innerHTML = ""; _turnOrigins = {};
NOW = 2000000;
const bubB = mkMsg("msg user"); _turnGroupAppend(bubB); _turnStart(bubB); _turnGroupAppendWithTurn();
NOW += 5000;                                      // the clock has been open 5s at the page-load origin
_setTurnOrigin("S1", (NOW - 120000) / 1000);      // …but the turn really started 120s ago
_turnRebase("S1");
_turnPaint();
out.rebaseText = lastWork();

// --- C3: a live _turnEnd clears the origin so the NEXT turn starts fresh
_turnEnd(300);
out.cleared = (_turnOrigins["S1"] === undefined);

// --- C4: a live chat.run (origin known + _turnBegin) re-bases an open clock
_turnOrigins = {};
NOW = 3000000;
const bubC = mkMsg("msg user"); _turnGroupAppend(bubC); _turnStart(bubC); _turnGroupAppendWithTurn();
NOW += 5000;
_setTurnOrigin("S1", (NOW - 60000) / 1000);       // the turn truly started 60s ago
_turnBegin();                                     // the chat.run path: already open, must not reset
_turnPaint();
out.beginText = lastWork();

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
    check("C0 the timer harness ran", "replayText" in J,
          (getattr(p, "stderr", "") or getattr(p, "stdout", "") or "")[:300])
    check("C1 a resumed turn's replayed header shows the WHOLE-turn total (300s), not 0s",
          J.get("replayText") == "Worked for 5m 00s", str(J.get("replayText")))
    check("C2 an origin learned after the clock opened re-bases it to the true 120s total",
          J.get("rebaseText") == "Worked for 2m 00s", str(J.get("rebaseText")))
    check("C3 a live turn end clears the origin (the next turn starts fresh)",
          J.get("cleared") is True, str(J.get("cleared")))
    check("C4 a live chat.run re-bases an already-open clock onto the true 60s total",
          J.get("beginText") == "Worked for 1m 00s", str(J.get("beginText")))
else:
    check("C0 the timer harness ran", False, "node is not available — the executed half did not run")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
