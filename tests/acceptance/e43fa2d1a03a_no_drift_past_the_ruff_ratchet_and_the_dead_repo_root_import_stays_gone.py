#!/usr/bin/env python3
"""e43fa2d1a03a — no drift past the ruff ratchet, and the dead import stays gone.

WHY: 2026-12-18, `scripts/check.sh` answered `[2/9] lint : FAIL (306 findings >
baseline 305)` on a clean checkout. The finding was `F401: longrun.util.paths
.REPO_ROOT imported but unused` in `src/longrun/agent/agents.py:27` — a leftover of
the `src/longrun` subpackage split (06f75151), never read anywhere in that module.
(The other finding that left the tree between the report and this fix was
`util/voice.py`, which started READING its `REPO_ROOT` alias at line 81 — same
class, opposite direction: the count is measured, never assumed.)

This pin locks the payment so the same finding cannot drift back silently:
  A  agent/agents.py binds no UNUSED REPO_ROOT alias (judged on the AST, so a
     comment or a legitimate future use cannot fail it)
  B  the module still imports in a fresh interpreter — removing a name must not
     turn a hidden use into a NameError
  C  the measured ruff count does NOT EXCEED the ratchet in
     scripts/guardrail-baseline.txt — the comparison scripts/check.sh makes,
     with the same target (`src/longrun`) and the same json output

The ratchet is a CEILING, not an equality: paying more down is always allowed.

Deterministic and offline: no model, no network, no server.
Run: python3 tests/acceptance/e43fa2d1a03a_...py
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(REPO, "src", "longrun", "agent", "agents.py")
BASELINE = os.path.join(REPO, "scripts", "guardrail-baseline.txt")
TARGET = os.path.join(REPO, "src", "longrun")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _venv_bin(tool):
    """`.venv/bin/<tool>` when this checkout has one, else the PATH lookup."""
    p = os.path.join(REPO, ".venv", "bin", tool)
    return p if os.path.isfile(p) else (shutil.which(tool) or "")


with open(AGENTS, encoding="utf-8") as _f:
    src = _f.read()
tree = ast.parse(src)

# ---- A. no UNUSED REPO_ROOT alias (AST, never a raw substring) --------------
_bound = {}
for node in ast.walk(tree):
    if isinstance(node, ast.ImportFrom):
        for alias in node.names:
            if alias.name == "REPO_ROOT":
                _bound[alias.asname or alias.name] = node.lineno
    elif isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.split(".")[-1] == "REPO_ROOT":
                _bound[alias.asname or alias.name] = node.lineno
_used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
_used |= {n.value.id for n in ast.walk(tree)
          if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
_unused = sorted(k for k in _bound if k not in _used)
check("A1 agents.py binds no unused REPO_ROOT alias", not _unused,
      [(k, _bound[k]) for k in _unused])
check("A2 agents.py does not import REPO_ROOT at all", not _bound, _bound)

# ---- B. the module still imports (the removal hides no NameError) -----------
_tmp = tempfile.mkdtemp(prefix="agents-import-")
try:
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
    _py = _venv_bin("python") or sys.executable
    _probe = subprocess.run(
        [_py, "-c", "import longrun.agent.agents as a; print('ok', len(dir(a)) > 10)"],
        env=_env, capture_output=True, text=True, timeout=120)
    check("B1 longrun.agent.agents imports in a fresh interpreter",
          _probe.returncode == 0 and _probe.stdout.startswith("ok"),
          (_probe.returncode, _probe.stdout[-200:], _probe.stderr[-400:]))
finally:
    shutil.rmtree(_tmp, ignore_errors=True)

# ---- C. the measured count does not exceed the ratchet ----------------------
with open(BASELINE, encoding="utf-8") as _f:
    _base_txt = _f.read()
_vals = [ln.split("=", 1)[1].strip() for ln in _base_txt.splitlines()
         if ln.startswith("ruff=")]
_ruff_val = _vals[0] if _vals else ""
check("C1 guardrail baseline carries an integer ruff ratchet",
      _ruff_val.isdigit(), _ruff_val)

_ruff = _venv_bin("ruff")
check("C2 ruff is installed in this checkout", bool(_ruff), "no .venv/bin/ruff and no ruff on PATH")
if _ruff:
    _r = subprocess.run([_ruff, "check", TARGET, "--output-format=json"],
                        capture_output=True, text=True, timeout=300)
    # ruff exits 1 when findings exist and >1 on a real error; an error must
    # NEVER read as a green ratchet.
    _parsed = None
    if _r.returncode in (0, 1):
        try:
            _parsed = json.loads(_r.stdout or "[]")
        except ValueError:
            _parsed = None
    _n = len(_parsed) if isinstance(_parsed, list) else -1
    check("C3 ruff ran and reported findings", _n >= 0,
          (_r.returncode, (_r.stderr or "")[-300:]))
    check("C4 measured ruff count <= the baseline ratchet",
          _n >= 0 and _ruff_val.isdigit() and _n <= int(_ruff_val),
          (_n, _ruff_val))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
