#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`forge.py diagnostics`: the config health report, from the CLI.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""212b7b4972ae — `forge.py diagnostics`: the config health report, from the CLI.

`GET /api/diagnostics` backs the WebUI Settings → Diagnostics panel (config
errors/warnings, missing keys, stale paths, unreadable files) — the same report the
agent `self` tool's `diagnostics` action returns — but the operator had no CLI verb.
The per-paper taxonomy checker that used to own the name `diagnostics` is renamed
`diagtaxonomy`, so the operator-facing report keeps the obvious name (the same rename
`teams` → `teamsafety` did for the org chart). Eleventh twin-parity hole in the sweep.

Pins:
  A  `cmd_diagnostics` round-trips the query with `forge.req` stubbed — the exact
     (method, path): bare, ?session=, ?model=, and both
  B  the LIVE parser keeps `diagnostics` as the OPERATOR command (fn cmd_diagnostics)
     and the per-paper checker under `diagtaxonomy` (a Round-derived group), with the
     `--session`/`--model` flags
  C  the `diagtaxonomy` rename holds: `cmd_harness` still lists it as a per-paper group
  D  api_v02 serves GET /api/diagnostics (via diagnostics.collect)
  E  the usage docstring documents `diagnostics`; docs/CLI.md lists the verb + the §3 row

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/212b7b4972ae_diagnostics_cli.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1470-")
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
            forge.cmd_diagnostics(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------- A: the handler round-trips ----
o, code, calls = run(Args(session=None, model=None))
check("A1 a bare `diagnostics` hits GET /api/diagnostics",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/diagnostics", calls)

o, code, calls = run(Args(session="s1", model=None))
check("A2 `--session` appends ?session=",
      one(calls).get("path") == "/api/diagnostics?session=s1", calls)

o, code, calls = run(Args(session=None, model="glm"))
check("A3 `--model` appends ?model=",
      one(calls).get("path") == "/api/diagnostics?model=glm", calls)

o, code, calls = run(Args(session="s1", model="glm"))
check("A4 `--session --model` builds both query parts in order",
      one(calls).get("path") == "/api/diagnostics?session=s1&model=glm", calls)

# ------------------------------------------------------ B: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("B1 the `diagnostics` (operator) subcommand exists", "diagnostics" in choices)
check("B2 the per-paper checker is renamed `diagtaxonomy`", "diagtaxonomy" in choices)

if "diagnostics" in choices:
    check("B3 `diagnostics` routes to the operator handler cmd_diagnostics",
          choices["diagnostics"].get_default("fn") is forge.cmd_diagnostics)
    opts = {o for a in choices["diagnostics"]._actions for o in a.option_strings}
    check("B4 `diagnostics` carries --session/--model", {"--session", "--model"} <= opts, opts)

if "diagtaxonomy" in choices:
    fn = choices["diagtaxonomy"].get_default("fn")
    check("B5 `diagtaxonomy` is still the Round-derived per-paper checker",
          fn is forge.cmd_diagtaxonomy
          and (getattr(fn, "__doc__", "") or "").strip().startswith("Round "))

ns = parser.parse_args(["diagnostics", "--session", "s1", "--model", "glm"])
check("B6 the parser routes `diagnostics --session --model` to cmd_diagnostics",
      ns.fn is forge.cmd_diagnostics and ns.session == "s1" and ns.model == "glm", ns)

# ---------------------------------------- C: the rename keeps the harness listing ----
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    try:
        forge.cmd_harness(type("A", (), {"group": None})())
    except SystemExit:
        pass
_listed = _buf.getvalue()
check("C1 `forge harness` still lists the renamed checker `diagtaxonomy`",
      "diagtaxonomy" in _listed)
# the operator `diagnostics` is core, not a per-paper group, so it must NOT be in the
# harness listing (the renamed checker is `diagtaxonomy`, which does not contain it).
check("C2 the operator `diagnostics` is not mis-listed as a per-paper group",
      "diagnostics" not in _listed)

# ------------------------------------------------- D: served ----
api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("D1 api_v02 serves GET /api/diagnostics via diagnostics.collect",
      'path == "/api/diagnostics"' in api_src and "diagnostics.collect" in api_src)

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `diagnostics` subcommand",
      "forge.py diagnostics" in usage)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the diagnostics verb",
      "diagnostics [--session SID] [--model M]" in cli_doc)
check("E3 docs/CLI.md §3 lists the diagnostics route",
      "| GET | `/api/diagnostics` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
