#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py workspace`: the resolved folder + the global default, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""9b0270175ec3 — `forge.py workspace`: the resolved folder + the global default, from the CLI.

The WebUI links a folder to a SESSION (`POST /api/workspace {session, path}`) or sets
the global DEFAULT (no session) over `GET/POST /api/workspace`, but `forge.py` had no
verb — a session's folder could only be fixed at creation (`sessions new --workspace`).
Seventh twin-parity hole in the sweep (webhooks → teams → goal → costs/artifacts →
rules → git → workspace).

Pins:
  A  `cmd_workspace` round-trips show / set with `forge.req` stubbed — the exact
     (method, path, body): `show --session` appends ?session=, `set PATH --session`
     links to the session, `set PATH` (no session) sets the global default
  B  `set` with no path is exit 2 and makes no request
  C  the LIVE parser declares the actions and flags and routes to `cmd_workspace`
  D  `api_workspace_post` is declared once in `forge.ROUTES` (ADR-0006) and api_v02
     serves GET + POST /api/workspace (via workspace_get / workspace_set)
  E  the usage docstring documents `workspace`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/9b0270175ec3_workspace_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1465-")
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


def run(args, routes=None):
    routes = routes or {}
    calls = []

    def fake_req(method, path, body=None, **kw):
        calls.append({"method": method, "path": path, "body": body})
        return routes.get((method, path), {"ok": True})

    out = io.StringIO()
    code = 0
    old = forge.req
    forge.req = fake_req
    try:
        with contextlib.redirect_stdout(out):
            forge.cmd_workspace(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(action="show", session=None))
check("A1 `show` hits the bare GET /api/workspace",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/workspace", calls)

o, code, calls = run(Args(action="show", session="s1"))
check("A2 `show --session` appends ?session=",
      one(calls).get("path") == "/api/workspace?session=s1", calls)

o, code, calls = run(Args(action="set", value="/w/repo", session="s1"))
b = one(calls).get("body") or {}
check("A3 `set PATH --session` POSTs {path, session}",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/workspace"
      and b == {"path": "/w/repo", "session": "s1"}, (calls, b))

o, code, calls = run(Args(action="set", value="/w/repo", session=None))
b = one(calls).get("body") or {}
check("A4 `set PATH` (no session) POSTs {path} — the global default",
      one(calls).get("method") == "POST" and b == {"path": "/w/repo"}, b)

# ------------------------------------------------------ B: the guard ----
o, code, calls = run(Args(action="set", value=None, session="s1"))
check("B1 `set` with no path exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `workspace` subcommand exists", "workspace" in choices)

if "workspace" in choices:
    wp = choices["workspace"]
    acts = set()
    for a in wp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 workspace actions are show/set", acts == {"show", "set"}, acts)
    opts = {o for a in wp._actions for o in a.option_strings}
    check("C3 the flag set carries --session", {"--session"} <= opts, opts)

ns = parser.parse_args(["workspace", "set", "/w/repo", "--session", "s1"])
check("C4 the parser routes `workspace set PATH --session` to cmd_workspace",
      ns.fn is forge.cmd_workspace and ns.action == "set" and ns.value == "/w/repo"
      and ns.session == "s1", ns)

ns = parser.parse_args(["workspace", "show"])
check("C5 the parser routes a bare `workspace show` to cmd_workspace",
      ns.fn is forge.cmd_workspace and ns.action == "show" and ns.value is None, ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_workspace_post is declared POST /api/workspace",
      forge.ROUTES.get("api_workspace_post") == ("POST", "/api/workspace"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("D2 api_v02 serves GET + POST /api/workspace (via workspace_get/workspace_set)",
      api_src.count('path == "/api/workspace"') >= 2 and "def workspace_get" in api_src
      and "def workspace_set" in api_src, "workspace routes")

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `workspace` subcommand",
      re.search(r"\bworkspace show\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the workspace verbs",
      "workspace show" in cli_doc and "workspace set" in cli_doc)
check("E3 docs/CLI.md §3 lists the workspace routes",
      "`/api/workspace?session=`" in cli_doc and "| POST | `/api/workspace` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
