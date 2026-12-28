#!/usr/bin/env python3
"""01f7b1fdd8be — evolve merge syncs the architecture inventory INTO the merge commit.

WHY (2026-12-28): the architecture inventory (`docs/diagrams/...` + the
`docs/ARCHITECTURE.md` block + its stamp) is a DERIVED artifact of the WHOLE
tree — every file and every symbol. A merge that adds a checker or an
acceptance pin therefore makes it stale BY CONSTRUCTION, and nothing
regenerated it: two merges landed this day (a new report-only checker, a new
pin) and reddened two pins (`d7138ea39e81` file/symbol drift, `db8293674e3d`
the countable `report-only checkers` claim) until a follow-up worktree ran the
generator and edited a number.

The merge now does it itself, exactly like the README badge: stage the merge
(`--no-ff --no-commit`), run the REAL `scripts/arch_inventory.py` against the
MERGED index, stage only the derived files it rewrote, commit the merge with
the same message. SELF target only AND only when BOTH `docs/ARCHITECTURE.md`
and `scripts/arch_inventory.py` are tracked (a generic target never executes a
same-named file). A generator failure aborts the merge like a conflict: tree
untouched.

Behavioural, in throwaway repos with a fixture generator that mirrors the real
one's CONTRACT (read the tree, rewrite the derived doc set):
  A  a pin-adding SELF branch -> the merge COMMIT itself carries the
     regenerated inventory (doc + diagram reflect the merged count), a real
     2-parent merge, clean tree, verdict reports the arch step;
  B  a broken generator -> merge aborted, HEAD/tree/doc unchanged, no MERGE_HEAD;
  D  a GENERIC target with a broken same-named generator merges fine and never
     runs it (no arch step in the verdict, doc not synced).

No model, no network, no server. Run:
  python3 tests/acceptance/01f7b1fdd8be_evolve_merge_syncs_the_architecture_inventory_into_the_merge_commit.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="arch-merge-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as ev  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# The fixture generator mirrors the REAL contract: it derives the doc set from
# the tree. A stub that ignored the tree could pass while the shipped mechanism
# was broken; deriving from the acceptance-pin COUNT proves the sync reads the
# MERGED tree.
FIXTURE_GEN = '''#!/usr/bin/env python3
import glob
import os

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
n = len(glob.glob(os.path.join(root, "tests", "acceptance", "*.py")))
with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
    f.write("# fixture arch\\n\\npins=%d\\n" % n)
os.makedirs(os.path.join(root, "docs", "diagrams"), exist_ok=True)
with open(os.path.join(root, "docs", "diagrams",
                       "longrun-architecture-inventory.html"), "w",
          encoding="utf-8") as f:
    f.write("<html>pins=%d</html>\\n" % n)
'''
BROKEN_GEN = "import sys\nprint('arch boom', file=sys.stderr)\nsys.exit(3)\n"


def _mk_repo(name, generator=FIXTURE_GEN):
    """A fixture SELF repo: 1 acceptance pin, a deliberately STALE inventory."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    if generator is not None:
        _write(repo, "scripts/arch_inventory.py", generator)
    _write(repo, "docs/ARCHITECTURE.md", "# fixture arch\n\npins=1\n")
    _write(repo, "docs/diagrams/longrun-architecture-inventory.html",
           "<html>pins=1</html>\n")
    _write(repo, "notes.txt", "line1\nline3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")
    return repo


def _branch(repo, name, mutate):
    wt = os.path.join(TMP, name + "-wt")
    r = _git(repo, "worktree", "add", "-q", "-b", "evo/" + name, wt,
             "Experimental-Refactor")
    assert r.returncode == 0, r.stderr
    mutate(wt)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "evo(%s): fixture change" % name)
    return wt


def _add_pin(wt):
    _write(wt, "tests/acceptance/b.py", "y=1\n")


def _env(repo):
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(TMP, "evo-root")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _clean(repo):
    return _git(repo, "status", "--porcelain").stdout.strip() == ""


def _merge_head(repo):
    return _git(repo, "rev-parse", "--verify", "--quiet",
                "MERGE_HEAD").returncode == 0


def _show(repo, spec):
    return _git(repo, "show", spec).stdout


# ---- A: the inventory lands true IN the merge commit -------------------------
repo = _mk_repo("happy")
_branch(repo, "archhappy", _add_pin)
_env(repo)
out = ev.merge("archhappy")
check("A1 a pin-adding branch merges ok", bool(out.get("ok")), out.get("error"))
_doc = _show(repo, "HEAD:docs/ARCHITECTURE.md")
check("A2 the merged ARCHITECTURE.md carries the MERGED count (2, not stale 1)",
      "pins=2" in _doc, _doc)
_diag = _show(repo, "HEAD:docs/diagrams/longrun-architecture-inventory.html")
check("A3 the merged inventory diagram carries the same count",
      "pins=2" in _diag, _diag)
_parents = _git(repo, "log", "-1", "--format=%P").stdout.split()
_subject = _git(repo, "log", "-1", "--format=%s").stdout.strip()
check("A4 HEAD is a real 2-parent merge commit with the merge message",
      len(_parents) == 2
      and _subject.startswith("merge(evo): integrate archhappy"), _subject)
_diff = _git(repo, "diff", "HEAD^1", "HEAD", "--", "docs").stdout
check("A5 the arch fix is IN the merge commit (not a follow-up)",
      "pins=2" in _diff and "pins=1" in _diff, _diff)
check("A6 the branch pin landed and the tree is clean, no merge left open",
      "y=1" in _show(repo, "HEAD:tests/acceptance/b.py")
      and _clean(repo) and not _merge_head(repo))
check("A7 the verdict reports the arch step",
      bool(out.get("arch_sync")), out)

# ---- E: re-merging the merged branch mints no commit -------------------------
_head_a = _head(repo)
out_e = ev.merge("archhappy")
check("E1 already-up-to-date re-merge is ok and mints NO commit",
      bool(out_e.get("ok")) and _head(repo) == _head_a and _clean(repo)
      and not _merge_head(repo), out_e)

# ---- B: a broken generator aborts the merge, tree untouched ------------------
repo = _mk_repo("broken", generator=BROKEN_GEN)
_branch(repo, "archbroken", _add_pin)
_env(repo)
_head0 = _head(repo)
out = ev.merge("archbroken")
check("B1 a failing generator fails the merge, naming the arch sync",
      out.get("ok") is False and "arch sync" in str(out.get("error") or ""), out)
check("B2 HEAD unchanged, tree clean, no MERGE_HEAD left behind",
      _head(repo) == _head0 and _clean(repo) and not _merge_head(repo))
check("B3 the doc and the pin are exactly as before (nothing half-landed)",
      "pins=1" in _show(repo, "HEAD:docs/ARCHITECTURE.md")
      and _git(repo, "show", "HEAD:tests/acceptance/b.py").returncode != 0)

# ---- D: a GENERIC target never executes a same-named generator ---------------
repo = _mk_repo("generic", generator=BROKEN_GEN)
_branch(repo, "archgeneric", _add_pin)
_env(repo)
out = ev.merge("archgeneric", self_flag=False, repo=repo)
check("D1 a generic merge succeeds despite the broken same-named generator",
      bool(out.get("ok")), out.get("error"))
check("D2 the generic doc was NOT synced and no arch step is reported",
      "pins=1" in _show(repo, "HEAD:docs/ARCHITECTURE.md")
      and "arch_sync" not in out and _clean(repo), out)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
