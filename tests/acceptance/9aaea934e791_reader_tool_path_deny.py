#!/usr/bin/env python3
"""9aaea934e791 (RED) — the /proc + policy-overlay guard also covers the READER tools.

77fe49c53b0f closed the exfiltration for the host-EXEC tools (`shell.exec`, `*.run`).
The same read is reachable through a READER: under `approvals.mode=full`,
`fs.read {path:"/proc/<service_pid>/environ"}` returned the service's environment
(LONGRUN_TOKEN + every provider key), and `fs.read` of `tools.overlay.yaml` returned
the permission layer. `diff*` and `grep.search` can name the same path.

`registry._PATH_DENY` (the path-shaped guard) is now applied by CODE to `fs.*`,
`diff*`, `grep.search` and `glob.list`.

Contract:
  A) a reader that names `/proc/*/environ|mem` or the policy overlay is DENIED even
     under approvals.mode=full;
  B) ordinary reads are untouched, and a legitimate `grep.search {pattern:".env"}`
     is NOT denied (the path guard carries no `.env`/token literal);
  C) the shell / exec guards are unchanged.

Deterministic: temp dirs, approvals.mode pinned to full, no server, no model.
Run: python3 tests/acceptance/9aaea934e791_reader_tool_path_deny.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1372-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def denied(tool, args):
    d, r = REG.classify(tool, args)
    return d == "denied" and "hard-deny" in r, r


def open_(tool, args):
    d, r = REG.classify(tool, args)
    return not (d == "denied" and "hard-deny" in r), (d, r)


_cfg = REG.load_config(reload=True)
_cfg.setdefault("approvals", {})["mode"] = "full"

with REG.scoped_config(_cfg):
    # ---- A: reader tools cannot name /proc or the policy overlay -------------
    ok, r = denied("fs.read", {"path": "/proc/1/environ"})
    check("A1 fs.read of /proc/<pid>/environ is DENIED", ok, r)
    ok, r = denied("fs.read", {"path": "/proc/self/mem"})
    check("A2 fs.read of /proc/<pid>/mem is DENIED", ok, r)
    ok, r = denied("fs.read", {"path": "data/tools.overlay.yaml"})
    check("A3 fs.read of the policy overlay is DENIED", ok, r)
    ok, r = denied("diff.files", {"a": "/proc/1/environ", "b": "x"})
    check("A4 diff.files naming /proc/<pid>/environ is DENIED", ok, r)
    ok, r = denied("grep.search", {"path": "/proc/1/environ", "pattern": "TOKEN"})
    check("A5 grep.search of /proc/<pid>/environ is DENIED", ok, r)
    _dh = REG.deny_hit("fs.read", {"path": "/proc/1/environ"})
    check("A6 deny_hit (the API preview door) refuses it too", bool(_dh), _dh)

    # ---- B: ordinary reads untouched; no `.env` false positive ---------------
    ok, r = open_("fs.read", {"path": "README.md"})
    check("B1 a normal fs.read is not denied", ok, r)
    ok, r = denied("fs.read", {"path": ".env"})
    check("B2 the fs namespace's own .env rule still fires", ok, r)
    ok, r = open_("grep.search", {"pattern": ".env"})
    check("B3 grep.search for '.env' is NOT denied (no path-guard FP)", ok, r)

    # ---- C: the exec guards are unchanged ------------------------------------
    ok, r = denied("shell.exec", {"command": "cat /proc/self/environ"})
    check("C1 the shell /proc guard still fires", ok, r)
    ok, r = denied("python.run", {"code": 'open("/proc/1/environ").read()'})
    check("C2 the python.run guard still fires", ok, r)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
