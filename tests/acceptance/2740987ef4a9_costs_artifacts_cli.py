#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py costs` + `forge.py artifacts`: the operator read-outs, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""2740987ef4a9 — `forge.py costs` + `forge.py artifacts`: the operator read-outs, from the CLI.

Two WebUI read-out surfaces had no CLI verb (the same twin-parity hole the webhooks,
teams and goal lots closed):

  * the **Cost panel** — `GET /api/costs?session=&tail=` plus `POST /api/costs/refresh`
    (refresh the price cache) and `POST /api/costs/reset` (clear a session's ledger);
  * the **MyArtifacts page** — `GET /api/artifacts?session=&kind=&q=&scope=&workspace=&limit=`
    (the three scopes: journal / workspace / sessions).

Pins:
  A  `cmd_costs` round-trips (show/refresh/reset) and `cmd_artifacts` builds its query
     — the exact (method, path, body), with `forge.req` stubbed
  B  the LIVE parser declares both actions/flags (incl. `--scope`'s three choices)
  C  the two POST routes are declared once in `forge.ROUTES` (ADR-0006) and served
  D  the usage docstring documents both; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/2740987ef4a9_costs_artifacts_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1462-")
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


def run(fn, args):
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
            fn(args)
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


# ------------------------------------------------- A: costs handler ----
o, code, calls = run(forge.cmd_costs, Args(action="show", tail=60, session=None))
check("A1 `costs show` hits GET /api/costs?tail=N",
      call_of(calls, "GET", "/api/costs?tail=60") is not None, calls)

o, code, calls = run(forge.cmd_costs, Args(action="show", tail=10, session="s1"))
check("A2 `costs show --session` appends &session=",
      call_of(calls, "GET", "/api/costs?tail=10&session=s1") is not None, calls)

o, code, calls = run(forge.cmd_costs, Args(action="refresh", session=None))
check("A3 `costs refresh` hits POST /api/costs/refresh",
      call_of(calls, "POST", "/api/costs/refresh") is not None, calls)

o, code, calls = run(forge.cmd_costs, Args(action="reset", session="s1"))
b = (call_of(calls, "POST", "/api/costs/reset") or {}).get("body") or {}
check("A4 `costs reset --session` POSTs {session}", b == {"session": "s1"}, b)

# ------------------------------------------------- A: artifacts handler ----
o, code, calls = run(forge.cmd_artifacts, Args())
check("A5 `artifacts` with no flags hits the bare GET /api/artifacts",
      call_of(calls, "GET", "/api/artifacts") is not None, calls)

o, code, calls = run(forge.cmd_artifacts,
                     Args(session="s1", kind="report", q="lead", scope="workspace", limit=5))
c = None
for cc in calls:
    if cc["method"] == "GET" and cc["path"].startswith("/api/artifacts?"):
        c = cc
check("A6 `artifacts` builds the full query (session/kind/q/scope/limit)",
      c is not None and all(t in c["path"] for t in
                            ("session=s1", "kind=report", "q=lead", "scope=workspace", "limit=5")), calls)

# ------------------------------------------------------ B: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("B1 both subcommands exist", "costs" in choices and "artifacts" in choices)

if "costs" in choices:
    cp = choices["costs"]
    acts = set()
    for a in cp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("B2 costs actions are show/refresh/reset", acts == {"show", "refresh", "reset"}, acts)
    opts = {o for a in cp._actions for o in a.option_strings}
    check("B3 costs flags are --session/--tail", {"--session", "--tail"} <= opts, opts)

if "artifacts" in choices:
    ap = choices["artifacts"]
    opts = {o for a in ap._actions for o in a.option_strings}
    check("B4 artifacts flags are complete",
          {"--session", "--kind", "--q", "--scope", "--workspace", "--limit"} <= opts, opts)
    sc = next((a for a in ap._actions if "--scope" in a.option_strings), None)
    check("B5 --scope is constrained to journal/workspace/sessions",
          sc is not None and set(sc.choices) == {"journal", "workspace", "sessions"},
          getattr(sc, "choices", None))

ns = parser.parse_args(["costs", "show", "--session", "s1", "--tail", "7"])
check("B6 the parser routes `costs show` to cmd_costs",
      ns.fn is forge.cmd_costs and ns.action == "show" and ns.tail == 7, ns)
ns = parser.parse_args(["artifacts", "--scope", "sessions"])
check("B7 the parser routes `artifacts` to cmd_artifacts with defaults",
      ns.fn is forge.cmd_artifacts and ns.scope == "sessions" and ns.session is None, ns)

# ------------------------------------------------ C: declared once + served ----
check("C1 api_costs_refresh is declared POST /api/costs/refresh",
      forge.ROUTES.get("api_costs_refresh") == ("POST", "/api/costs/refresh"))
check("C2 api_costs_reset is declared POST /api/costs/reset",
      forge.ROUTES.get("api_costs_reset") == ("POST", "/api/costs/reset"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("C3 api_v02 serves the costs + artifacts routes the CLI calls",
      all(s in api_src for s in ('path == "/api/costs"', 'path == "/api/costs/refresh"',
                                 'path == "/api/costs/reset"', 'path == "/api/artifacts"')),
      "costs/artifacts routes")

# ------------------------------------------------- D: documented --------
usage = forge.__doc__ or ""
check("D1 the usage block documents `costs` and `artifacts`",
      re.search(r"\bcosts\b", usage) is not None and re.search(r"\bartifacts\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("D2 docs/CLI.md lists the cost + artifact verbs",
      "costs [show" in cli_doc and "artifacts [--session" in cli_doc)
check("D3 docs/CLI.md §3 lists the costs + artifacts routes",
      all(r in cli_doc for r in ("`/api/costs/refresh`", "`/api/costs/reset`", "`/api/artifacts?session=`")))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
