"""fffa47a430be — `evolve.commit` refuses gitignored paths.

2026-12-17: history shows trash/, reports/, .patch_*.py and .agent-*.py were
tracked by accident (8542c960, c28f143f, 88f774c). `git add -A` respects
.gitignore for NEW files, but a path already in the index keeps staging its
edits even when ignored — so the guard must check the STAGED set against
`git ls-files -i --exclude-standard -c` (and `git check-ignore` as fallback),
unstage the offenders, and refuse with a named error. The file stays on disk.
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "src"))
import longrun.core.evolution as E  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail) if detail else ""))


_src = inspect.getsource(E.commit)
check("commit checks the staged set against tracked-ignored paths",
      "ls-files" in _src and "-i" in _src and "exclude-standard" in _src)
check("commit falls back to check-ignore for staged paths",
      "check-ignore" in _src)
check("commit unstages offenders (restore --staged) instead of deleting",
      "restore" in _src and "--staged" in _src)
check("commit refuses with a named error listing the paths",
      "refusing to commit gitignored path" in _src)
_add = _src.find("add\", \"-A\"")
_guard = _src.find("refusing to commit gitignored path")
# The guard must sit AFTER the staging and BEFORE the first status read that
# FOLLOWS it. `find()` from 0 breaks as soon as ANY earlier `status --porcelain`
# exists in the body — the visual-artifact gate reads one BEFORE staging
# (55361331), so the ordering check must start from the guard's own position.
_after_guard = _src.find("status\", \"--porcelain\"", _guard)
check("guard runs AFTER add -A, BEFORE the status/commit",
      -1 not in (_add, _guard, _after_guard) and _add < _guard < _after_guard,
      (_add, _guard, _after_guard))
check("guard is scoped to the worktree path, not the main checkout",
      "_git([\"diff\", \"--cached\"" in _src and "path)" in _src)

print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
