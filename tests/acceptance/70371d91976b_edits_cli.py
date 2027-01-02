#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py edits`: review an agent's file changes, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""70371d91976b — `forge.py edits`: review an agent's file changes, from the CLI.

The WebUI reviews the changes an agent made to workspace files over `/api/edits` (the
per-file +N/-M summary), `/api/edits/diff` (the before/after rows) and
`/api/edits/approve|reject` (keep the files, or restore the pre-image), but `forge.py`
had no verb — the operator could not review or roll back an agent's edits from the
terminal. Tenth twin-parity hole in the sweep (webhooks → teams → goal → costs/artifacts
→ rules → git → workspace → fs → improve → edits).

Pins:
  A  `cmd_edits` round-trips ls / diff / approve / reject with `forge.req` stubbed —
     the exact (method, path, body)
  B  `diff` with no path is exit 2 and makes no request
  C  the LIVE parser declares the actions and flags and routes to `cmd_edits`
  D  the two decide routes are declared once in `forge.ROUTES` (ADR-0006) and api_v02
     serves every edits route (summary/diff via GET, approve/reject via POST)
  E  the usage docstring documents `edits`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/70371d91976b_edits_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1468-")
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
            forge.cmd_edits(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(action="ls", session=None))
check("A1 a bare `ls` hits GET /api/edits",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/edits", calls)

o, code, calls = run(Args(action="ls", session="s1"))
check("A2 `ls --session` appends ?session=",
      one(calls).get("path") == "/api/edits?session=s1", calls)

o, code, calls = run(Args(action="diff", value="src/a.py", session="s1", ts="T-1"))
check("A3 `diff --ts --session` builds path + session + ts",
      one(calls).get("path") == "/api/edits/diff?path=src%2Fa.py&session=s1&ts=T-1", calls)

o, code, calls = run(Args(action="approve", value="src/a.py", session="s1"))
b = one(calls).get("body") or {}
check("A4 `approve PATH --session` POSTs {session, path} to /api/edits/approve",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/edits/approve"
      and b == {"session": "s1", "path": "src/a.py"}, (calls, b))

o, code, calls = run(Args(action="reject", value=None, session="s1"))
b = one(calls).get("body") or {}
check("A5 `reject` with no path POSTs {session} to /api/edits/reject (whole session)",
      one(calls).get("path") == "/api/edits/reject" and b == {"session": "s1"}, b)

o, code, calls = run(Args(action="approve", value=None, session=None))
b = one(calls).get("body") or {}
check("A6 `approve` with neither sends an empty body",
      one(calls).get("path") == "/api/edits/approve" and b == {}, b)

# ------------------------------------------------------ B: the guard ----
o, code, calls = run(Args(action="diff", value=None, session="s1"))
check("B1 `diff` with no path exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `edits` subcommand exists", "edits" in choices)

if "edits" in choices:
    ep = choices["edits"]
    acts = set()
    for a in ep._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 edits actions are ls/diff/approve/reject",
          acts == {"ls", "diff", "approve", "reject"}, acts)
    opts = {o for a in ep._actions for o in a.option_strings}
    check("C3 the flag set carries --session/--ts", {"--session", "--ts"} <= opts, opts)

ns = parser.parse_args(["edits", "reject", "src/a.py", "--session", "s1"])
check("C4 the parser routes `edits reject PATH` to cmd_edits",
      ns.fn is forge.cmd_edits and ns.action == "reject" and ns.value == "src/a.py"
      and ns.session == "s1", ns)

ns = parser.parse_args(["edits", "diff", "src/a.py", "--ts", "T-1"])
check("C5 the parser routes `edits diff PATH --ts` to cmd_edits",
      ns.fn is forge.cmd_edits and ns.action == "diff" and ns.ts == "T-1", ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 the decide routes are declared once (ADR-0006)",
      forge.ROUTES.get("api_edits_approve") == ("POST", "/api/edits/approve")
      and forge.ROUTES.get("api_edits_reject") == ("POST", "/api/edits/reject"),
      (forge.ROUTES.get("api_edits_approve"), forge.ROUTES.get("api_edits_reject")))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
_served = set(re.findall(r'path == "(/api/edits[a-z/]*)"', api_src))
check("D2 api_v02 serves the edits routes",
      {"/api/edits", "/api/edits/diff", "/api/edits/approve",
       "/api/edits/reject"} <= _served, sorted(_served))
check("D3 the handlers back the routes",
      all(f in api_src for f in ("def edits_summary", "def edits_diff",
                                 "def edits_approve", "def edits_undo")))

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `edits` subcommand",
      re.search(r"\bedits ls\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the edits verbs",
      all(v in cli_doc for v in ("edits ls", "edits diff", "edits approve", "edits reject")))
check("E3 docs/CLI.md §3 lists the edits routes",
      "| GET | `/api/edits` |" in cli_doc and "| POST | `/api/edits/approve` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
