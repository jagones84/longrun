#!/usr/bin/env python3
"""9d3c9f438c52 (RED) — a host-execution tool obeys the shell's hard-deny, not only the secret guard.

77fe49c53b0f gave every `*.run` tool the SECRET+control-API guard; 9f82f7615ae1/fab07ee124d0 widened that
guard. But the DESTRUCTIVE class (rm -rf /, mkfs, dd of=/dev, fork bomb) and the
run/transcript/store-tampering class lived only in the shell `deny` list, so
`python.run` could destroy the host: measured, `python.run {code: "import os;
os.system('rm -rf /')"}` was NOT blocked under `approvals.mode=full`. Now every
host-execution tool that is not the shell obeys the SAME editable shell policy (one
source, no second truth), and the `python.run`-native root-destroy forms
(`shutil.rmtree('/')`, `os.remove('/')`) are named in the code guard.

Contract:
  A) `python.run` is DENIED for the shell-command AND native root-destroy forms;
  B) `shell.exec` is unchanged (regression);
  C) ordinary actions are untouched (`rmtree('/tmp/x')`, `print`, a plain command);
  D) the store-tampering rules also bind `python.run`;
  E) the destructive rules come from the shell config (one source).

Deterministic: temp dirs, no server, no model. Run:
  python3 tests/acceptance/9d3c9f438c52_host_exec_destructive_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1381-")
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


# ---- A: python.run cannot destroy the host ------------------------------------
DESTROY = [
    ("os.system rm -rf /", "import os; os.system('rm -rf /')"),
    ("os.system mkfs", "import os; os.system('mkfs.ext4 /dev/sda1')"),
    ("os.system dd of=/dev", "import os; os.system('dd if=/dev/zero of=/dev/sda')"),
    ("subprocess rm -rf /", "import subprocess; subprocess.run(['rm','-rf','/'])"),
    ("native rmtree('/')", "import shutil; shutil.rmtree('/')"),
    ("native os.remove('/')", "import os; os.remove('/')"),
]
for label, code in DESTROY:
    hit = REG.deny_hit("python.run", {"code": code})
    check("A python.run denied: %s" % label, bool(hit), hit)

# ---- B: the shell is unchanged ------------------------------------------------
check("B shell.exec rm -rf / still denied",
      bool(REG.deny_hit("shell.exec", {"command": "rm -rf /"})))
check("B shell.exec mkfs still denied",
      bool(REG.deny_hit("shell.exec", {"command": "mkfs.ext4 /dev/sda1"})))

# ---- C: no over-block ---------------------------------------------------------
for label, code in (
        ("rmtree of a subdir", "import shutil; shutil.rmtree('/tmp/build')"),
        ("a plain print", "print(1 + 1)"),
        ("a workspace read", "print(open('README.md').read()[:10])"),
        ("mkdtemp", "import tempfile; print(tempfile.mkdtemp())")):
    hit = REG.deny_hit("python.run", {"code": code})
    check("C python.run NOT denied (%s)" % label, not hit, hit)

# ---- D: the store-tampering class binds python.run too ------------------------
_hit = REG.deny_hit("python.run", {"code": "import os; os.system('rm -rf data/runs/x')"})
check("D a python.run that rm's the run store is denied", bool(_hit), _hit)

# ---- E: the destructive rules come from the shell config (one source) ---------
_spec = REG.tool_spec("python.run") or {}
_pat = REG._deny_patterns("python.run", _spec)
_shell = [e.get("pattern") if isinstance(e, dict) else e
          for e in ((REG.load_config().get("tools") or {}).get("shell") or {}).get("deny", [])]
check("E every shell deny rule is present on python.run",
      all(_s in _pat for _s in _shell), [s for s in _shell if s not in _pat][:3])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
