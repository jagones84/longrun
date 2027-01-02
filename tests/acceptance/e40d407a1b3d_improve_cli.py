#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py improve`: the self-improvement proposals, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""e40d407a1b3d — `forge.py improve`: the self-improvement proposals, from the CLI.

The WebUI's Improvement panel drives `/api/improve` (list + approve/deny),
`/api/improvement` (the aggregated "what the loop actually changed" view) and
`/api/improvement/review` (the LLM backlog audit), but `forge.py` had no verb — the RSI
proposals could only be read and decided in the browser. Ninth twin-parity hole in the
sweep (webhooks → teams → goal → costs/artifacts → rules → git → workspace → fs →
improve).

Pins:
  A  `cmd_improve` round-trips ls / show / approve / deny / review with `forge.req`
     stubbed — the exact (method, path, body)
  B  `approve`/`deny` with no proposal id is exit 2 and makes no request
  C  the LIVE parser declares the actions and flags and routes to `cmd_improve`
  D  the four routes are declared once in `forge.ROUTES` (ADR-0006) and httpapi serves
     them under the same method
  E  the usage docstring documents `improve`; docs/CLI.md lists the verbs + §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/e40d407a1b3d_improve_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1467-")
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
            forge.cmd_improve(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(action="ls"))
check("A1 `ls` GETs /api/improve",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/improve", calls)

o, code, calls = run(Args(action="show"))
check("A2 `show` GETs /api/improvement",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/improvement", calls)

o, code, calls = run(Args(action="approve", value="P-7"))
b = one(calls).get("body") or {}
check("A3 `approve ID` POSTs {id, decision:approve}",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/improve"
      and b == {"id": "P-7", "decision": "approve"}, (calls, b))

o, code, calls = run(Args(action="deny", value="P-8"))
b = one(calls).get("body") or {}
check("A4 `deny ID` POSTs {id, decision:deny}",
      one(calls).get("path") == "/api/improve" and b == {"id": "P-8", "decision": "deny"}, b)

o, code, calls = run(Args(action="review"))
check("A5 a bare `review` POSTs an empty body to /api/improvement/review",
      one(calls).get("method") == "POST"
      and one(calls).get("path") == "/api/improvement/review" and one(calls).get("body") == {},
      calls)

o, code, calls = run(Args(action="review", limit=12, model="glm"))
b = one(calls).get("body") or {}
check("A6 `review --limit --model` builds {limit, model}",
      b == {"limit": 12, "model": "glm"}, b)

# ------------------------------------------------------ B: the guard ----
for act in ("approve", "deny"):
    o, code, calls = run(Args(action=act, value=None))
    check("B1 `%s` with no id exits 2 and makes no request" % act,
          code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `improve` subcommand exists", "improve" in choices)

if "improve" in choices:
    ip = choices["improve"]
    acts = set()
    for a in ip._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 improve actions are ls/show/approve/deny/review/review-apply",
          # 2026-12-13: review_apply closes the stale-memory loop (memory-only,
          # idempotent verdict application) — a new intended action, not drift.
          acts == {"ls", "show", "approve", "deny", "review", "review-apply"}, acts)
    opts = {o for a in ip._actions for o in a.option_strings}
    check("C3 the flag set carries --limit/--model", {"--limit", "--model"} <= opts, opts)

ns = parser.parse_args(["improve", "approve", "P-7"])
check("C4 the parser routes `improve approve ID` to cmd_improve",
      ns.fn is forge.cmd_improve and ns.action == "approve" and ns.value == "P-7", ns)

ns = parser.parse_args(["improve", "review", "--limit", "12"])
check("C5 the parser routes `improve review --limit` to cmd_improve",
      ns.fn is forge.cmd_improve and ns.action == "review" and ns.limit == 12, ns)

# ------------------------------------------------ D: declared once + served ----
_DECLARED = {
    "api_improve": ("GET", "/api/improve"),
    "api_improve_post": ("POST", "/api/improve"),
    "api_improvement": ("GET", "/api/improvement"),
    "api_improvement_review": ("POST", "/api/improvement/review"),
}
check("D1 the four improve routes are declared once (ADR-0006)",
      all(forge.ROUTES.get(k) == v for k, v in _DECLARED.items()),
      [k for k, v in _DECLARED.items() if forge.ROUTES.get(k) != v])

api_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
               encoding="utf-8").read()
check("D2 httpapi serves the improve routes (improve GET+POST, improvement GET, review POST)",
      api_src.count('path == "/api/improve"') >= 2
      and 'path == "/api/improvement"' in api_src
      and 'path == "/api/improvement/review"' in api_src, "improve routes")

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `improve` subcommand",
      re.search(r"\bimprove ls\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the improve verbs",
      all(v in cli_doc for v in ("improve ls", "improve approve", "improve deny", "improve review")))
check("E3 docs/CLI.md §3 lists the improve routes",
      "| GET | `/api/improve` |" in cli_doc and "| POST | `/api/improvement/review` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
