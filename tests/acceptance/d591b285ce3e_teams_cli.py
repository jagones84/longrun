#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py teams`: the CLI twin of the Control deck's org-chart team panel.) — pins wording/structure/call-shape in orchestrate; drift reddens it with the behaviour intact
"""d591b285ce3e — `forge.py teams`: the CLI twin of the Control deck's org-chart team panel.

The org chart's **teams** object (a named group of agents — JAG-339, served by
`orchestrate/orchestration._teams`) is managed by the Control deck over `/api/teams*`,
but `forge.py` had no verb for it — the same twin-parity hole the webhooks lot closed
(`8faa1984ee61`). The obvious command name `teams` was occupied by a per-paper Round-113
checker (`team_safety`, arXiv:2611.17820), so this lot renames that checker to
`teamsafety` and gives the operator-facing object the clean `teams` name.

Pins:
  A  `cmd_teams` round-trips every verb with `forge.req` stubbed (ls/get/new/set/rm/
     add/remove/models/bulk) — the exact (method, path, body)
  B  a missing id is exit 2 + a JSON error, never a silent no-op
  C  the LIVE parser: the `teams` actions + flags + the bulk positional; `teams` is a
     CORE group (its fn docstring does not start with "Round"), and `teamsafety` is the
     renamed per-paper checker that DOES
  D  the routes are declared once in `forge.ROUTES` (ADR-0006) and served by
     orchestration.py `_teams`
  E  the usage docstring documents `teams`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/d591b285ce3e_teams_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1459-")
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
            forge.cmd_teams(args)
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
check("A1 `ls` hits GET /api/teams and exits 0",
      call_of(calls, "GET", "/api/teams") is not None and code == 0, calls)

o, code, calls = run(Args(action="get", value="T3"))
check("A2 `get` hits GET /api/teams/<id>",
      call_of(calls, "GET", "/api/teams/T3") is not None, calls)

o, code, calls = run(Args(action="new", value="Docs Squad", symbol="book", color="#6cf"))
b = (call_of(calls, "POST", "/api/teams") or {}).get("body") or {}
check("A3 `new` POSTs name + symbol + color", b == {"name": "Docs Squad", "symbol": "book",
      "color": "#6cf"}, b)

o, code, calls = run(Args(action="set", value="T3", name="Renamed", regen=True))
b = (call_of(calls, "POST", "/api/teams/T3") or {}).get("body") or {}
check("A4 `set` POSTs the fields + regenerate_icon",
      b == {"name": "Renamed", "regenerate_icon": True}, b)

o, code, calls = run(Args(action="rm", value="T3"))
check("A5 `rm` hits DELETE /api/teams/<id>",
      call_of(calls, "DELETE", "/api/teams/T3") is not None, calls)

o, code, calls = run(Args(action="add", value="T3", agent="A25"))
b = (call_of(calls, "POST", "/api/teams/T3/members") or {}).get("body") or {}
check("A6 `add` POSTs {agent} to .../members", b == {"agent": "A25"}, b)

o, code, calls = run(Args(action="remove", value="T3", agent="A25"))
b = (call_of(calls, "POST", "/api/teams/T3/members") or {}).get("body") or {}
check("A7 `remove` adds action=remove", b == {"agent": "A25", "action": "remove"}, b)

o, code, calls = run(Args(action="models", value="T3", lead="qwen", member="glm", slots=2))
b = (call_of(calls, "POST", "/api/teams/T3/models") or {}).get("body") or {}
check("A8 `models` POSTs lead_model/member_model/local_slots",
      b == {"lead_model": "qwen", "member_model": "glm", "local_slots": 2}, b)

o, code, calls = run(Args(action="bulk", value="T3", extra="compact"))
check("A9 `bulk` POSTs .../<action>",
      call_of(calls, "POST", "/api/teams/T3/compact") is not None, calls)

# ---------------------------------------------- B: the missing-id guard family ----
for act in ("get", "new", "set", "rm", "models", "bulk"):
    o, code, calls = run(Args(action=act, value=None))
    check("B1 `%s` without a value exits 2 and makes no request" % act,
          code == 2 and not calls and "error" in o, (code, calls, o[:80]))
o, code, calls = run(Args(action="add", value="T3", agent=None))
check("B2 `add` without --agent exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))
o, code, calls = run(Args(action="bulk", value="T3", extra="nonsense"))
check("B3 `bulk` with an unknown action exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `teams` subcommand exists", "teams" in choices)

if "teams" in choices:
    tp = choices["teams"]
    acts = set()
    for a in tp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 teams actions are the CRUD + membership + bulk set",
          acts == {"ls", "get", "new", "set", "rm", "add", "remove", "models", "bulk"}, acts)
    opts = {o for a in tp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--name", "--symbol", "--color", "--description", "--regen", "--agent",
           "--lead", "--member", "--slots"} <= opts, opts)
    have_extra = any(a.dest == "extra" for a in tp._actions)
    check("C4 the bulk action rides a positional", have_extra)

    # `teams` is a CORE group, not a per-paper Round checker (else 8fbc41737ef0 would skip it).
    tdoc = (getattr(tp.get_default("fn"), "__doc__", "") or "").strip()
    check("C5 `teams` is core (its docstring is not a Round group)", not tdoc.startswith("Round"), tdoc[:40])

check("C6 the per-paper safety checker was renamed `teamsafety`", "teamsafety" in choices)
if "teamsafety" in choices:
    sdoc = (getattr(choices["teamsafety"].get_default("fn"), "__doc__", "") or "").strip()
    check("C7 `teamsafety` still reads as the Round-113 group", sdoc.startswith("Round 113"), sdoc[:40])

# the round listing (what `forge harness` prints) must list teamsafety, never teams
_round = sorted(n for n in choices
                if n == "skills" or (getattr(choices[n].get_default("fn"), "__doc__", "") or "").strip().startswith("Round "))
check("C8 the Round listing carries teamsafety and not the CRUD teams",
      "teamsafety" in _round and "teams" not in _round,
      "teamsafety=%s teams=%s" % ("teamsafety" in _round, "teams" in _round))

ns = parser.parse_args(["teams", "bulk", "T3", "compact"])
check("C9 the parser routes `teams bulk T3 compact` to cmd_teams",
      ns.fn is forge.cmd_teams and ns.action == "bulk" and ns.value == "T3"
      and ns.extra == "compact", ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_teams is declared GET /api/teams",
      forge.ROUTES.get("api_teams") == ("GET", "/api/teams"))
check("D2 api_teams_post is declared POST /api/teams",
      forge.ROUTES.get("api_teams_post") == ("POST", "/api/teams"))

orch = open(os.path.join(REPO, "src", "longrun", "orchestrate", "orchestration.py"),
            encoding="utf-8").read()
check("D3 orchestration.py serves the teams surface the CLI calls",
      all(s in orch for s in ('path == "/api/teams"', '"/api/teams/"',
                              'parts[1] == "members"', 'parts[1] == "models"')),
      "orchestration _teams")

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `teams` subcommand",
      re.search(r"\bteams\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the team verbs",
      all(v in cli_doc for v in ("teams ls", "teams new", "teams get", "teams rm",
                                 "teams models", "teams bulk")))
check("E3 docs/CLI.md §3 lists the team routes",
      all(r in cli_doc for r in ("`/api/teams`", "`/api/teams/<id>/members`")))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
