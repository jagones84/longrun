#!/usr/bin/env python3
"""d269589fea2c — a root-level `pytest --collect-only` reports NO collection errors.

Measured at the repo root before the fix (`python3 -m pytest --collect-only -q`):
10 collection errors while `tests/` itself was green. Three distinct causes:

  a) tests/properties/test_pure_logic.py imported `hypothesis` at module level. It
     is an OPTIONAL dev dependency, so on a machine without it COLLECTION died with
     ModuleNotFoundError before a single test could be deselected. Fix: the file
     now calls `pytest.importorskip("hypothesis")`, so the properties SKIP.
  b) 8 files under skills/data/DirStat_Skill/tests/ were collected by mistake — they
     are skill CONTENT, not the shipped suite, and import `dirstat_skill`, which is
     not on this repo's path. Fix: pyproject `[tool.pytest.ini_options] testpaths`
     bounds a bare run to `tests/`, and `norecursedirs` keeps skills/, benchmarks/,
     data/, .longrun/ and node_modules out even when a path is passed explicitly.
  c) benchmarks/tasks/lhb/02_delivery_cli/hidden/test_convert.py needs $LHB_WS, a
     benchmark harness variable that does not exist here, and raised KeyError.

WHY A SUBPROCESS AND NOT AN IMPORT: the defect lives in pytest's COLLECTION PHASE,
which runs before any test function — only a real root-level invocation can see it.
The output pair that matters is (returncode, the 'error' lines), so both are parsed.

This file starts with a content hash, not `test_`, so pytest's default
`python_files = test_*.py` does not collect it; the battery runs it AS A SCRIPT
(`python3 tests/acceptance/<id>.py`), exactly like every neighbour here.
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# pytest's documented exit codes: 0 = all collected fine, 5 = nothing collected.
# Anything else (1 tests failed / 2 interrupted / 3 internal / 4 usage) is a defect.
OK_CODES = (0, 5)
TIMEOUT = 120

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def _collect_only():
    """Run the root-level collect, bounded, and return (rc, stdout, stderr).

    -q keeps the parsed text small; --collect-only means no test BODY executes, so
    this cannot be slow beyond import time and cannot touch a data store.
    PYTHONDONTWRITEBYTECODE keeps the worktree clean of __pycache__."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            # -rs is load-bearing: without it a bare `-q` run prints only "no tests
            # collected" and the SKIPPED reason for an unmet optional dep never
            # reaches the output, so check 3 could not prove the properties module
            # was reached rather than silently dropped.
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-rs"],
            cwd=REPO, capture_output=True, text=True, timeout=TIMEOUT, env=env,
        )
    except subprocess.TimeoutExpired:
        # A timeout is a hang, never "slow": say so instead of raising a bare error.
        return None, "", "TIMEOUT after %ss in %s" % (TIMEOUT, REPO)
    return proc.returncode, proc.stdout, proc.stderr


def main():
    rc, out, err = _collect_only()
    combined = out + "\n" + err

    if rc is None:
        # Nothing else can be judged without a run: report and stop, with the reason.
        check("0 the collect-only run terminated", False, err)
        print("\n--- collected output (none) ---")
        print(err)
        print("\nd269589fea2c: 1 FAILED - 0 the collect-only run terminated")
        return 1

    # An 'error' line is pytest's collection-error summary marker: in `-q` short
    # summary it is the `ERROR <file>` header. Match the word at line start, case-
    #insensitively, so "ERRORS" and "error " both count.
    error_lines = [ln for ln in combined.splitlines()
                   if re.match(r"\s*errors?\b", ln.strip(), re.IGNORECASE)
                   or re.match(r"\s*ERROR\b", ln.strip())]

    check("1 the run exits 0 (or 5 = no tests collected), got %r" % (rc,),
          rc in OK_CODES, "exit=%s" % (rc,))
    check("2 the output carries no collection-error line",
          error_lines == [], " | ".join(error_lines[:5]))
    # A run that collects NOTHING for the wrong reason (a broken conftest, a bad
    # testpaths) is exactly as red as an error: assert the properties module was
    # SEEN — either collected (hypothesis installed) or skipped (not installed) —
    # so "0 items" can never be a silent no-op standing in for a green.
    # `-rs` prints either form: "SKIPPED [1] path::test: reason" (short summary,
    # what this run emits) or "N skipped". Accept both, and a positive collected
    # count, so "0 items" can never be a silent no-op standing in for a green.
    seen = re.search(r"SKIPPED\s*\[\d+\]|\d+ skipped", combined)
    collected_n = re.search(r"(\d+) tests? collected", combined)
    check("3 the properties module was reached, not silently dropped",
          bool(seen) or (bool(collected_n) and int(collected_n.group(1)) > 0),
          combined.strip().splitlines()[-1] if combined.strip() else "empty")

    print("\n--- parsed pytest output (last 20 lines) ---")
    for ln in combined.strip().splitlines()[-20:]:
        print(ln)

    print()
    if _fails:
        # Print the WHOLE stream on failure: the error file's own message is what
        # names the cause, and a truncated tail would hide it.
        print("--- full stdout ---")
        print(out)
        print("--- full stderr ---")
        print(err)
        print("\nd269589fea2c: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("d269589fea2c: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
