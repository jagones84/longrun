#!/usr/bin/env python3
"""PIN — an acceptance fixture temp dir never lands in the CHECKOUT ROOT.

autodebug 20270101-0507 (severity low, leaked_temp_dir): `tempfile.mkdtemp(...
 dir=REPO)` mints its directory in the repository root, and the only cleanup was
`atexit.register(shutil.rmtree, ...)`. A battery that KILLS the process (timeout,
SIGKILL, crash) runs no atexit handler, so the directory stayed for ever as
untracked debris (`?? sf-v183ws-*`), and `git status --short` was non-empty — which
blocks `evolve.merge` and `restore_trunk` on the shared checkout.

The rule this pins: a test that needs its fixture INSIDE the repo puts it under
`<repo>/.longrun/scratch/`, which is gitignored by `.longrun/` (`.gitignore:222`),
so a killed process cannot dirty the tree. `dir=REPO` anywhere under
`tests/acceptance/` is the defect.

RED without the fix: 4 modules passed `dir=REPO` (e1ec6136c323, e1eecfed70f8,
ed5465b9220d, e3684d931378). GREEN after: none does, and `.longrun/` really is
gitignored so the scratch home is safe.
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ACC = os.path.join(REPO, "tests", "acceptance")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# A — no acceptance module mints a fixture directory in the checkout ROOT.
# A temporary edit-then-revert probe of the pattern itself is not needed:
# the regex is the exact call shape `tempfile.mkdtemp(..., dir=REPO)`.
pat = re.compile(r"mkdtemp\s*\([^)]*\bdir\s*=\s*REPO\b")
offenders = []
_SELF = os.path.basename(__file__)
for name in sorted(os.listdir(ACC)):
    if not name.endswith(".py") or name == _SELF:
        continue   # this pin quotes the defect shape in its own assertions
    path = os.path.join(ACC, name)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        continue
    if pat.search(text):
        offenders.append(name)
check("A1 no acceptance module passes dir=REPO to tempfile.mkdtemp",
      not offenders, offenders)

# B — the pattern really WOULD be caught (the regex is not a no-op).
check("B1 the detector catches the defect shape",
      bool(pat.search('work = tempfile.mkdtemp(prefix="x-", dir=REPO)')))
check("B2 the detector ignores an unrelated mkdtemp",
      not pat.search('work = tempfile.mkdtemp(prefix="x-")'))

# C — the fixture home the fix uses is gitignored, so a killed process cannot
# dirty the tree (the whole point: atexit does not run on SIGKILL).
try:
    r = subprocess.run(["git", "-C", REPO, "check-ignore", "-q", os.path.join(
        ".longrun", "scratch", "probe")], capture_output=True, timeout=30)
    ignored = r.returncode == 0
    detail = (r.stderr or b"").decode("utf-8", "replace")[:200]
    check("C1 .longrun/scratch is gitignored (a leaked fixture there cannot dirty the tree)",
          ignored, detail)
except Exception as exc:  # noqa: BLE001
    check("C1 .longrun/scratch is gitignored (a leaked fixture there cannot dirty the tree)",
          False, exc)

# D — the modules the register entry named now resolve their fixture under it.
for mod in ("e1ec6136c323_fs_edit_aliases.py",
            "e1eecfed70f8_fs_edit_heals_a_unique_stale_search_by_whitespace_and_blank_line_tolerant_re_anchor_and_refuses_when_ambiguous.py",
            "ed5465b9220d_hard.py", "e3684d931378_chat_core.py"):
    path = os.path.join(ACC, mod)
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        text = ""
    ok = ("_SCRATCH" in text and ".longrun" in text)
    check("D %s mints its fixture under the scratch home" % mod, ok)

print("\n%d/%d checks" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
