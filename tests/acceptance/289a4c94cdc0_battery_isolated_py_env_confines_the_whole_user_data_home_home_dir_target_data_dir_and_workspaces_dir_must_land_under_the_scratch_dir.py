#!/usr/bin/env python3
"""289a4c94cdc0 — the battery's `_isolated_py` must confine the WHOLE data home.

WHY: `tests/battery.sh` isolates every `LONGRUN_*_DIR` STORE knob (sessions,
graphs, runs, …), but it never set `LONGRUN_DATA_HOME` — the HOME ROOT itself.
So `paths.HOME_DIR` stayed the operator's live `~/.longrun`, and everything
DERIVED from it pointed at real user data:

    HOME_DIR         = /home/jagones/.longrun
    TARGET_DATA_DIR  = /home/jagones/.longrun/data
    WORKSPACES_DIR   = /home/jagones/.longrun/workspaces

(`WORKSPACES_DIR` has no per-store override, so it leaked even though every
other dir was set.) A test that created or deleted a workspace — several do:
`7b33f8eb3b46_session_delete_bulk`, `2300ef24132b_agent_create_inherits_manager_workspace`
— therefore wrote into the operator's LIVE home instead of the scratch dir.
This is the recurring "data home recreated empty (cause unknown)" signature.

The pin is DRIFT-PROOF: it reads the real `_isolated_py` body from
`tests/battery.sh` and applies EXACTLY that env to a fresh subprocess, then
asserts every resolved root lands under the scratch dir. A new home-derived
store knob that is not added to `_isolated_py` fails here.

Locks:
  A  the two home-root knobs (`LONGRUN_DATA_HOME`, `LONGRUN_WORKSPACES_ROOT`)
     are present in `_isolated_py`;
  B  with that env applied, HOME_DIR + every `*_DIR` in `paths` resolve UNDER
     the scratch dir — nothing points at the live `~/.longrun`.

Deterministic: temp dirs, no model, no network.
Run: python3 tests/acceptance/289a4c94cdc0_battery_isolated_py_env_confines_the_whole_user_data_home_home_dir_target_data_dir_and_workspaces_dir_must_land_under_the_scratch_dir.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BATTERY = os.path.join(REPO, "tests", "battery.sh")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _isolated_env(src, scratch):
    """The env `_isolated_py` would export, parsed from the real battery.sh.

    Reads the `_isolated_py()` function body and turns every `LONGRUN_X="$2/rel"`
    assignment into `LONGRUN_X=<scratch>/rel`. Nothing is hardcoded here: the
    test tracks battery.sh, so a missing knob is a red pin.
    """
    body = re.search(r"_isolated_py\(\)\s*\{(.*?)\n\}", src, re.S)
    if not body:
        return None
    env = {}
    for m in re.finditer(r'(LONGRUN_[A-Z0-9_]+)="\$2/([^"]*)"', body.group(1)):
        env[m.group(1)] = os.path.join(scratch, m.group(2))
    return env


with open(BATTERY, encoding="utf-8") as f:
    SRC = f.read()

SCRATCH = tempfile.mkdtemp(prefix="sf-viso-")
ENV = _isolated_env(SRC, SCRATCH) or {}
check("A0 _isolated_py() was found in tests/battery.sh", ENV, "no match")

# A. the two home-ROOT knobs are present (the regression that started this).
check("A1 _isolated_py sets LONGRUN_DATA_HOME (the home root itself)",
      "LONGRUN_DATA_HOME" in ENV and ENV["LONGRUN_DATA_HOME"].startswith(SCRATCH),
      ENV.get("LONGRUN_DATA_HOME"))
check("A2 _isolated_py sets LONGRUN_WORKSPACES_ROOT (no per-store override)",
      "LONGRUN_WORKSPACES_ROOT" in ENV
      and ENV["LONGRUN_WORKSPACES_ROOT"].startswith(SCRATCH),
      ENV.get("LONGRUN_WORKSPACES_ROOT"))

# B. apply that env to a fresh interpreter and read every resolved root back.
probe = (
    "import json,os,sys\n"
    "sys.path.insert(0, os.path.join(%r, 'src'))\n"
    "from longrun.util import paths\n"
    "d = {'HOME_DIR': paths.HOME_DIR, 'HOME_SOURCE': paths.HOME_SOURCE,\n"
    "     'DATA_DIR': paths.DATA_DIR, 'TARGET_DATA_DIR': paths.TARGET_DATA_DIR,\n"
    "     'WORKSPACES_DIR': paths.WORKSPACES_DIR}\n"
    "for k in vars(paths):\n"
    "    if k.endswith('_DIR') and k.isupper() and isinstance(getattr(paths, k), str):\n"
    "        d[k] = getattr(paths, k)\n"
    "print(json.dumps(d))\n" % REPO
)
run_env = {k: v for k, v in os.environ.items() if not k.startswith("LONGRUN_")}
run_env.update(ENV)
run_env["LONGRUN_OFFLINE"] = "1"
run_env["HOME"] = SCRATCH                       # even platform_home() stays inside
run_env["PYTHONPYCACHEPREFIX"] = os.path.join(SCRATCH, "pyc")
proc = subprocess.run([sys.executable, "-c", probe], env=run_env,
                      capture_output=True, text=True, timeout=60)
if proc.returncode != 0:
    check("B0 the isolated interpreter imports paths cleanly", False,
          (proc.stderr or "").strip()[-300:])
    resolved = {}
else:
    check("B0 the isolated interpreter imports paths cleanly", True)
    resolved = json.loads(proc.stdout.strip().splitlines()[-1])

check("B1 HOME_DIR is confined to the scratch dir, not the live ~/.longrun",
      bool(resolved) and resolved.get("HOME_SOURCE") == "env"
      and str(resolved.get("HOME_DIR", "")).startswith(SCRATCH),
      (resolved.get("HOME_DIR"), resolved.get("HOME_SOURCE")))
check("B2 TARGET_DATA_DIR is confined too (it derives from the home root)",
      str(resolved.get("TARGET_DATA_DIR", "")).startswith(SCRATCH),
      resolved.get("TARGET_DATA_DIR"))
check("B3 WORKSPACES_DIR is confined too (it has no per-store override)",
      str(resolved.get("WORKSPACES_DIR", "")).startswith(SCRATCH),
      resolved.get("WORKSPACES_DIR"))
# B4 is the general invariant: NOTHING may point at the operator's LIVE home.
# (Repo-rooted constants like WEBUI_DIR are legitimate and not under `~/.longrun`.)
LIVE = os.path.join(os.path.expanduser("~"), ".longrun")
_leaked = sorted(k for k, v in resolved.items()
                 if k.endswith("_DIR") and isinstance(v, str)
                 and (v == LIVE or v.startswith(LIVE + os.sep)))
check("B4 no resolved *_DIR escapes to the operator's live ~/.longrun", not _leaked, _leaked)

print("---")
ok = sum(RESULTS)
print("289a4c94cdc0: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
