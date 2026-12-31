#!/usr/bin/env python3
"""2670cd78f094 — check.sh AUTO-REGENERATES the derived docs, then re-verifies.

WHY (2026-12-31): adding ONE acceptance file made `scripts/check.sh` step [9/9]
go RED twice — README's badge count (tests/badge_sync.py) and the architecture
inventory (scripts/arch_inventory.py) — and the 5-minute battery red as well,
until a contributor opened a worktree and regenerated BOTH by hand. A derived
number must be COMPUTED, never hand-edited; the old gate only told you to run
the generator. The step now does it FOR you: when `--check` is stale it runs the
WRITE mode and re-checks, so a new file needs no manual doc edit. It stays a
GATE (a generator that cannot reach consistency is still a FAIL) and the
committed-match invariant keeps its owners — the battery pins (d7138ea39e81,
85d1f310d7b0) and the merge's own sync (evolution._run_badge_sync/_run_arch_sync).

Two halves:
  A  the CONTRACT — check.sh verifies each artefact with `--check` AND carries a
     WRITE-mode fallback (so the pin cannot drift from check.sh);
  B  the BEHAVIOUR — in a throwaway repo with the REAL generators, a fresh
     acceptance file leaves `--check` red, the auto-regen commands make it green,
     and the artefacts carry the real count / list the fresh file.

Deterministic, offline: temp git repos, no server, no model, no network.
Run: python3 tests/acceptance/2670cd78f094_check_sh_auto_regenerates_the_badge_and_arch_inventory_so_a_fresh_acceptance_file_needs_no_manual_doc_edit.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail[:300])) if detail and not ok else ""))


def _run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120)


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# ---- A. contract: check.sh verifies AND auto-regenerates both artefacts ------
SH = open(os.path.join(REPO, "scripts", "check.sh"), encoding="utf-8").read()
check("A1 badge: check.sh verifies the count with --check",
      "python3 tests/badge_sync.py --check" in SH)
check("A2 badge: check.sh carries a WRITE-mode fallback (auto-regen, not only a message)",
      re.search(r"python3\s+tests/badge_sync\.py\s+>/dev/null", SH) is not None)
check("A3 arch: check.sh verifies the inventory with --check",
      "python3 scripts/arch_inventory.py --check" in SH)
check("A4 arch: check.sh carries a WRITE-mode fallback (auto-regen)",
      re.search(r"python3\s+scripts/arch_inventory\.py\s+>/dev/null", SH) is not None)
check("A5 it is still a GATE (a stale tree that regen cannot fix sets FAIL)",
      'echo "[9/9] arch     : FAIL' in SH and SH.count("FAIL=1") >= 5)

# ---- B. behaviour: a fresh file needs no manual doc edit ---------------------
BADGE = "battery-%d%%2F%d%%20tests"
PROSE = "The suite is %d/%d tests"
ARCH_MD = ("# Longrun Architecture\n\n"
           "## Complete module inventory\n\n"
           "<!-- arch-inventory:begin -->\nstale\n<!-- arch-inventory:end -->\n")


def build_tree(root):
    os.makedirs(os.path.join(root, "tests", "acceptance"))
    os.makedirs(os.path.join(root, "scripts"))
    os.makedirs(os.path.join(root, "config"))
    os.makedirs(os.path.join(root, "docs", "diagrams"))
    os.makedirs(os.path.join(root, "src"))
    shutil.copy(os.path.join(REPO, "tests", "badge_sync.py"),
                os.path.join(root, "tests", "badge_sync.py"))
    shutil.copy(os.path.join(REPO, "scripts", "arch_inventory.py"),
                os.path.join(root, "scripts", "arch_inventory.py"))
    _write(root, "tests/acceptance/a.py", "x=1\n")
    _write(root, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(root, "config/docs.yaml", "arch_staleness:\n  files: []\n")
    _write(root, "src/sample.py", "def hello():\n    return 1\n")
    _write(root, "docs/ARCHITECTURE.md", ARCH_MD)
    _write(root, "docs/diagrams/.keep", "")
    _write(root, "README.md",
           "# fixture\n\n"
           "![tests](https://img.shields.io/badge/battery-9999%2F9999%20tests-blue.svg)\n\n"
           "The suite is 9999/9999 tests.\n")
    _run(["git", "init", "-q"], root)
    _run(["git", "add", "-A"], root)
    _run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
          "commit", "-qm", "seed"], root)


def main():
    tmp = tempfile.mkdtemp(prefix="doc-regen-")
    try:
        build_tree(tmp)
        badge = os.path.join(tmp, "tests", "badge_sync.py")
        arch = os.path.join(tmp, "scripts", "arch_inventory.py")

        # the contributor adds ONE fresh acceptance file (no doc edit of any kind)
        _write(tmp, "tests/acceptance/b_fresh_pin.py", "y=1\n")
        _run(["git", "add", "tests/acceptance/b_fresh_pin.py"], tmp)

        pre_badge = _run([sys.executable, badge, "--check"], tmp)
        pre_arch = _run([sys.executable, arch, "--check"], tmp)
        check("B1 anti-vacuity: the fresh file really reddens BOTH checks",
              pre_badge.returncode != 0 and pre_arch.returncode != 0,
              "badge=%d arch=%d" % (pre_badge.returncode, pre_arch.returncode))

        # the auto-regen commands check.sh runs (WRITE mode), then re-verify
        w_badge = _run([sys.executable, badge], tmp)
        w_arch = _run([sys.executable, arch], tmp)
        check("B2 the write-mode generators exit 0 (auto-regen succeeds)",
              w_badge.returncode == 0 and w_arch.returncode == 0,
              "badge=%d arch=%d" % (w_badge.returncode, w_arch.returncode))

        post_badge = _run([sys.executable, badge, "--check"], tmp)
        post_arch = _run([sys.executable, arch, "--check"], tmp)
        check("B3 after auto-regen BOTH checks are GREEN (no manual edit needed)",
              post_badge.returncode == 0 and post_arch.returncode == 0,
              "badge=%d arch=%d :: %s" % (post_badge.returncode,
                                          post_arch.returncode,
                                          (post_arch.stdout + post_arch.stderr)))

        readme = open(os.path.join(tmp, "README.md"), encoding="utf-8").read()
        check("B4 the README badge carries the REAL count (2: a.py + the fresh file)",
              (BADGE % (2, 2)) in readme and (PROSE % (2, 2)) in readme,
              readme[:200])

        md = open(os.path.join(tmp, "docs", "ARCHITECTURE.md"), encoding="utf-8").read()
        html = open(os.path.join(tmp, "docs", "diagrams",
                                 "longrun-architecture-inventory.html"),
                    encoding="utf-8").read()
        check("B5 the inventory lists the fresh file in BOTH documents",
              "tests/acceptance/b_fresh_pin.py" in md
              and "tests/acceptance/b_fresh_pin.py" in html)
        check("B6 the inventory body was really regenerated (the seed file is there too)",
              "src/sample.py" in md and "src/sample.py" in html)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
