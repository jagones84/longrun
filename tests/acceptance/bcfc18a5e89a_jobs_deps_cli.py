#!/usr/bin/env python3
"""bcfc18a5e89a — `forge.py jobs new --deps`: declare the worker DAG from the CLI.

The dependency-driven runner and the per-subjob `deps` DAG (JY after JX → JY starts
when JX is done) already exist (`orchestrate/jobs.py` `_schedule`, pinned by `9b9cedce56e5`),
and `POST /api/jobs` accepts a `deps` map — but `forge.py jobs new` had no way to pass
it, so a dependent subjob could only be declared from the WebUI plan or a raw API call.
`--deps` closes that gap with the EXACT API shape (a JSON map).

Pins:
  A  the LIVE parser carries `--deps` on `jobs`;
  B  `cmd_jobs new --deps` sends `body["deps"]` = the parsed map (POST /api/jobs);
  C  a bad `--deps` is exit 2 + NO request; an absent `--deps` omits the key;
  D  the other `jobs new` flags still flow (--agents/--coordinator/--mode/--blocked-by);
  E  the usage docstring + docs/CLI.md document it.

Deterministic: `req` is stubbed, no server, no model. Run:
  python3 tests/acceptance/bcfc18a5e89a_jobs_deps_cli.py
"""
import contextlib
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1477-")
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
            forge.cmd_jobs(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def one(calls):
    return calls[0] if calls else {}


def _args(**kw):
    base = dict(action="new", value="ship X", to=None, blocked_by=None,
                agents="A68,A69", coordinator="A70", mode="run", deps=None)
    base.update(kw)
    return Args(**base)


# ---- A: the live parser ------------------------------------------------------
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
jobs_sp = _sub.choices.get("jobs")
opts = {o for a in (jobs_sp._actions if jobs_sp else []) for o in a.option_strings}
check("A1 the `jobs` subcommand carries --deps", "--deps" in opts, opts)

# ---- B: --deps flows into the body -------------------------------------------
_o, code, calls = run(_args(deps='{"A69": ["A68"]}'))
check("B1 `jobs new --deps '{...}'` POSTs /api/jobs with body.deps",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/jobs"
      and one(calls).get("body", {}).get("deps") == {"A69": ["A68"]}, calls)
check("B2 the other flags still flow (agents/coordinator/mode)",
      one(calls).get("body", {}).get("agents") == ["A68", "A69"]
      and one(calls).get("body", {}).get("coordinator") == "A70"
      and one(calls).get("body", {}).get("mode") == "run", one(calls).get("body"))

# ---- C: bad --deps is exit 2 + no request; absent omits the key --------------
_o, code, calls = run(_args(deps="not json"))
check("C1 a bad --deps is exit 2 and makes NO request", code == 2 and not calls, (code, calls))
_o, code, calls = run(_args(deps=None))
check("C2 no --deps omits the deps key",
      code == 0 and "deps" not in one(calls).get("body", {}), one(calls).get("body"))

# ---- D: blocked_by still parses ----------------------------------------------
_o, _c, calls = run(_args(blocked_by="J5, J6"))
check("D1 --blocked-by still parses to a list",
      one(calls).get("body", {}).get("blocked_by") == ["J5", "J6"], one(calls).get("body"))

# ---- E: documented -----------------------------------------------------------
usage = forge.__doc__ or ""
check("E1 the usage block documents `--deps`", "--deps" in usage
      and "jobs new" in usage)
cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md documents `jobs new … --deps`",
      "--deps" in cli_doc and "jobs new" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
