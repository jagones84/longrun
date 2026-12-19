#!/usr/bin/env python3
"""2396f74062e4 — restart verify code_loaded passes when only non runtime files changed

WHY: 2026-12-19 (operator): `code_loaded` false-reddened after a tests-only or
docs-only landing. The check asked "did the running process start at/after the
HEAD commit", so ANY commit landed past the running process turned it red — even
when that commit changed NO served code. The restart rule is
`src/`/`webui/`/`config/` (`agent/prompts.py`); a change confined to tests, docs
or other inert files leaves the served code identical, so no restart is owed.
`check_code_loaded()` now narrows to the RUNTIME scope: it is red only when a
RUNTIME file changed since the process started.

This drives the REAL `check_code_loaded()` against a throwaway git repo and a
synthetic `ActiveEnterTimestamp`, so no live unit and no wall clock are needed.

Run: python3 tests/acceptance/2396f74062e4_restart_verify_code_loaded_passes_when_only_non_runtime_files_changed.py
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


RV = os.path.join(REPO, "src", "longrun", "harness", "checks", "restart_verify.py")
src = open(RV, encoding="utf-8").read()

# V1/V2 — the fix is present in the source (the runtime scope + the diff probe).
check("V1 runtime scope constant present",
      'RUNTIME_PREFIXES = ("src/", "webui/", "config/")' in src)
check("V2 code_loaded consults the runtime diff",
      "_runtime_diff(served)" in src and "def _runtime_diff(" in src)


def _git(cwd, *args):
    return subprocess.run(["git", "-C", cwd] + list(args), capture_output=True,
                          text=True).stdout.strip()


def _commit(cwd, when):
    env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "-C", cwd, "add", "-A"], capture_output=True)
    subprocess.run(["git", "-C", cwd, "commit", "-qm", when],
                   capture_output=True, env=env)
    return _git(cwd, "rev-parse", "HEAD"), int(_git(cwd, "log", "-1",
                                                    "--format=%ct"))


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _ts_line(epoch):
    # systemctl prints ActiveEnterTimestamp in LOCAL time; show `epoch`.
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))


tmp = tempfile.mkdtemp(prefix="rv2396_")
try:
    subprocess.run(["git", "init", "-q", tmp], capture_output=True)
    os.makedirs(os.path.join(tmp, "src"))
    os.makedirs(os.path.join(tmp, "tests"))
    _write(os.path.join(tmp, "src", "a.py"), "x = 1\n")

    # c1 — the commit the running process was started from.
    c1, t1 = _commit(tmp, "2026-01-01T12:00:00")
    # c2 — a tests-only advance (no served code changed).
    _write(os.path.join(tmp, "tests", "t.py"), "y = 1\n")
    c2, _ = _commit(tmp, "2026-01-02T12:00:00")
    # c3 — a docs-only advance.
    _write(os.path.join(tmp, "README.md"), "# doc\n")
    c3, _ = _commit(tmp, "2026-01-03T12:00:00")
    # c4 — a RUNTIME advance (served code changed).
    _write(os.path.join(tmp, "src", "b.py"), "z = 1\n")
    c4, t4 = _commit(tmp, "2026-01-04T12:00:00")

    os.environ["LONGRUN_RV_REPO"] = tmp
    spec = importlib.util.spec_from_file_location("rv_under_test", RV)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def at(head):
        subprocess.run(["git", "-C", tmp, "checkout", "-q", head],
                       capture_output=True)

    # A running process started at c1, HEAD advanced in tests only -> PASS.
    at(c2)
    mod._sys = lambda *a: (_ts_line(t1), 0)
    ok, detail = mod.check_code_loaded()
    check("V3 tests-only advance passes", ok, detail)

    # docs-only advance -> PASS (still no served code).
    at(c3)
    ok, detail = mod.check_code_loaded()
    check("V4 docs-only advance passes", ok, detail)

    # RUNTIME advance -> FAIL, and the detail names the served file.
    at(c4)
    ok, detail = mod.check_code_loaded()
    check("V5 runtime advance fails", (not ok) and "src/b.py" in detail, detail)

    # Process started at/after HEAD -> PASS (the original fast path).
    mod._sys = lambda *a: (_ts_line(t4 + 5), 0)
    ok, detail = mod.check_code_loaded()
    check("V6 started at HEAD passes", ok, detail)

    # Unknown base (no repo / no history) fails SAFE, never green.
    mod._sys = lambda *a: (_ts_line(t1), 0)
    os.environ["LONGRUN_RV_REPO"] = tempfile.mkdtemp(prefix="rv2396_empty_")
    mod2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod2)
    mod2._sys = lambda *a: (_ts_line(t1), 0)
    ok, detail = mod2.check_code_loaded()
    check("V7 unknown base fails safe", not ok, detail)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
