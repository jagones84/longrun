#!/usr/bin/env python3
"""1c04dd172c69 — autodebug register guard refuses test processes with a
non-isolated data home.

WHY (measured 2027-01-02, janitor J116): pin b4f7e87b027e never set
LONGRUN_DATA_HOME, so its vision crossings (sess t-b/t-c) were filed into the
OPERATOR's live ~/.longrun/autodebug register — occurrences 3 -> 4 in one
direct run. The battery hides this with a home tripwire; a direct pin run is
unprotected. The class fix lives in agent._register_autodebug_crossing: a
process whose argv0 resolves under tests/ with HOME_SOURCE platform/config
and HOME_DIR still the platform home is REFUSED (None + warning).

Contract pinned here (behavioural, subprocess):
  A  test-shaped subprocess, LONGRUN_DATA_HOME unset, HOME pointed at a MARKER
     home via the platform-home resolution (HOME env) -> NO entry created or
     bumped in the marker register, crossing returns None;
  B  same call WITH LONGRUN_DATA_HOME set to a temp dir -> entry IS filed;
  C  a non-test-shaped subprocess (argv0 outside tests/) with no isolation
     still files (real sessions keep the byte-identical write path).

Deterministic: no model, network or server.
Run: python3 tests/acceptance/1c04dd172c69_*.py
"""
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


CHILD = r'''
import os, sys
sys.path.insert(0, os.environ["LR_SRC"])
from longrun.agent import agent as A
r = A._register_autodebug_crossing(
    "guard-sess", "guard-probe-slug", 1, "probe headline",
    "symptom", "evidence", "impact", "cause", "fix direction", "ctx",
    failure_mode="tool_error")
print("RESULT=%r" % (r,))
'''


def _run_child(argv0_dir, extra_env):
    """Run CHILD with sys.argv[0] inside argv0_dir; return (proc, result)."""
    script = os.path.join(argv0_dir, "child_probe.py")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(CHILD)
    env = dict(os.environ)
    env["LR_SRC"] = os.path.join(REPO, "src")
    for k in ("LONGRUN_DATA_HOME", "LONGRUN_DATA_DIR", "LONGRUN_HOME_TRIPWIRE",
              "LONGRUN_CONFIG_DIR"):
        env.pop(k, None)
    env.update(extra_env)
    proc = subprocess.run([sys.executable, script], capture_output=True,
                          text=True, env=env, timeout=300, cwd=REPO)
    return proc


def _entries(reg):
    if not os.path.isdir(reg):
        return []
    return sorted(os.listdir(reg))


with tempfile.TemporaryDirectory() as tmp:
    tests_dir = os.path.join(tmp, "tests", "acceptance")
    os.makedirs(tests_dir)
    marker_home = os.path.join(tmp, "marker-home")
    os.makedirs(marker_home)
    # Seed a marker entry so a bump (not just a create) would be visible.
    # platform_home() is $HOME/.longrun, so the marker register lives there.
    marker_reg = os.path.join(marker_home, ".longrun", "autodebug")
    seed_reg = marker_reg
    os.makedirs(seed_reg)
    seed = os.path.join(seed_reg, "20270101-0000-guard-sess-guard-probe-slug.md")
    with open(seed, "w", encoding="utf-8") as fh:
        fh.write("---\nid: seed\nstatus: open\noccurrences: 7\n---\n# seed\n")

    # A) test-shaped, no isolation: HOME env steers platform_home() to the
    # marker home (expanduser honours $HOME on POSIX), so HOME_DIR resolves
    # there with source "platform" — exactly the leaking shape.
    proc = _run_child(tests_dir, {"HOME": marker_home})
    body = open(seed, encoding="utf-8").read()
    check("A test process with a non-isolated home is refused (None)",
          proc.returncode == 0 and "RESULT=None" in proc.stdout, proc.stdout[-300:] + proc.stderr[-300:])
    check("A no entry created/bumped in the marker register",
          _entries(marker_reg) == [os.path.basename(seed)]
          and "occurrences: 7" in body,
          "%s / %s" % (_entries(marker_reg), body[:200]))

    # B) same test-shaped process, LONGRUN_DATA_HOME isolated -> files.
    iso_home = os.path.join(tmp, "isolated-home")
    os.makedirs(iso_home)
    proc = _run_child(tests_dir, {"HOME": marker_home,
                                  "LONGRUN_DATA_HOME": iso_home})
    filed = [n for n in _entries(os.path.join(iso_home, "autodebug")) if "guard-probe-slug" in n]
    check("B isolated test process DOES file the entry",
          proc.returncode == 0 and "RESULT=None" not in proc.stdout and "RESULT=" in proc.stdout and bool(filed),
          proc.stdout[-300:] + proc.stderr[-300:])
    if filed:
        txt = open(os.path.join(iso_home, "autodebug", filed[0]),
                   encoding="utf-8").read()
        check("B the filed entry carries the deterministic failure mode",
              "failure_mode: tool_error" in txt
              and "failure_mode_source: deterministic" in txt)

    # C) non-test argv0, no isolation -> files (real-session path unchanged).
    plain_dir = os.path.join(tmp, "plain")
    os.makedirs(plain_dir)
    real_home = os.path.join(tmp, "real-home")
    os.makedirs(real_home)
    proc = _run_child(plain_dir, {"HOME": real_home})
    filed_c = [n for n in _entries(os.path.join(real_home, ".longrun", "autodebug")) if "guard-probe-slug" in n]
    check("C a non-test process keeps the write path (files normally)",
          proc.returncode == 0 and "RESULT=None" not in proc.stdout and "RESULT=" in proc.stdout and bool(filed_c),
          proc.stdout[-300:] + proc.stderr[-300:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
