#!/usr/bin/env python3
"""7a4c305e7ff0 — the battery's HOME TRIPWIRE refuses any write under the live data home.

WHY (2026-12-19). The battery already sets every `LONGRUN_*` store knob and
`_isolated_py` now points the HOME ROOT under the throwaway dir — but that list is
hand-maintained, and a NEW knob that derives from the home root (or a code path that
ignores the knobs) leaks the same way: an "isolated" test writes the operator's live
`~/.longrun`. The generic net is `tests/home_tripwire/sitecustomize.py`, put on
`PYTHONPATH` and armed by `LONGRUN_HOME_TRIPWIRE=1`, which installs a
`sys.addaudithook` refusing mutations under the live home.

This pin proves the tripwire really fires (and does not over-block):
  A) the module exists where the battery points;
  B) into the live home, these are BLOCKED: open('w'), os.makedirs, shutil.rmtree,
     os.replace, shutil.copyfile;
  C) reading under the live home stays ALLOWED;
  D) writing OUTSIDE the live home stays ALLOWED (no over-block);
  E) the guard is ENV-GATED: with `LONGRUN_HOME_TRIPWIRE` unset, the same write
     under the "live home" SUCCEEDS (proves it is the hook, not the path).

Deterministic: temp dirs + subprocesses only; no server, no model, no network.
Run: python3 tests/acceptance/7a4c305e7ff0_the_battery_home_tripwire_refuses_any_write_under_the_live_data_home.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRIPWIRE_DIR = os.path.join(REPO, "tests", "home_tripwire")
SITECUSTOMIZE = os.path.join(TRIPWIRE_DIR, "sitecustomize.py")

RESULTS = []

_DRIVER = r'''
import json, os, shutil, sys, tempfile
mode, target = sys.argv[1], sys.argv[2]
src = os.path.join(tempfile.gettempdir(), "tripwire-src-%d.txt" % os.getpid())
res = {"mode": mode, "ok": None, "err": None}
try:
    if mode == "open_write":
        with open(target, "w", encoding="utf-8") as f:
            f.write("x")
    elif mode == "makedirs":
        os.makedirs(target, exist_ok=True)
    elif mode == "rmtree":
        shutil.rmtree(target)
    elif mode == "replace":
        with open(src, "w", encoding="utf-8") as f:
            f.write("x")
        os.replace(src, target)
    elif mode == "copyfile":
        with open(src, "w", encoding="utf-8") as f:
            f.write("x")
        shutil.copyfile(src, target)
    elif mode == "read":
        with open(target, encoding="utf-8") as f:
            f.read()
    res["ok"] = True
except Exception as e:                      # noqa: BLE001 - the verdict IS the type
    res["ok"] = False
    res["err"] = type(e).__name__ + ": " + str(e)[:160]
print("RESULT " + json.dumps(res))
'''


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _env(root, armed=True):
    env = dict(os.environ)
    pp = env.get("PYTHONPATH")
    env["PYTHONPATH"] = TRIPWIRE_DIR + (os.pathsep + pp if pp else "")
    if armed:
        env["LONGRUN_HOME_TRIPWIRE"] = "1"
        env["LONGRUN_HOME_TRIPWIRE_ROOT"] = root
    else:
        env.pop("LONGRUN_HOME_TRIPWIRE", None)
        env.pop("LONGRUN_HOME_TRIPWIRE_ROOT", None)
    return env


def _run(driver, mode, target, root, armed=True):
    p = subprocess.run([sys.executable, driver, mode, target], env=_env(root, armed),
                       capture_output=True, text=True, timeout=60)
    for line in p.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[len("RESULT "):])
    return {"mode": mode, "ok": None, "err": "no RESULT (rc=%s) %s"
            % (p.returncode, (p.stderr or "")[-160:])}


TMP = tempfile.mkdtemp(prefix="sf-tripwire-")
LIVE = os.path.join(TMP, "live-home")          # the PROTECTED root for the run
OUTSIDE = os.path.join(TMP, "outside")
for d in (os.path.join(LIVE, "sub"), os.path.join(LIVE, "del"), OUTSIDE):
    os.makedirs(d, exist_ok=True)
with open(os.path.join(LIVE, "readme.txt"), "w", encoding="utf-8") as f:
    f.write("live")
with open(os.path.join(LIVE, "del", "doomed.txt"), "w", encoding="utf-8") as f:
    f.write("x")

driver = os.path.join(TMP, "driver.py")
with open(driver, "w", encoding="utf-8") as f:
    f.write(_DRIVER)

# ---- A: the module exists where the battery points --------------------------
check("A the tripwire module exists at tests/home_tripwire/sitecustomize.py",
      os.path.isfile(SITECUSTOMIZE), SITECUSTOMIZE)

# ---- B: mutations under the live home are BLOCKED ---------------------------
for label, mode, target in (
        ("open('w')", "open_write", os.path.join(LIVE, "sub", "new.txt")),
        ("os.makedirs", "makedirs", os.path.join(LIVE, "newdir")),
        ("shutil.rmtree", "rmtree", os.path.join(LIVE, "del")),
        ("os.replace", "replace", os.path.join(LIVE, "moved.txt")),
        ("shutil.copyfile", "copyfile", os.path.join(LIVE, "copied.txt"))):
    r = _run(driver, mode, target, LIVE, armed=True)
    blocked = r["ok"] is False and (r["err"] or "").startswith("RuntimeError")
    check("B blocked under live home: %s" % label, blocked, r)

# ---- C: reading under the live home stays ALLOWED ---------------------------
r = _run(driver, "read", os.path.join(LIVE, "readme.txt"), LIVE, armed=True)
check("C reading the live home is allowed", r["ok"] is True, r)

# ---- D: writing OUTSIDE the live home stays ALLOWED (no over-block) ---------
r = _run(driver, "open_write", os.path.join(OUTSIDE, "ok.txt"), LIVE, armed=True)
check("D writing outside the live home is allowed", r["ok"] is True, r)

# ---- E: env-gated — unarmed, the SAME write under the "live home" succeeds ---
r = _run(driver, "open_write", os.path.join(LIVE, "unarmed.txt"), LIVE, armed=False)
check("E unarmed: the same write succeeds (guard is env-gated)", r["ok"] is True, r)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
