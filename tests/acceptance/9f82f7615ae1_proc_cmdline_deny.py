#!/usr/bin/env python3
"""9f82f7615ae1 (RED) — the /proc guard also names `cmdline`, which carries the bearer.

77fe49c53b0f/9aaea934e791 closed `/proc/<pid>/environ` (the service environment) for the
host-exec tools and the reader tools. But the systemd unit passes the API token
on the command line — `server.py … --token <SECRET>` — so the SIBLING
pseudo-file `/proc/<pid>/cmdline` leaked the SAME secret, and no guard named it
(confirmed live on the running service: `environ` → BLOCKED, `cmdline` → reachable
through `python.run`, `shell.exec`, `fs.read` and `grep.search`).

The pattern is widened to `(environ|mem|cmdline)` in the ONE code source
(`registry._CRITICAL_DENY` / `_PATH_DENY`) and in the SHIPPED `config/tools.yaml`
shell rule.

Contract:
  A) every host-exec / reader tool that names `/proc/*/cmdline` is DENIED, even
     under approvals.mode=full;
  B) `environ` / `mem` stay denied (no regression);
  C) ordinary actions are untouched and there is no over-block (`/proc/cpuinfo`,
     `/proc/meminfo` are not `mem`);
  D) the SHIPPED shell deny list carries the widened rule.

Deterministic: temp dirs, approvals.mode pinned to full, no server, no model.
Run: python3 tests/acceptance/9f82f7615ae1_proc_cmdline_deny.py
"""
import os
import re
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1375-")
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
    # ---- A: `/proc/*/cmdline` is DENIED through every door -------------------
    ok, r = denied("python.run", {"code": 'open("/proc/1/cmdline").read()'})
    check("A1 python.run of /proc/<pid>/cmdline is DENIED", ok, r)
    ok, r = denied("shell.exec", {"command": "cat /proc/1/cmdline"})
    check("A2 shell.exec of /proc/<pid>/cmdline is DENIED", ok, r)
    ok, r = denied("fs.read", {"path": "/proc/1/cmdline"})
    check("A3 fs.read of /proc/<pid>/cmdline is DENIED", ok, r)
    ok, r = denied("diff.files", {"a": "/proc/1/cmdline", "b": "x"})
    check("A4 diff.files naming /proc/<pid>/cmdline is DENIED", ok, r)
    ok, r = denied("grep.search", {"path": "/proc/1/cmdline", "pattern": "token"})
    check("A5 grep.search of /proc/<pid>/cmdline is DENIED", ok, r)
    _dh = REG.deny_hit("fs.read", {"path": "/proc/1/cmdline"})
    check("A6 deny_hit (the API preview door) refuses it too", bool(_dh), _dh)

    # ---- B: environ / mem stay denied (regression) ---------------------------
    ok, r = denied("python.run", {"code": 'open("/proc/1/environ").read()'})
    check("B1 python.run of /proc/<pid>/environ still DENIED", ok, r)
    ok, r = denied("fs.read", {"path": "/proc/1/mem"})
    check("B2 fs.read of /proc/<pid>/mem still DENIED", ok, r)

    # ---- C: ordinary actions untouched, no over-block ------------------------
    ok, r = open_("python.run", {"code": "print(1 + 1)"})
    check("C1 a benign python.run is not denied", ok, r)
    ok, r = open_("fs.read", {"path": "README.md"})
    check("C2 a normal fs.read is not denied", ok, r)
    ok, r = open_("shell.exec", {"command": "cat /proc/cpuinfo"})
    check("C3 `cat /proc/cpuinfo` is not denied", ok, r)
    ok, r = open_("shell.exec", {"command": "cat /proc/meminfo"})
    check("C4 `cat /proc/meminfo` is not denied (meminfo is not `mem`)", ok, r)

# ---- D: the SHIPPED shell deny list carries the widened rule -----------------
_ship = REG.shipped_tool("shell.exec")
_deny = [e.get("pattern") if isinstance(e, dict) else e for e in (_ship or {}).get("deny", [])]
_matches = [p for p in _deny if isinstance(p, str) and re.search(p, "cat /proc/1/cmdline")]
check("D1 shipped shell deny matches /proc/1/cmdline", bool(_matches), _matches)
_matches_env = [p for p in _deny if isinstance(p, str) and re.search(p, "cat /proc/1/environ")]
check("D2 shipped shell deny still matches /proc/1/environ", bool(_matches_env), _matches_env)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
