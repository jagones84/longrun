#!/usr/bin/env python3
"""preship-review-fixes — the bypasses an evolve.review pass found in the gate.

WHY: the 2026-12-19 evolve.review run over the spec-program commits (reviewer
muse-ember-1.1) returned findings that reproduced against the code:

  * scripts/preship_gate.py wrote evidence with an UNGUARDED
    `os.makedirs(os.path.dirname(out))` — a bare `--evidence-out name.json`
    crashed AFTER every step had run, writing no evidence;
  * `_diff_text` passed changed filenames as RAW pathspecs after `--`, so a
    committed filename carrying pathspec magic (`:(exclude)...`) could hide
    its own content from the secret scan;
  * `_load_config` fell back to `json.loads` on a YAML config when PyYAML was
    missing and died with a misleading JSON error;
  * scripts/arch_staleness.load_config converted `threshold_commits` with
    int() OUTSIDE its guard — a malformed value crashed with a traceback
    instead of degrading to the default.

Pinned here, deterministic, no model. Run: python3 tests/acceptance/<this file>
"""
import importlib.util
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
          + (((" :: " + str(detail)[:300])) if detail and not ok else ""))


def _load_script(rel):
    spec = importlib.util.spec_from_file_location(
        "scr_" + os.path.basename(rel).replace(".py", ""),
        os.path.join(REPO, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


gate = _load_script("scripts/preship_gate.py")

tmp = tempfile.mkdtemp(prefix="sf-preship-fixes-")
repo = os.path.join(tmp, "r")
_git(tmp, "init", "-q", "-b", "main", repo)
_git(repo, "config", "user.email", "t@t")
_git(repo, "config", "user.name", "t")
with open(os.path.join(repo, "mod.py"), "w") as f:
    f.write("X = 1\n")
_git(repo, "add", "-A")
_git(repo, "commit", "-qm", "base")
base = _git(repo, "rev-parse", "HEAD").stdout.strip()

# --- 1. pathspec magic in a filename cannot hide ANOTHER file's content -----
# A committed file NAMED `:(exclude)victim.py` makes a raw-pathspec diff drop
# victim.py's content entirely — the secret in victim.py would ship unscanned.
with open(os.path.join(repo, "victim.py"), "w") as f:
    f.write("KEY = 'PRIVATE KEY stuff'\n")
evil = ":(exclude)victim.py"
with open(os.path.join(repo, evil), "w") as f:
    f.write("X = 0\n")
_git(repo, "add", "--", "victim.py", ":(literal)" + evil)
_git(repo, "commit", "-qm", "victim + magic name")
text = gate._diff_text(repo, base, ["victim.py", evil])
check("pathspec-magic filename: the VICTIM file's content IS scanned",
      "PRIVATE KEY" in text, repr(text[:200]))

# --- 2. bare --evidence-out filename does not crash --------------------------
cfg = {"base": base, "author": "alice", "max_attempts": 3,
       "runtime_prefixes": [], "steps": {},
       "secret_patterns": ["PRIVATE KEY"]}
cfgp = os.path.join(tmp, "cfg.json")
with open(cfgp, "w") as f:
    json.dump(cfg, f)
p = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "preship_gate.py"),
                    "--repo", repo, "--config", cfgp,
                    "--evidence-out", "bare.json", "--attempt", "1"],
                   cwd=tmp, capture_output=True, text=True, timeout=60)
check("bare evidence-out filename: no traceback, evidence written",
      p.returncode in (0, 2) and "Traceback" not in p.stderr
      and os.path.isfile(os.path.join(tmp, "bare.json")),
      (p.returncode, p.stderr[-300:]))

# --- 3. YAML config without PyYAML fails CLEARLY ------------------------------
ycfg = os.path.join(tmp, "cfg.yaml")
with open(ycfg, "w") as f:
    f.write("base: %s\n" % base)
saved = sys.modules.get("yaml")
sys.modules["yaml"] = None  # `import yaml` now raises ImportError
try:
    try:
        gate._load_config(ycfg)
        err = ""
    except BaseException as e:  # noqa: BLE001 — the message IS the assertion
        err = "%s: %s" % (type(e).__name__, e)
finally:
    if saved is not None:
        sys.modules["yaml"] = saved
    else:
        sys.modules.pop("yaml", None)
check("YAML config without PyYAML: error NAMES PyYAML (no JSON fallback)",
      "PyYAML" in err and "JSONDecodeError" not in err
      and "Expecting value" not in err, err[:200])

# --- 4. malformed arch threshold degrades to the default ----------------------
arch = _load_script("scripts/arch_staleness.py")
fake = os.path.join(tmp, "archrepo")
os.makedirs(os.path.join(fake, "config"))
with open(os.path.join(fake, "config", "docs.yaml"), "w") as f:
    f.write("arch_staleness:\n  threshold_commits: not-a-number\n  files: []\n")
arch.REPO = fake
try:
    thr, _files = arch.load_config()
    ok = thr == 20
except Exception as e:  # noqa: BLE001
    ok, thr = False, "%s: %s" % (type(e).__name__, e)
check("arch_staleness: malformed threshold -> default 20, no crash",
      ok, str(thr))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
