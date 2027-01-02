#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py health` + `forge.py threads`: two more WebUI surfaces, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""54ac2f04fcb7 — `forge.py health` + `forge.py threads`: two more WebUI surfaces, from the CLI.

Twelfth/thirteenth twin-parity holes in the sweep (webhooks → teams → goal →
costs/artifacts → rules → git → workspace → fs → improve → edits → diagnostics →
health/threads):

  * `GET /api/health` backs the WebUI status bar and Settings → Info — the report
    that says WHY the service is `degraded` (which probe failed). The operator could
    see the verdict in the browser but not name the failing probe from the terminal.
  * `GET /api/threads?session=<sid>` groups one session's turns into named threads
    (the WebUI thread picker); the grouping was browser-only.

Pins:
  A  `cmd_health`/`cmd_threads` round-trip with `forge.req` stubbed — the exact
     (method, path); `threads` without `--session` is exit 2 + a JSON error, no request
  B  the LIVE parser keeps `health`/`threads` (fn + the `--session` flag) and routes them
  C  both routes are DECLARED once in `ROUTES` (ADR-0006) as GETs
  D  httpapi serves both (`path == "/api/health"`, `path == "/api/threads"`)
  E  the usage docstring + docs/CLI.md document both verbs

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/54ac2f04fcb7_health_threads_cli.py
"""
import contextlib
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1473-")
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


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handlers round-trip ----
_o, _c, calls = run(forge.cmd_health, Args())
check("A1 `health` hits GET /api/health",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/health", calls)

_o, _c, calls = run(forge.cmd_threads, Args(session="s1"))
check("A2 `threads --session s1` hits GET /api/threads?session=s1",
      one(calls).get("method") == "GET"
      and one(calls).get("path") == "/api/threads?session=s1", calls)

_o, code, calls = run(forge.cmd_threads, Args(session=None))
check("A3 `threads` without --session is exit 2 and makes no request",
      code == 2 and not calls, (code, calls))

# ------------------------------------------------------ B: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("B1 the `health` subcommand exists and routes to cmd_health",
      "health" in choices and choices["health"].get_default("fn") is forge.cmd_health)
check("B2 the `threads` subcommand exists and routes to cmd_threads",
      "threads" in choices and choices["threads"].get_default("fn") is forge.cmd_threads)
if "threads" in choices:
    opts = {o for a in choices["threads"]._actions for o in a.option_strings}
    check("B3 `threads` carries --session", "--session" in opts, opts)
ns = parser.parse_args(["threads", "--session", "s1"])
check("B4 the parser routes `threads --session s1`",
      ns.fn is forge.cmd_threads and ns.session == "s1", ns)

# ------------------------------------------- C: declared once (ADR-0006) ----
check("C1 ROUTES declares api_health as GET",
      forge.ROUTES.get("api_health") == ("GET", "/api/health"), forge.ROUTES.get("api_health"))
check("C2 ROUTES declares api_threads as GET",
      forge.ROUTES.get("api_threads") == ("GET", "/api/threads"), forge.ROUTES.get("api_threads"))

# ------------------------------------------------- D: served by httpapi ----
api_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
               encoding="utf-8").read()
check("D1 httpapi serves GET /api/health", 'path == "/api/health"' in api_src)
check("D2 httpapi serves GET /api/threads", 'path == "/api/threads"' in api_src)

# ------------------------------------------------- E: documented ----
usage = forge.__doc__ or ""
check("E1 the usage block documents `forge.py health`", "forge.py health" in usage)
check("E2 the usage block documents `threads --session`", "threads --session SID" in usage)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E3 docs/CLI.md lists the health verb", "health" in cli_doc and "/api/health" in cli_doc)
check("E4 docs/CLI.md lists the threads verb", "threads [--session SID]" in cli_doc
      and "| GET | `/api/threads` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
