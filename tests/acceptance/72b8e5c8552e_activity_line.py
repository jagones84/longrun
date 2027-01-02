#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a running turn answers "what are you doing RIGHT NOW, and) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""72b8e5c8552e — a running turn answers "what are you doing RIGHT NOW, and
since when" in the chat itself: the live activity line (#actBar).

Operator report (2027-01-01 15:37, the telegram session): a turn sat inside
`job.wait` for 500+ seconds (later 90+ minutes) and the chat showed only the
generic running spinner + stop button — no phase, no command, no elapsed,
no way to tell a working turn from a hung one. Measured at the time:
`GET /api/tools/running` knew the tool (`job.wait`), the session and the
elapsed seconds; the tool.progress heartbeat (Dec-31 fix) painted only
into the tool CARD, which sits folded inside the turn group, scrolled
away; a model wait painted nothing anywhere. The data stopped one step
before the chat surface.

Contract locked here:
  * the registry summary of a WAIT names what it waits for
    (toolrun.summary_of: job/job_id/session are identifying args) and a
    running entry carries its start timestamp (`started`), so a client
    can anchor a live ticker to the server clock instead of polling;
  * the line's text is a PURE function of (phase state, now) — exercised
    below under node with fixtures for every phase: tool (shell.exec
    command), wait (job.wait names its job), model wait, reply, parked —
    plus the no-progress transition: at ACT_STUCK_SECS without a progress
    event the line reports the absence ("no progress for Xm — last
    activity: ..."), and a progress event resets that clock; a parked
    turn is exempt (parked IS the explanation);
  * the client summary builder mirrors toolrun.summary_of key-for-key
    (same fixtures both sides) so the two can never drift;
  * wiring guards (the E-style source checks of this pin family): the
    #actBar element exists, its CSS carries its own [hidden] guard (the
    runs-panel lesson: display:flex without one stays painted), the turn
    stream feeds the line (tool.call / tool.progress / chat.parked), and
    setRunning clears it at turn end.

Deterministic: no provider, no server — toolrun is imported in-process
and the client functions are extracted and run under node.
Isolated: the registry touched is this process's own.

Run: python3 tests/acceptance/72b8e5c8552e_activity_line.py
"""
import json
import os
import re
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import toolrun  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- server ---
check("S1 summary_of names the waited job",
      toolrun.summary_of("job.wait", {"job": "J9"}) == "job.wait: J9",
      toolrun.summary_of("job.wait", {"job": "J9"}))
check("S2 summary_of keeps the shell command",
      toolrun.summary_of("shell.exec", {"command": "sleep 120"}) == "shell.exec: sleep 120")
check("S3 summary_of legacy keys unchanged (path)",
      toolrun.summary_of("fs.read", {"path": "/x/y"}) == "fs.read: /x/y")
check("S4 summary_of names a job target on sibling tools",
      toolrun.summary_of("job.get", {"job": "J9"}) == "job.get: J9")
check("S5 summary_of falls back to the bare tool name",
      toolrun.summary_of("plain.tool", {}) == "plain.tool")

_tok = toolrun.register("pin-sess-72b8", "job.wait", {"job": "J9"})
try:
    _mine = [e for e in toolrun.list_running() if e["session"] == "pin-sess-72b8"]
    check("S6 a running entry exists for the registered wait", len(_mine) == 1)
    if _mine:
        _e = _mine[0]
        check("S7 the entry's command names the job", _e["command"] == "job.wait: J9",
              _e["command"])
        check("S8 the entry carries its start timestamp",
              abs(float(_e["started"]) - time.time()) < 5 and _e["seconds"] >= 0,
              _e.get("started"))
finally:
    toolrun.unregister(_tok)
check("S9 unregister removes the entry",
      not [e for e in toolrun.list_running() if e["session"] == "pin-sess-72b8"])

# ---------------------------------------------------------------- client ---
FEED = _read("webui", "assets", "app", "15-feed.js")
SEND = _read("webui", "assets", "app", "08-slash-send.js")
HTML = _read("webui", "index.html")
CSS = _read("webui", "assets", "app.css")


def _extract_fn(src, name):
    """The full `function name(...) { ... }` block, by brace matching."""
    i = src.index("function " + name + "(")
    j = src.index("{", i)
    depth, k = 0, j
    while True:
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
        k += 1


_m = re.search(r"const ACT_STUCK_SECS = (\d+);", FEED)
check("C0 ACT_STUCK_SECS is declared", bool(_m))
_pure = ["const ACT_STUCK_SECS = %s;" % (_m.group(1) if _m else "90")]
for _fn in ("_actFmt", "_actSummary", "_actIsWait", "_actWaitLabel",
            "_actIsStuck", "_actText"):
    _pure.append(_extract_fn(FEED, _fn))

_harness = """
const T0 = 1000000000000;
const out = {};
const sum = _actSummary("shell.exec", {command: "sleep 120"});
out.sumShell = sum;
const stTool = {phase: "tool", label: sum, since: T0, lastProg: T0};
out.toolText = _actText(stTool, T0 + 65000);
const sumWait = _actSummary("job.wait", {job: "J9"});
out.sumWait = sumWait;
const labWait = _actWaitLabel(sumWait, "job.wait");
out.labWait = labWait;
out.waitText = _actText({phase: "wait", label: labWait, since: T0, lastProg: T0 + 561000}, T0 + 571000);
out.modelText = _actText({phase: "model", label: "waiting for the model \u00b7 deepseek-flash",
                          since: T0, lastProg: T0}, T0 + 42000);
const stStuck = {phase: "tool", label: "shell.exec: sleep 600", since: T0, lastProg: T0 + 100000};
out.stuckText = _actText(stStuck, T0 + 300000);
out.stuckFlag = _actIsStuck(stStuck, T0 + 300000);
out.edgeBelow = _actIsStuck({phase: "tool", label: "x", since: T0, lastProg: T0},
                            T0 + (ACT_STUCK_SECS - 1) * 1000);
out.edgeAt = _actIsStuck({phase: "tool", label: "x", since: T0, lastProg: T0},
                         T0 + ACT_STUCK_SECS * 1000);
out.freshText = _actText({phase: "tool", label: "shell.exec: sleep 600", since: T0,
                          lastProg: T0 + 290000}, T0 + 300000);
out.parkedText = _actText({phase: "parked",
                           label: "turn parked \u2014 resumes when the service returns",
                           since: T0, lastProg: T0}, T0 + 3600000);
out.waitTools = [_actIsWait("job.wait"), _actIsWait("peer.wait"), _actIsWait("shell.exec")];
out.sumPeer = _actSummary("sessions.send", {session: "architect", text: "hi"});
console.log(JSON.stringify(out));
"""
_prog = "\n".join(_pure) + "\n" + _harness
_r = subprocess.run(["node", "--input-type=module", "-e", _prog],
                    capture_output=True, text=True, timeout=60)
check("C1 the pure line builders run under node", _r.returncode == 0,
      (_r.stderr or "")[:300])
O = json.loads(_r.stdout) if _r.returncode == 0 else {}

check("C2 client summary mirrors the server (shell command)",
      O.get("sumShell") == "shell.exec: sleep 120", O.get("sumShell"))
check("C3 tool phase line: command + ticking elapsed",
      O.get("toolText") == "shell.exec: sleep 120 \u00b7 1m5s", O.get("toolText"))
check("C4 client summary mirrors the server (waited job)",
      O.get("sumWait") == "job.wait: J9", O.get("sumWait"))
check("C5 wait label names the job", O.get("labWait") == "waiting for job J9",
      O.get("labWait"))
check("C6 wait phase line: what + elapsed (the telegram case, 9m31s)",
      O.get("waitText") == "waiting for job J9 \u00b7 9m31s", O.get("waitText"))
check("C7 model phase line names the wait and the model",
      O.get("modelText") == "waiting for the model \u00b7 deepseek-flash \u00b7 42s",
      O.get("modelText"))
check("C8 no-progress form after the threshold, with the last activity",
      O.get("stuckText") == "\u26a0 no progress for 3m20s \u2014 last activity: shell.exec: sleep 600 \u00b7 5m0s"
      and O.get("stuckFlag") is True, O.get("stuckText"))
check("C9 the threshold is exact: below it no stuck, at it stuck",
      O.get("edgeBelow") is False and O.get("edgeAt") is True,
      (O.get("edgeBelow"), O.get("edgeAt")))
check("C10 a progress event resets the clock (fresh beat, plain line)",
      O.get("freshText") == "shell.exec: sleep 600 \u00b7 5m0s", O.get("freshText"))
check("C11 parked is exempt from stuck and says parked, however old",
      "parked" in (O.get("parkedText") or "") and "no progress" not in (O.get("parkedText") or ""),
      O.get("parkedText"))
check("C12 wait detection: job.wait and *.wait, not shell.exec",
      O.get("waitTools") == [True, True, False], O.get("waitTools"))
check("C13 a peer target is part of the summary",
      O.get("sumPeer") == "sessions.send: architect", O.get("sumPeer"))

# ---------------------------------------------------------------- wiring ---
check("W1 the #actBar element exists in the chat column",
      'id="actBar"' in HTML)
check("W2 #actBar carries its own [hidden] guard (display:flex)",
      "#actBar[hidden]" in CSS)
check("W3 the turn stream feeds the line on tool.call and tool.progress",
      SEND.count("_actSet(") >= 4 and "tool.progress" in SEND)
check("W4 a drained turn is a phase: the chat.parked listener exists",
      '"chat.parked"' in SEND and '"chat.parked"' in FEED)
check("W5 turn end clears the line (setRunning) and conclusion forces it",
      "_actClear(sid)" in FEED and "_actClear(d.session || sessionId, true)" in SEND)
check("W6 the line is seeded from the registry on open/reconcile",
      "/api/tools/running" in FEED and "_actSeed" in FEED)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
