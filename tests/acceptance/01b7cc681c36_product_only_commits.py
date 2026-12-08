#!/usr/bin/env python3
"""01b7cc681c36 — a general rule: commit and push ONLY what the product ships.

Operator, 2026-12-05: 'you have to avoid such kind of Git errors of pushing things
not nominally related to the standard code base, needed for the nominal use of the
tool … in general, for any code base'.

The trigger was real and is in this repo's history: `8542c960` tracked three one-off
experiment scripts (`.patch_b6.py`, `.patch_c1.py`, `.patch_v1621.py`) that the
evolution loop wrote to apply a SINGLE change. They are scratch, never source — yet
they reached the branch. The rule this pins lives in the BUILT-IN prompt (`agent.py`,
`Operating discipline`), so it is a general harness rule that applies to EVERY
project, not a per-workspace one; it is paired here with the mechanical fix: the
three files are out of the index and anchored out of `.gitignore`.

  A  the rule exists and says PRODUCT, with the test that decides membership
  B  it names the scratch class that bit us, and bans it on any branch
  C  it prescribes explicit staging and forbids the blanket `git add -A`
  D  it prescribes the verification of the file list before committing
  E  it carries the recovery (un-index + ignore), the file staying on disk
  F  the tree already OBEYS it: no scratch patch file tracked, the pattern ignored
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def _git(*args):
    return subprocess.run(["git", "-C", ROOT] + list(args),
                          capture_output=True, text=True)


def main():
    src = AGENT
    # The policy is a chain of adjacent string literals; join them before matching
    # prose, or the pin measures Python's line wrapping instead of the rule.
    flat = re.sub(r'"\s*\n\s*"', "", src)

    # A: the rule exists, and the test of membership is what the product NEEDS.
    check("A1 the rule exists", "Commit only what the PRODUCT ships" in flat)
    check("A2 the membership test is 'does the codebase NEED it'",
          "whether the standard codebase NEEDS it" in flat)
    check("A3 it covers the whole lifecycle",
          "build, run or be tested" in flat)

    # B: the class of file that bit us, banned everywhere.
    check("B1 it names the scratch patch class", "*.patch_*.py" in flat)
    check("B2 it includes generated output, logs and backups",
          "generated output" in flat and "logs" in flat and "backups" in flat)
    check("B3 banned on ANY branch, not just production",
          "never be committed or pushed, on any branch" in flat)

    # C: how to stage.
    check("C1 stage the changed paths explicitly", "git add <path>" in flat)
    check("C2 the blanket add is forbidden", "never `git add -A`" in flat)

    # D: verify the file list before committing.
    check("D1 read the file list before the commit",
          "`git show --stat --oneline`" in flat)

    # E: the recovery, and that it is non-destructive.
    check("E1 recovery is un-indexing", "git rm --cached <path>" in flat)
    check("E2 the file stays on disk", "it stays on disk" in flat)
    check("E3 an ignore rule so it cannot come back",
          "so it cannot come back" in flat)

    # F: the tree already complies (behavioural, not a text pin). Guarded: a copy
    # without a git dir (a tarball, a fixture) cannot answer, so the check skips.
    probe = _git("rev-parse", "--is-inside-work-tree")
    if probe.returncode == 0 and probe.stdout.strip() == "true":
        tracked = _git("ls-files").stdout.splitlines()
        stray = [p for p in tracked
                 if re.match(r"\.patch_.*\.py$", os.path.basename(p))]
        check("F1 no scratch patch file is tracked", stray == [], ",".join(stray))
        check("F2 the scratch patch pattern is ignored",
              _git("check-ignore", "-q", ".patch_probe.py").returncode == 0)
    else:
        print("SKIP F1-F2 not inside a git work tree (source copy)")

    print()
    if _fails:
        print("01b7cc681c36: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("01b7cc681c36: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
