#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the CLI is the WebUI's twin: webhook inlets get their `forge.py` verbs.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""8faa1984ee61 — the CLI is the WebUI's twin: webhook inlets get their `forge.py` verbs.

The Webhooks panel exists in the WebUI and the API serves `GET/POST /api/webhooks`,
`DELETE /api/webhooks/<id>`, `GET /api/webhooks/<id>/deliveries`,
`POST /api/webhooks/<id>/rotate` — but `forge.py` had NO `webhooks` subcommand, while
its peer `routines` did (`v1453`/`v1454`). That is a hole in the stated contract
("forge.py is the WebUI's twin"; prefer the CLI for data/control): the operator could
not list, create, rotate or inspect an inlet without a browser.

This pin drives the REAL handler with `forge.req` stubbed and reads the LIVE parser,
so it bites on behaviour, not source shape:

  A  `cmd_webhooks` round-trips: ls / new (body build) / rm / deliveries (+?limit) / rotate
     / enable|disable (re-post the stored inlet with `enabled` flipped, no rotate)
  B  a missing id on the id-taking verbs is exit 2 + a JSON error, never a silent no-op
  C  the parser declares the subcommand, its actions, flag set and `--mode` choices
  D  the routes are declared once in `forge.ROUTES` (ADR-0006) and served by api_v02
  E  the usage docstring documents `webhooks` (8fbc41737ef0 §2 help-completeness would fail otherwise)

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/8faa1984ee61_webhook_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1458-")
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
    """Drive `cmd_webhooks(args)` with `req` stubbed; return (stdout, exit, calls)."""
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
            forge.cmd_webhooks(args)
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
o, code, calls = run(Args(action="ls"))
c = call_of(calls, "GET", "/api/webhooks")
check("A1 `ls` hits GET /api/webhooks and exits 0", c is not None and code == 0, calls)

o, code, calls = run(Args(action="new", value="ghpush", agent="A5", aim="triage me",
                          mode="triage", event_field="action",
                          match_any="opened, reopened", disabled=True))
c = call_of(calls, "POST", "/api/webhooks")
b = (c or {}).get("body") or {}
check("A2 `new` POSTs the id + agent + aim + mode", b.get("id") == "ghpush"
      and b.get("agent") == "A5" and b.get("aim") == "triage me" and b.get("mode") == "triage", b)
check("A3 `new` sends event_field + a split match_any list", b.get("event_field") == "action"
      and b.get("match_any") == ["opened", "reopened"], b)
check("A4 `--disabled` sets enabled=False", b.get("enabled") is False, b)

o, code, calls = run(Args(action="new", value="minimal"))
b = (call_of(calls, "POST", "/api/webhooks") or {}).get("body") or {}
check("A5 `new` with only an id omits the optional keys",
      b == {"id": "minimal"}, b)

o, code, calls = run(Args(action="rm", value="ghpush"))
check("A6 `rm` hits DELETE /api/webhooks/<id>", call_of(calls, "DELETE", "/api/webhooks/ghpush") is not None, calls)

o, code, calls = run(Args(action="deliveries", value="ghpush", limit=5))
check("A7 `deliveries` hits GET .../deliveries?limit=N",
      call_of(calls, "GET", "/api/webhooks/ghpush/deliveries?limit=5") is not None, calls)

o, code, calls = run(Args(action="deliveries", value="ghpush"))
check("A8 `deliveries` without an explicit limit omits the query",
      call_of(calls, "GET", "/api/webhooks/ghpush/deliveries") is not None, calls)

o, code, calls = run(Args(action="rotate", value="ghpush"))
check("A9 `rotate` hits POST .../rotate",
      call_of(calls, "POST", "/api/webhooks/ghpush/rotate") is not None, calls)

# 2026-12-09: the panel's pause/enable button is a CLI verb too. There is no
# dedicated route — `disable` reads the stored inlet from `ls` and re-posts it
# with only `enabled` flipped, so the secret and every other field survive.
_STORED = {"ok": True, "hooks": [{
    "id": "ghpush", "agent": "A5", "aim": "triage me", "mode": "triage",
    "event_field": "action", "match_any": ["opened"], "enabled": True,
    "secret_set": True, "secret_tail": "abcd"}]}
o, code, calls = run(Args(action="disable", value="ghpush"),
                     routes={("GET", "/api/webhooks"): _STORED})
b = (call_of(calls, "POST", "/api/webhooks") or {}).get("body") or {}
check("A10 `disable` re-posts the stored inlet with enabled=False and no rotate",
      b.get("id") == "ghpush" and b.get("enabled") is False and b.get("agent") == "A5"
      and b.get("mode") == "triage" and b.get("match_any") == ["opened"]
      and "rotate" not in b, (b, code))

o, code, calls = run(Args(action="enable", value="missing"),
                     routes={("GET", "/api/webhooks"): {"ok": True, "hooks": []}})
check("A11 `enable` on an unknown id exits 1 and posts nothing",
      code == 1 and call_of(calls, "POST", "/api/webhooks") is None and "error" in o,
      (code, calls, o[:120]))

# ---------------------------------------------- B: the missing-id guard family ----
for act in ("new", "rm", "deliveries", "rotate", "enable", "disable"):
    o, code, calls = run(Args(action=act, value=None))
    check("B1 `%s` without an id exits 2 and makes no request" % act,
          code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `webhooks` subcommand exists", "webhooks" in choices, sorted(choices)[:0] or "absent")

if "webhooks" in choices:
    wp = choices["webhooks"]
    acts = set()
    for a in wp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 actions are ls/new/rm/deliveries/rotate/enable/disable",
          acts == {"ls", "new", "rm", "deliveries", "rotate", "enable", "disable"}, acts)
    opts = {o for a in wp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--agent", "--aim", "--mode", "--event-field", "--match-any",
           "--disabled", "--limit"} <= opts, opts)
    mode = next((a for a in wp._actions if "--mode" in a.option_strings), None)
    check("C4 --mode is constrained to run/observe/triage (the server's _MODES)",
          mode is not None and set(mode.choices) == {"run", "observe", "triage"},
          getattr(mode, "choices", None))

ns = parser.parse_args(["webhooks", "new", "h1", "--agent", "A5", "--mode", "triage",
                        "--match-any", "a,b", "--limit", "7"])
check("C5 the parser routes `webhooks new` to cmd_webhooks with split fields",
      ns.fn is forge.cmd_webhooks and ns.value == "h1" and ns.mode == "triage"
      and ns.match_any == "a,b" and ns.limit == 7, ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_webhooks is declared GET /api/webhooks",
      forge.ROUTES.get("api_webhooks") == ("GET", "/api/webhooks"))
check("D2 api_webhooks_post is declared POST /api/webhooks",
      forge.ROUTES.get("api_webhooks_post") == ("POST", "/api/webhooks"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("D3 the server serves the webhook CRUD the CLI calls",
      all(s in api_src for s in ('path == "/api/webhooks"',
                                 'path.startswith("/api/webhooks/")',
                                 '"/deliveries"', '"/rotate"')), "api_v02 routes")

# ------------------------------------------------- E: documented (8fbc41737ef0 §2) ----
usage = forge.__doc__ or ""
check("E1 the usage block documents the `webhooks` subcommand",
      re.search(r"\bwebhooks\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the webhook verbs",
      all(v in cli_doc for v in ("webhooks ls", "webhooks new", "webhooks rm",
                                 "webhooks deliveries", "webhooks rotate",
                                 "webhooks enable", "webhooks disable")))
check("E3 docs/CLI.md §3 lists the webhook routes",
      all(r in cli_doc for r in ("`/api/webhooks`", "`/api/webhooks/<id>/rotate`")))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
