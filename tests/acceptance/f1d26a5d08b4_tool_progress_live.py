#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a tool call IN FLIGHT is visible and heartbeated.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""f1d26a5d08b4 — a tool call IN FLIGHT is visible and heartbeated.

Deterministic — no model, no server, no network. Regression for the
2026-12-31 21:09 operator report (session 0996e7480d3f): one
`shell.exec` ran 7+ minutes (5 acceptance pins, one spawning the
battery) and NOTHING on any surface showed it — the journal's last
frame stayed `tool.call`, `/api/tools/running` listed only sandbox
jobs, and the chat thread painted no running card. A working turn and
a dead turn were indistinguishable.

Contract:
  A) `core.toolrun` register/list/unregister: an in-flight call is
     listed with session, tool, summary and elapsed seconds; after
     unregister it is gone.
  B) `start_progress` publishes `tool.progress` (session, tool,
     elapsed_s, summary) after the first interval and repeats until
     stopped; after stop, no further events.
  C) `api_v02.gated_call` (the ONE door every lane passes through)
     registers the call for the whole execution of the impl, publishes
     progress while it runs, and unregisters on BOTH the return and
     the raise path.
  D) `/api/tools/running` merges the gated-call registry with the
     sandbox registry (source-level: the handler's one surface).
  E) The WebUI carries the heartbeat to the operator's thread:
     `tool.progress` is in the turn feed kinds, the re-attach kinds and
     the turn-event kinds, and the turn stream paints it into the
     call's card (opening the card when this tab never saw the call).
"""
import os
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAIL = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


from longrun.core import toolrun  # noqa: E402

# A) registry lifecycle
tok = toolrun.register("sess-pin", "shell.exec", {"command": "sleep 42"})
lst = toolrun.list_running()
mine = [e for e in lst if e["session"] == "sess-pin"]
check("A1 an in-flight call is listed", len(mine) == 1)
check("A2 the listing names tool + command summary",
      mine and mine[0]["tool"] == "shell.exec"
      and "sleep 42" in mine[0]["command"])
check("A3 the listing carries elapsed seconds",
      mine and isinstance(mine[0]["seconds"], (int, float)))
toolrun.unregister(tok)
check("A4 after unregister the call is gone",
      not [e for e in toolrun.list_running() if e["session"] == "sess-pin"])

# B) heartbeat
events = []
stop = toolrun.start_progress(
    "sess-pin", "shell.exec", {"command": "sleep 42"},
    publish=lambda kind, **kw: events.append((kind, kw)),
    first_secs=0.15, interval_secs=0.15)
time.sleep(0.55)
stop()
n_at_stop = len(events)
time.sleep(0.4)
check("B1 progress events fired while the call ran", n_at_stop >= 2)
check("B2 every event is tool.progress with session/tool/elapsed/summary",
      all(k == "tool.progress" and kw.get("session") == "sess-pin"
          and kw.get("tool") == "shell.exec"
          and isinstance(kw.get("elapsed_s"), int)
          and "sleep 42" in (kw.get("summary") or "")
          for k, kw in events))
check("B3 no events after stop", len(events) == n_at_stop)

# C) gated_call wrapper wiring (impl replaced by a slow fake)
from longrun.core import api_v02  # noqa: E402

toolrun.FIRST_PROGRESS_SECS = 0.15
toolrun.PROGRESS_INTERVAL_SECS = 0.15
seen = {}
pub_events = []
_orig_impl = api_v02._gated_call_impl
_orig_publish = None
try:
    from longrun.core import events as _events
    _orig_publish = _events.publish
    _events.publish = lambda kind, **kw: pub_events.append((kind, kw))

    def _fake_impl(tool, args, **kw):
        lst = [e for e in toolrun.list_running()
               if e["tool"] == "shell.exec"]
        seen["during"] = lst
        time.sleep(0.5)
        return {"status": "executed"}

    api_v02._gated_call_impl = _fake_impl
    res = api_v02.gated_call("shell.exec", {"command": "sleep 42"},
                             run_id="sess-pin")
    check("C1 the wrapper returns the impl result",
          res == {"status": "executed"})
    check("C2 the call was registered DURING execution",
          len(seen.get("during") or []) == 1)
    check("C3 the registry is empty after return",
          not [e for e in toolrun.list_running()
               if e["session"] == "sess-pin"])
    check("C4 tool.progress was published during the call",
          any(k == "tool.progress" for k, _ in pub_events))

    def _raising_impl(tool, args, **kw):
        raise RuntimeError("boom")

    api_v02._gated_call_impl = _raising_impl
    try:
        api_v02.gated_call("shell.exec", {"command": "sleep 42"},
                           run_id="sess-pin")
        raised = False
    except RuntimeError:
        raised = True
    check("C5 a raising impl still propagates", raised)
    check("C6 the registry is empty after a raise",
          not [e for e in toolrun.list_running()
               if e["session"] == "sess-pin"])
finally:
    api_v02._gated_call_impl = _orig_impl
    if _orig_publish is not None:
        _events.publish = _orig_publish

# D) the one running surface merges both registries
api_src = open(os.path.join(SRC, "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
i = api_src.find('"/api/tools/running"')
seg = api_src[i:i + 700] if i >= 0 else ""
check("D1 /api/tools/running merges toolrun.list_running()",
      "toolrun" in seg and "list_running" in seg
      and "sandbox.running()" in seg)

# E) the heartbeat reaches the operator's thread
feed_js = open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"),
               encoding="utf-8").read()
send_js = open(os.path.join(REPO, "webui", "assets", "app",
                            "08-slash-send.js"), encoding="utf-8").read()
http_src = open(os.path.join(SRC, "longrun", "core", "httpapi.py"),
                encoding="utf-8").read()
ev_src = open(os.path.join(SRC, "longrun", "core", "events.py"),
              encoding="utf-8").read()
check("E1 tool.progress is a turn feed kind", '"tool.progress"' in feed_js)
check("E2 tool.progress is a re-attach kind", '"tool.progress"' in http_src)
check("E3 tool.progress refreshes the turn heartbeat",
      '"tool.progress"' in ev_src)
check("E4 the turn stream paints tool.progress into a card",
      'addEventListener("tool.progress"' in send_js)

print("---")
if FAIL:
    print("FAILURES: %d" % len(FAIL))
    sys.exit(1)
print("ALL PASS")
