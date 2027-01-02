#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py goal`: the CLI twin of the WebUI's Active-goal bar (G-1).) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""50f1821a2921 — `forge.py goal`: the CLI twin of the WebUI's Active-goal bar (G-1).

The durable GOAL behind `/goal` is an operator object: the WebUI renders an
Active-goal bar and drives it over `GET /api/goal?session=` and `POST /api/goal`
(`_goal_action`: start / pause / resume / edit / verify / delete). The CLI had NO
verb for it, so a durable goal could not be managed from the terminal — the same
twin-parity hole the webhooks (`8faa1984ee61`) and teams (`d591b285ce3e`) lots closed.

Pins:
  A  `cmd_goal` round-trips every verb with `forge.req` stubbed — the exact
     (method, path, body)
  B  a missing `--session` is exit 2 + a JSON error, never a silent no-op
  C  the LIVE parser declares the goal actions and its flags
  D  the route is declared once in `forge.ROUTES` (ADR-0006) and served by api_v02
  E  the usage docstring documents `goal`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/50f1821a2921_goal_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1461-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


class Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def run(args):
    calls = []

    def fake_req(method, path, body=None, **kw):
        calls.append({"method": method, "path": path, "body": body})
        return {"ok": True}

    out = io.StringIO()
    code = 0
    old = forge.req
    forge.req = fake_req
    try:
        with contextlib.redirect_stdout(out):
            forge.cmd_goal(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def call_of(calls, method, path):
    for c in calls:
        if c["method"] == method and c["path"] == path:
            return c
    return None


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(action="show", session="s1"))
check("A1 `show` hits GET /api/goal?session=<sid> and exits 0",
      call_of(calls, "GET", "/api/goal?session=s1") is not None and code == 0, calls)

o, code, calls = run(Args(action="start", session="s1", objective="ship X"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A2 `start` POSTs {session, action:start, objective}",
      b == {"session": "s1", "action": "start", "objective": "ship X"}, b)

o, code, calls = run(Args(action="pause", session="s1", note="waiting on CI"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A3 `pause` POSTs {session, action:pause, note}",
      b == {"session": "s1", "action": "pause", "note": "waiting on CI"}, b)

o, code, calls = run(Args(action="resume", session="s1", model="qwen"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A4 `resume` POSTs {session, action:resume, model}",
      b == {"session": "s1", "action": "resume", "model": "qwen"}, b)

o, code, calls = run(Args(action="edit", session="s1", objective="ship Y"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A5 `edit` POSTs {session, action:edit, objective}",
      b == {"session": "s1", "action": "edit", "objective": "ship Y"}, b)

o, code, calls = run(Args(action="verify", session="s1", model="m", judge="j"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A6 `verify` POSTs {session, action:verify, model, judge}",
      b == {"session": "s1", "action": "verify", "model": "m", "judge": "j"}, b)

o, code, calls = run(Args(action="delete", session="s1"))
b = (call_of(calls, "POST", "/api/goal") or {}).get("body") or {}
check("A7 `delete` POSTs {session, action:delete} with no extra keys",
      b == {"session": "s1", "action": "delete"}, b)

# ------------------------------------------------- B: the missing-session guard ----
o, code, calls = run(Args(action="show", session=None))
check("B1 `goal` without --session exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `goal` subcommand exists", "goal" in choices)

if "goal" in choices:
    gp = choices["goal"]
    acts = set()
    for a in gp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 goal actions are show/start/pause/resume/edit/verify/delete",
          acts == {"show", "start", "pause", "resume", "edit", "verify", "delete"}, acts)
    opts = {o for a in gp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--session", "--objective", "--note", "--model", "--judge"} <= opts, opts)
    sess = next((a for a in gp._actions if "--session" in a.option_strings), None)
    check("C4 --session is required", sess is not None and sess.required, getattr(sess, "required", None))

ns = parser.parse_args(["goal", "start", "--session", "s1", "--objective", "go"])
check("C5 the parser routes `goal start` to cmd_goal",
      ns.fn is forge.cmd_goal and ns.action == "start" and ns.session == "s1"
      and ns.objective == "go", ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_goal_post is declared POST /api/goal",
      forge.ROUTES.get("api_goal_post") == ("POST", "/api/goal"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("D2 api_v02 serves GET and POST /api/goal",
      api_src.count('path == "/api/goal"') >= 2 and "def _goal_action" in api_src,
      "goal routes")

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `goal` subcommand",
      re.search(r"\bgoal\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the goal verbs",
      all(v in cli_doc for v in ("goal show", "goal start", "goal pause",
                                 "goal resume", "goal edit", "goal verify", "goal delete")))
check("E3 docs/CLI.md §3 lists the goal routes",
      "`/api/goal`" in cli_doc and "`/api/goal?session=`" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
