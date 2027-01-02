#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py rules`: the operator's rules + the read-only rules doctor, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""4fde99c61d81 — `forge.py rules`: the operator's rules + the read-only rules doctor, from the CLI.

`GET /api/rules?session=` carries the workspace/global/project rules state AND the
embedded read-only `audit` (contradictions, stale paths, duplicates, over-budget
scope); `POST /api/rules` (`rules_save`) saves rule text or flips one file's
always-apply switch. Both drive the WebUI Rules panel, but the CLI had no verb — the
fifth twin-parity hole in the sweep (webhooks → teams → goal → costs/artifacts → rules).

Pins:
  A  `cmd_rules` round-trips show / audit / save / apply with `forge.req` stubbed —
     the exact (method, path, body); `audit` prints ONLY the audit block
  B  a bad `save --scope` / a missing or ambiguous `apply --on|--off` is exit 2
  C  the LIVE parser declares the actions and flags
  D  the POST route is declared once in `forge.ROUTES` (ADR-0006) and served by api_v02
  E  the usage docstring documents `rules`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/4fde99c61d81_rules_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1463-")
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
            forge.cmd_rules(args)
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
o, code, calls = run(Args(action="show", session=None))
check("A1 `show` hits the bare GET /api/rules",
      call_of(calls, "GET", "/api/rules") is not None and code == 0, calls)

o, code, calls = run(Args(action="show", session="s1"))
check("A2 `show --session` appends ?session=",
      call_of(calls, "GET", "/api/rules?session=s1") is not None, calls)

AUDIT = {"findings": [{"kind": "stale_path"}], "counts": {"stale_path": 1}, "total": 1}
o, code, calls = run(Args(action="audit", session="s1"),
                     {("GET", "/api/rules?session=s1"): {"ok": True, "audit": AUDIT,
                                                         "source": "session"}})
check("A3 `audit` prints ONLY the audit block (not the whole state)",
      call_of(calls, "GET", "/api/rules?session=s1") is not None and o.strip() ==
      __import__("json").dumps(AUDIT, indent=2, ensure_ascii=False), o[:120])

o, code, calls = run(Args(action="save", scope="global", content="## Rules\nbe good", session=None))
b = (call_of(calls, "POST", "/api/rules") or {}).get("body") or {}
check("A4 `save --scope global --content` POSTs {scope, content}",
      b == {"scope": "global", "content": "## Rules\nbe good"}, b)

o, code, calls = run(Args(action="apply", value="Rules/A.md", on=True, off=False, session=None))
b = (call_of(calls, "POST", "/api/rules") or {}).get("body") or {}
check("A5 `apply PATH --on` POSTs {path, always_apply:true}",
      b == {"path": "Rules/A.md", "always_apply": True}, b)

o, code, calls = run(Args(action="apply", value="Rules/A.md", on=False, off=True, session=None))
b = (call_of(calls, "POST", "/api/rules") or {}).get("body") or {}
check("A6 `apply PATH --off` POSTs {path, always_apply:false}",
      b == {"path": "Rules/A.md", "always_apply": False}, b)

# ------------------------------------------------- B: the guard family ----
o, code, calls = run(Args(action="save", scope="nonsense", content="x", session=None))
check("B1 `save` with a bad --scope exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

for kw in ({"value": "P", "on": False, "off": False}, {"value": None, "on": True, "off": False},
           {"value": "P", "on": True, "off": True}):
    o, code, calls = run(Args(action="apply", session=None, **kw))
    check("B2 `apply` %r exits 2 and makes no request" % kw, code == 2 and not calls, (code, calls))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `rules` subcommand exists", "rules" in choices)

if "rules" in choices:
    rp = choices["rules"]
    acts = set()
    for a in rp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 rules actions are show/audit/save/apply",
          acts == {"show", "audit", "save", "apply"}, acts)
    opts = {o for a in rp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--session", "--scope", "--content", "--on", "--off"} <= opts, opts)
    sc = next((a for a in rp._actions if "--scope" in a.option_strings), None)
    check("C4 --scope is constrained to global/project",
          sc is not None and set(sc.choices) == {"global", "project"}, getattr(sc, "choices", None))

ns = parser.parse_args(["rules", "apply", "Rules/A.md", "--on"])
check("C5 the parser routes `rules apply` to cmd_rules",
      ns.fn is forge.cmd_rules and ns.action == "apply" and ns.value == "Rules/A.md" and ns.on, ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_rules_post is declared POST /api/rules",
      forge.ROUTES.get("api_rules_post") == ("POST", "/api/rules"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("D2 api_v02 serves GET + POST /api/rules (via rules_status/rules_save)",
      api_src.count('path == "/api/rules"') >= 2 and "def rules_status" in api_src
      and "def rules_save" in api_src, "rules routes")

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("D3 the usage block documents the `rules` subcommand",
      re.search(r"\brules\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E1 docs/CLI.md lists the rules verbs",
      all(v in cli_doc for v in ("rules show", "rules audit", "rules save", "rules apply")))
check("E2 docs/CLI.md §3 lists the rules routes",
      "`/api/rules?session=`" in cli_doc and "| POST | `/api/rules` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
