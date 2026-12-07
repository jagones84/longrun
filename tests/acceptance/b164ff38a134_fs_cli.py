#!/usr/bin/env python3
"""b164ff38a134 — `forge.py fs`: the workspace file browser (the editor dock's twin).

The WebUI's file tree + editor dock drive `/api/fs/*` (list, find, dirs, read,
write), but `forge.py` had no verb — the operator's workspace files could only be
browsed in the browser. Eighth twin-parity hole in the sweep (webhooks → teams → goal
→ costs/artifacts → rules → git → workspace → fs).

Pins:
  A  `cmd_fs` round-trips ls / dirs / find / read / write with `forge.req` stubbed —
     the exact (method, path, body), including the URL-encoded path/query
  B  the guard family: `find` with no term, `read`/`write` with no path are exit 2 and
     make NO request
  C  the LIVE parser declares the actions and flags and routes to `cmd_fs`
  D  `api_fs_write` is declared once in `forge.ROUTES` (ADR-0006) and api_v02 serves
     every fs route (list/find/dirs/read via GET, write via POST)
  E  the usage docstring documents `fs`; docs/CLI.md lists the verbs + the §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/b164ff38a134_fs_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1466-")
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
            forge.cmd_fs(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(action="ls", value="/w", session="s1"))
check("A1 `ls --path --session` GETs /api/fs/list with both query parts",
      one(calls).get("method") == "GET"
      and one(calls).get("path") == "/api/fs/list?session=s1&path=%2Fw", calls)

o, code, calls = run(Args(action="dirs", value=None, session=None))
check("A2 a bare `dirs` hits /api/fs/dirs",
      one(calls).get("path") == "/api/fs/dirs", calls)

o, code, calls = run(Args(action="find", value="docs", session="s1", kind="dir", limit=5))
check("A3 `find --kind --limit` builds q + session + kind + limit",
      one(calls).get("path") == "/api/fs/find?q=docs&session=s1&kind=dir&limit=5", calls)

o, code, calls = run(Args(action="read", value="/w/a.py", session=None))
check("A4 `read --path` URL-encodes the path",
      one(calls).get("path") == "/api/fs/read?path=%2Fw%2Fa.py", calls)

o, code, calls = run(Args(action="write", value="/w/a.py", content="hello", session="s1"))
b = one(calls).get("body") or {}
check("A5 `write --content --session` POSTs {path, content, session}",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/fs/write"
      and b == {"path": "/w/a.py", "content": "hello", "session": "s1"}, (calls, b))

o, code, calls = run(Args(action="write", value="/w/a.py", content="x", session=None))
b = one(calls).get("body") or {}
check("A6 `write` without a session sends just {path, content}",
      one(calls).get("path") == "/api/fs/write" and b == {"path": "/w/a.py", "content": "x"}, b)

# ------------------------------------------------- B: the guard family ----
o, code, calls = run(Args(action="find", value=None, session="s1"))
check("B1 `find` with no term exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

for act in ("read", "write"):
    o, code, calls = run(Args(action=act, value=None, session="s1"))
    check("B2 `%s` with no path exits 2 and makes no request" % act,
          code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `fs` subcommand exists", "fs" in choices)

if "fs" in choices:
    fp = choices["fs"]
    acts = set()
    for a in fp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 fs actions are ls/find/read/dirs/write",
          acts == {"ls", "find", "read", "dirs", "write"}, acts)
    opts = {o for a in fp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--session", "--kind", "--limit", "--content"} <= opts, opts)

ns = parser.parse_args(["fs", "find", "docs", "--kind", "dir", "--limit", "5"])
check("C4 the parser routes `fs find` to cmd_fs",
      ns.fn is forge.cmd_fs and ns.action == "find" and ns.value == "docs"
      and ns.kind == "dir" and ns.limit == 5, ns)

ns = parser.parse_args(["fs", "read", "/w/a.py"])
check("C5 the parser routes `fs read PATH` to cmd_fs",
      ns.fn is forge.cmd_fs and ns.action == "read" and ns.value == "/w/a.py", ns)

# ------------------------------------------------ D: declared once + served ----
check("D1 api_fs_write is declared POST /api/fs/write",
      forge.ROUTES.get("api_fs_write") == ("POST", "/api/fs/write"))

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
_served = set(re.findall(r'path == "(/api/fs/[a-z]+)"', api_src))
check("D2 api_v02 serves the fs GET + POST routes",
      {"/api/fs/list", "/api/fs/dirs", "/api/fs/find", "/api/fs/read",
       "/api/fs/write"} <= _served, sorted(_served))

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `fs` subcommand",
      re.search(r"\bfs ls\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the fs verbs",
      all(v in cli_doc for v in ("fs ls", "fs find", "fs read", "fs write")))
check("E3 docs/CLI.md §3 lists the fs routes",
      "| GET | `/api/fs/list` |" in cli_doc and "| POST | `/api/fs/write` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
