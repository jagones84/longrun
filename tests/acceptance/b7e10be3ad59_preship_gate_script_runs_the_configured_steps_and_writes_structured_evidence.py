#!/usr/bin/env python3
"""b7e10be3ad59 — preship gate script runs the configured steps and writes structured evidence

WHY: a pure verdict nobody runs is prose. The orchestrator
(scripts/preship_gate.py) must, on a REAL git repo: scope the diff vs base,
run the configured guardrail + targeted tests, scan the diff for secrets,
require independent-review evidence, write structured evidence (steps,
commands, exit codes, not_exercised) and exit 2 when blocked / 0 when clear.

Run: python3 tests/acceptance/b7e10be3ad59_preship_gate_script_runs_the_configured_steps_and_writes_structured_evidence.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def sh(cwd, *argv):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60)


tmp = tempfile.mkdtemp(prefix="sf-preship-")
repo = os.path.join(tmp, "r")
sh(tmp, "git", "init", "-q", "-b", "main", repo)
sh(repo, "git", "-c", "user.name=Alice", "-c", "user.email=a@x", "commit",
   "-q", "--allow-empty", "-m", "base")
base = sh(repo, "git", "rev-parse", "HEAD").stdout.strip()
with open(os.path.join(repo, "mod.py"), "w") as f:
    f.write("X = 1\n")
test = os.path.join(repo, "test_mod.py")
with open(test, "w") as f:
    f.write("import subprocess,sys\nprint('ok')\n")
cfg = {
    "base": base, "author": "alice", "max_attempts": 3,
    "runtime_prefixes": ["src/"],
    "steps": {
        "guardrail": {"command": [sys.executable, "-c", "pass"], "required": True},
        "targeted_tests": {"patterns": ["test_*.py"], "required": True},
        "health": {"command": [sys.executable, "-c", "pass"],
                   "required_when_runtime": True},
    },
    "secret_patterns": ["PRIVATE KEY", "AKIA[0-9A-Z]{16}"],
}
cfgp = os.path.join(tmp, "cfg.json")
with open(cfgp, "w") as f:
    json.dump(cfg, f)
ev = os.path.join(tmp, "evidence.json")
gate = os.path.join(REPO, "scripts", "preship_gate.py")

# 1) no review evidence -> blocked (2), evidence written ----------------------
p = sh(tmp, sys.executable, gate, "--repo", repo, "--config", cfgp,
       "--evidence-out", ev, "--attempt", "1")
check("no independent review: gate blocks (exit 2)", p.returncode == 2,
      (p.returncode, p.stdout, p.stderr))
data = json.load(open(ev))
check("evidence records steps + verdict + not_exercised",
      data["verdict"] == "block" and data["steps"]
      and "not_exercised" in data and data["format"].startswith("longrun-preship"), data)
check("evidence scope names the changed file",
      any(s.get("name") == "scope" and "mod.py" in json.dumps(s) for s in data["steps"]),
      data["steps"])

# 2) independent review of this head -> pass (0) ------------------------------
head = sh(repo, "git", "rev-parse", "HEAD").stdout.strip()
rev = os.path.join(tmp, "review.json")
with open(rev, "w") as f:
    json.dump({"reviewer": "bob", "verdict": "pass", "head": head}, f)
p = sh(tmp, sys.executable, gate, "--repo", repo, "--config", cfgp,
       "--evidence-out", ev, "--review", rev, "--attempt", "1")
check("independent passing review of HEAD: gate passes (exit 0)",
      p.returncode == 0, (p.returncode, p.stdout, p.stderr))

# 3) secret in the diff -> blocked even with review ---------------------------
with open(os.path.join(repo, "leak.txt"), "w") as f:
    f.write("-----BEGIN PRIVATE KEY-----\n")
p = sh(tmp, sys.executable, gate, "--repo", repo, "--config", cfgp,
       "--evidence-out", ev, "--review", rev, "--attempt", "1")
data = json.load(open(ev))
check("a secret in the diff blocks ship",
      p.returncode == 2 and any(s.get("name") == "secret_scan"
      and s.get("status") == "fail" for s in data["steps"]), data["steps"])

# 4) the SAME secret in an ALLOWLISTED file -> scan passes (2026-12-19:
#    _diff_text ignored the pathspec, so allowlisted fixtures still blocked)
cfg["secret_allow_paths"] = ["leak.txt"]
with open(cfgp, "w") as f:
    json.dump(cfg, f)
p = sh(tmp, sys.executable, gate, "--repo", repo, "--config", cfgp,
       "--evidence-out", ev, "--review", rev, "--attempt", "1")
data = json.load(open(ev))
check("a secret in an allowlisted file does not block ship",
      p.returncode == 0 and any(s.get("name") == "secret_scan"
      and s.get("status") == "pass" for s in data["steps"]), data["steps"])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
