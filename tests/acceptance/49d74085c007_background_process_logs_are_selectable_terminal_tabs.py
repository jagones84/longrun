#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (background process logs are selectable terminal tabs) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""49d74085c007 — background process logs are selectable terminal tabs

WHY: detached shell jobs only appeared in the composer status panel; the
Terminal tab list contained persistent shells but no per-job log views.

Run: python3 tests/acceptance/49d74085c007_background_process_logs_are_selectable_terminal_tabs.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="bgjob-terminal-tabs-")
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR",
             "RUNS_DIR", "EDITS_DIR", "THREADS_DIR", "COSTS_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key.lower())
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _server  # noqa: E402,F401
from longrun.core import api_v02 as API  # noqa: E402
from longrun.tools import bgjobs, term  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "bgjob-terminal-session"
term.get(SID, TMP)
_started = bgjobs.start("printf 'terminal-log-marker\\n'; sleep 0.35",
                        cwd=TMP, session=SID)
JOB = _started.get("job")
check("the background shell job starts", _started.get("ok") is True, _started)
try:
    _listed = API.term_list({"session": SID})
    _row = next((t for t in (_listed.get("terminals") or [])
                 if t.get("key") == "bgjob:" + str(JOB)), None)
    check("a background process is included as its own read-only terminal tab",
          bool(_row) and _row.get("kind") == "background"
          and _row.get("job") == JOB and _row.get("cwd") == TMP, _row)

    _poll = {}
    _end = time.time() + 3
    while time.time() < _end:
        _poll = API.term_poll({"session": "bgjob:" + str(JOB), "owner": SID,
                               "cursor": str(_poll.get("cursor") or 0)})
        if "terminal-log-marker" in "".join(
                e.get("text") or "" for e in (_poll.get("events") or [])):
            break
        time.sleep(0.05)
    _output = "".join(e.get("text") or ""
                      for e in (_poll.get("events") or []))
    check("the selected background tab streams its own log output",
          "terminal-log-marker" in _output and _poll.get("job") == JOB, _poll)

    _foreign = API.term_poll({"session": "bgjob:" + str(JOB), "owner": "other",
                              "cursor": "0"})
    check("a background tab cannot read another session's job log",
          _foreign.get("ok") is False, _foreign)
    _exec = API.term_exec({"session": "bgjob:" + str(JOB), "cmd": "echo unsafe"})
    _reset = API.term_reset({"session": "bgjob:" + str(JOB)})
    check("background log tabs refuse shell input and reset",
          _exec.get("ok") is False and _reset.get("ok") is False,
          {"exec": _exec, "reset": _reset})
finally:
    if JOB:
        bgjobs.stop(JOB)
    term.reset(SID)

with open(os.path.join(REPO, "webui", "assets", "app", "18-inspector.js"),
          encoding="utf-8") as _f:
    _inspector = _f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "22-terminal-memory.js"),
          encoding="utf-8") as _f:
    _terminal = _f.read()
_panel = _inspector[_inspector.index("function _renderBgPanel() {"):
                    _inspector.index("function _setAllInspector(")]
_bg_loader = _inspector[_inspector.index("async function _loadBgJobs()"):
                        _inspector.index("function _bgPollStart()")]
check("the workspace path is a link to the exact job terminal tab",
      "termSelect" in _inspector.splitlines()[0:30].__str__()
      and 'data-bgtab="' in _panel and 'j.cwd' in _panel
      and "bgjob:" in _panel and '_railOpenInsp("terminal")' in _panel)
# 2026-12-31 (operator, phone: the batch-process path link "does nothing, doesn't open
# the relevant terminal in mobile"): `focusInsp` expands the section but never opens the
# RIGHT DRAWER — and on a phone the inspector IS a drawer. The link must surface the
# rail (`_railOpenInsp`: drawer on a phone, un-collapse on a desktop column).
check("the path link SURFACES the rail, not only the section (drawer on a phone)",
      '_railOpenInsp("terminal")' in _panel and '_railOpenInsp("feed")' in _panel
      and 'focusInsp("terminal")' not in _panel and 'focusInsp("feed")' not in _panel,
      _panel[:400])
check("background polling updates in place and keeps path links stable",
      "_bgPanelSignature" in _bg_loader and "_updateBgPanel()" in _bg_loader)
check("background-log tabs are read-only, not an input shell",
      'kind === "background"' in _terminal
      and "termInp" in _terminal and "bgjob:" in _terminal
      and "background process tabs are read-only logs" in _terminal
      and "run.disabled = readonly" in _terminal)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
