#!/usr/bin/env python3
"""8c27058dd51a — the ruff ratchet stays green after the dead import is paid down.

WHY: 2026-12-18, `scripts/check.sh` answered `[2/9] lint : FAIL (306 findings >
baseline 305)` on a clean checkout. The extra finding was `F401: longrun.util.paths
.REPO_ROOT imported but unused` in `src/longrun/agent/agents.py:27` — a leftover of
the `src/longrun` subpackage split (`06f75151`), never read anywhere in the module.
This pin locks the payment: the dead import is gone, the module still imports, and
the measured ruff count no longer exceeds the baseline the ratchet compares against.

Covers:
  A  the dead `REPO_ROOT as REPO` import is gone from agent/agents.py, by AST
  B  the module still imports in a fresh interpreter (removing a name must not
     turn a hidden use into a NameError)
  C  with ruff available: the measured finding count <= the baseline in
     scripts/guardrail-baseline.txt (the exact comparison scripts/check.sh makes)

Deterministic and offline: no model, no network, no server.
Run: python3 tests/acceptance/8c27058dd51a_...py
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(REPO, "src", "longrun", "agent", "agents.py")
BASELINE = os.path.join(REPO, "scripts", "guardrail-baseline.txt")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(AGENTS, encoding="utf-8").read()
tree = ast.parse(src)

# ---- A. the dead import is gone, judged on the AST (a comment cannot satisfy it)
_imported = set()
for node in ast.walk(tree):
    if isinstance(node, ast.ImportFrom):
        for alias in node.names:
            _imported.add(alias.asname or alias.name)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            _imported.add((alias.asname or alias.name).split(".")[0])
_loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
_loaded |= {n.value.id for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
check("A1 agents.py does not import REPO_ROOT as REPO",
      "from longrun.util.paths import REPO_ROOT as REPO" not in src
      and not ("REPO" in _imported and "REPO" not in _loaded),
      sorted(_imported & {"REPO"}))
check("A2 no unused REPO_ROOT import remains in agents.py",
      "REPO_ROOT" not in src, src.count("REPO_ROOT"))

# ---- B. the module still imports (the removal must not hide a NameError) -----
_tmp = tempfile.mkdtemp(prefix="agents-import-")
_env = dict(os.environ)
_env.update({
    "PYTHONPATH": os.path.join(REPO, "src"),
    "LONGRUN_DATA_DIR": os.path.join(_tmp, "data"),
    "LONGRUN_CONFIG_DIR": os.path.join(_tmp, "cfg"),
    "LONGRUN_SESSIONS_DIR": os.path.join(_tmp, "sessions"),
    "LONGRUN_DB": os.path.join(_tmp, "events.db"),
    "LONGRUN_OFFLINE": "1",
})
for _d in ("data", "cfg", "sessions"):
    os.makedirs(os.path.join(_tmp, _d), exist_ok=True)
_probe = subprocess.run(
    [sys.executable, "-c",
     "import longrun.agent.agents as a; print('ok', len(dir(a)) > 10)"],
    env=_env, capture_output=True, text=True, timeout=120)
check("B1 longrun.agent.agents imports in a fresh interpreter",
      _probe.returncode == 0 and _probe.stdout.startswith("ok"),
      (_probe.returncode, _probe.stdout[-200:], _probe.stderr[-400:]))

# ---- C. the measured count no longer exceeds the ratchet ---------------------
_base_txt = open(BASELINE, encoding="utf-8").read()
_vals = [ln.split("=", 1)[1].strip() for ln in _base_txt.splitlines()
         if ln.startswith("ruff=")]
_ruff_val = _vals[0] if _vals else ""
check("C1 guardrail baseline carries an integer ruff ratchet",
      _ruff_val.isdigit(), _ruff_val)

_ruff = (os.path.join(REPO, ".venv", "bin", "ruff")
         if os.path.isfile(os.path.join(REPO, ".venv", "bin", "ruff"))
         else (shutil.which("ruff") or ""))
if not _ruff:
    check("C2 ruff is installed in this checkout", False,
          "no .venv/bin/ruff and no ruff on PATH — the ratchet cannot be measured")
else:
    _r = subprocess.run([_ruff, "check", os.path.join(REPO, "src", "longrun"),
                         "--output-format=json"], capture_output=True, text=True,
                        timeout=300)
    try:
        _n = len(__import__("json").loads(_r.stdout or "[]"))
    except ValueError:
        _n = -1
    check("C2 measured ruff count <= the baseline ratchet",
          _n >= 0 and _ruff_val.isdigit() and _n <= int(_ruff_val),
          (_n, _ruff_val, (_r.stderr or "")[-200:]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
