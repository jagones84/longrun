#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py architect`: the exclusive-tool grants + the automation ledger, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""e3a21d370ddd — `forge.py architect`: the exclusive-tool grants + the automation ledger, from the CLI.

Fourteenth twin-parity hole in the sweep (… diagnostics → health/threads → architect):
the WebUI's Architect panel drives `GET /api/architect/status` (the permanent system
session + whether a session holds the EXCLUSIVE-tool privilege `allow_architect`),
`/reports` and `/writes` (the automation ledger), and `POST /api/architect/access`
(grant/revoke that privilege) — but `forge.py` had no verb, so the operator could not
see WHO may exercise the exclusive tools (`agent.*`, `team.*`, `job.*`, `provider.*`,
`mcp.*`, `kb.*` …) nor change it from the terminal. That privilege IS "the test team
exercising exclusive tools" the operator asked about, so it must be auditable.

Pins:
  A  `cmd_architect` round-trips with `forge.req` stubbed — status/reports/writes/access;
     `access` without a valid `on|off` is exit 2 + no request
  B  the LIVE parser keeps `architect` (fn + the action choices + `--session`/`--limit`)
  C  the four routes are DECLARED once in `ROUTES` (ADR-0006)
  D  api_v02 serves all four (`path == "/api/architect/…"`)
  E  the usage docstring + docs/CLI.md document the verb

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/e3a21d370ddd_architect_cli.py
"""
import contextlib
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1474-")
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
            forge.cmd_architect(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
_o, _c, calls = run(Args(action="status", session=None))
check("A1 `architect status` hits GET /api/architect/status",
      one(calls).get("method") == "GET"
      and one(calls).get("path") == "/api/architect/status", calls)

_o, _c, calls = run(Args(action="status", session="s1"))
check("A2 `architect status --session s1` appends ?session=",
      one(calls).get("path") == "/api/architect/status?session=s1", calls)

_o, _c, calls = run(Args(action="reports", limit=5))
check("A3 `architect reports --limit 5` hits /api/architect/reports?limit=5",
      one(calls).get("path") == "/api/architect/reports?limit=5", calls)

_o, _c, calls = run(Args(action="writes"))
check("A4 `architect writes` hits GET /api/architect/writes",
      one(calls).get("path") == "/api/architect/writes", calls)

_o, _c, calls = run(Args(action="access", target="s1", state="on"))
check("A5 `architect access s1 on` POSTs {allow_architect: true}",
      one(calls).get("method") == "POST"
      and one(calls).get("path") == "/api/architect/access"
      and one(calls).get("body") == {"session": "s1", "allow_architect": True}, calls)

_o, _c, calls = run(Args(action="access", target="s1", state="off"))
check("A6 `architect access s1 off` POSTs {allow_architect: false}",
      one(calls).get("body") == {"session": "s1", "allow_architect": False}, calls)

_o, code, calls = run(Args(action="access", target="s1", state="maybe"))
check("A7 `access` with a bad state is exit 2 and makes no request",
      code == 2 and not calls, (code, calls))

# ------------------------------------------------------ B: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("B1 the `architect` subcommand exists and routes to cmd_architect",
      "architect" in choices and choices["architect"].get_default("fn") is forge.cmd_architect)
if "architect" in choices:
    opts = {o for a in choices["architect"]._actions for o in a.option_strings}
    check("B2 `architect` carries --session/--limit", {"--session", "--limit"} <= opts, opts)
ns = parser.parse_args(["architect", "access", "s1", "on"])
check("B3 the parser routes `architect access s1 on`",
      ns.fn is forge.cmd_architect and ns.action == "access"
      and ns.target == "s1" and ns.state == "on", (ns.action, ns.target, ns.state))

# ------------------------------------------- C: declared once (ADR-0006) ----
check("C1 ROUTES declares api_architect_status as GET",
      forge.ROUTES.get("api_architect_status") == ("GET", "/api/architect/status"))
check("C2 ROUTES declares api_architect_access as POST",
      forge.ROUTES.get("api_architect_access") == ("POST", "/api/architect/access"))
check("C3 ROUTES declares api_architect_reports/writes as GET",
      forge.ROUTES.get("api_architect_reports") == ("GET", "/api/architect/reports")
      and forge.ROUTES.get("api_architect_writes") == ("GET", "/api/architect/writes"))

# ------------------------------------------------- D: served by api_v02 ----
api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("D1 api_v02 serves all four /api/architect routes",
      all(('path == "%s"' % r) in api_src for r in
          ("/api/architect/status", "/api/architect/reports",
           "/api/architect/writes", "/api/architect/access")))

# ------------------------------------------------- E: documented ----
usage = forge.__doc__ or ""
check("E1 the usage block documents `forge.py architect`", "forge.py architect" in usage)
check("E2 the usage block documents `architect access SESSION on|off`",
      "architect access SESSION on|off" in usage)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E3 docs/CLI.md lists the architect verb", "architect" in cli_doc
      and "/api/architect/status" in cli_doc)
check("E4 docs/CLI.md §3 lists the architect routes",
      "| GET | `/api/architect/status` |" in cli_doc
      and "| POST | `/api/architect/access` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
