#!/usr/bin/env python3
"""3d9a71c5e8b2 — a stamp-only WORKING-TREE delta of a generated doc is not dirt.

WHY (autodebug 20270102-0455, repeat of 20261231-1705 — the class came BACK):
after `evolve.merge` of autodebug-test-register-guard-20270102 (60408a07) the
shared checkout was DIRTY with ` M docs/diagrams/longrun-architecture-inventory.html`
— a delta of 2 lines, both the `arch-stamp: commit=` / `stamp commit=` tokens.
The journal of that turn shows WHY: the `evolve.merge` tool call (04:43:43) has
NO `tool.result` — the turn was preempted at 04:44:00 while the merge was still
running, i.e. AFTER the re-stamp generator had rewritten the inventory in the
WORKING TREE and BEFORE its staging / stamp-only drop ran.

The gate could not see it: `_arch_staged_now()` / `_arch_staged_stamp_only()`
read ONLY the index (`git diff --cached --name-only`), so a regeneration that
never reached the index was invisible to the stamp-only drop path. And the
recovery door refused it too: `restore_trunk` compares BYTES, so a stamp-only
delta read as "UNIQUE edits" and the round deadlocked on a generated file it
must not hand-edit.

The contract this pin fixes:
  1. `evolution._arch_stamp_only_worktree(rel, ref)` classifies a WORKING-TREE
     delta against `ref` with `_stamp_normalised` — stamp tokens only → True,
     any content change → False, a STAGED change → False (never dropped);
  2. (a) a merge that finds the shared checkout dirty with a stamp-only
     working-tree delta of a generated doc DROPS it and proceeds, leaving
     `git status --porcelain` empty — no deadlock, no dirty checkout;
  3. (b) `restore_trunk` accepts a stamp-only delta (restores it) and still
     REFUSES a real content change;
  4. (c) a stamp-only delta that is STAGED is not silently dropped by the
     working-tree path, and a content change in the tree is still refused;
  5. (d) a MIXED dirty set (stamp-only doc + a real edit) refuses the merge and
     drops NOTHING — the drop is all-or-nothing and SCOPED to the validated
     paths (`_drop_arch_refresh(paths)` never restores an unclassified doc);
  6. (e) a STAGED change on ANOTHER generated doc refuses the merge and its
     unique work survives in the index and on disk;
  7. (f) a PAUSED merge (MERGE_HEAD) never takes the working-tree drop branch.

Deterministic: throwaway `git init` repos under /tmp, no network, no model,
no server. Scaffolding follows pin 91c5a0d17e42.
Run: python3 tests/acceptance/3d9a71c5e8b2_a_stamp_only_working_tree_delta_of_a_generated_doc_is_never_left_dirty_by_a_merge_or_refused_by_restore_trunk.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="stamp-wt-")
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


# The fixture generator mirrors the real contract: content from the tree,
# stamp = CURRENT HEAD.
FIXTURE_GEN = '''#!/usr/bin/env python3
import glob
import os
import subprocess

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
n = len(glob.glob(os.path.join(root, "tests", "acceptance", "*.py")))
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                     capture_output=True, text=True).stdout.strip() or "unknown"
with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
    f.write("# fixture arch\\n\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n\\npins=%d\\n"
            % (sha, n))
os.makedirs(os.path.join(root, "docs", "diagrams"), exist_ok=True)
with open(os.path.join(root, "docs", "diagrams",
                       "longrun-architecture-inventory.html"), "w",
          encoding="utf-8") as f:
    f.write("<!DOCTYPE html>\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n"
            "<html>pins=%d</html>\\n" % (sha, n))
'''

INV = "docs/diagrams/longrun-architecture-inventory.html"


def _mk_repo(name):
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    _write(repo, "scripts/arch_inventory.py", FIXTURE_GEN)
    _write(repo, "docs/ARCHITECTURE.md",
           "# fixture arch\n\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n\npins=1\n")
    _write(repo, INV,
           "<!DOCTYPE html>\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n"
           "<html>pins=1</html>\n")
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


def _porcelain(repo):
    return _git(repo, "status", "--porcelain").stdout.strip()


def _dirty_paths(repo):
    return [ln[3:].strip() for ln in
            _git(repo, "status", "--porcelain").stdout.splitlines() if ln.strip()]


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


# ---- 0: the classifier itself, over a WORKING-TREE-only delta ---------------
repo = _mk_repo("classify")
_env(repo)
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
# a stamp-only rewrite (what the generator does at a moved HEAD), UNSTAGED
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=bbbb222"))
check("0a an UNSTAGED stamp-only delta classifies as stamp-only",
      ev._arch_stamp_only_worktree(INV, "HEAD") is True,
      _git(repo, "diff", "--numstat", "--", INV).stdout)
check("0b the checkout really is dirty (the delta is in the WORKING TREE only)",
      _dirty_paths(repo) == [INV], _porcelain(repo))
check("0c a path OUTSIDE the generated set is never classified stamp-only",
      ev._arch_stamp_only_worktree("src/longrun/m.py", "HEAD") is False)
# a real content change is NOT stamp-only
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=bbbb222")
       .replace("pins=1", "pins=99"))
check("0d a content change beside the stamp is NOT stamp-only",
      ev._arch_stamp_only_worktree(INV, "HEAD") is False)
# a STAGED change is never dropped by the working-tree path
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=bbbb222"))
_git(repo, "add", "--", INV)
check("0e a STAGED stamp-only delta is NOT dropped by the working-tree path",
      ev._arch_stamp_only_worktree(INV, "HEAD") is False)
_git(repo, "reset", "-q", "HEAD", "--", INV)
_git(repo, "checkout", "--", INV)
check("0f the fixture is clean again", _porcelain(repo) == "", _porcelain(repo))

# ---- A: a merge DROPS a stamp-only working-tree delta and stays clean -------
repo = _mk_repo("merge")
_branch(repo, "stampwt", _add_pin)
_env(repo)
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
# simulate the preempted re-stamp: the generator rewrote the doc, nobody staged
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=bbbb222"))
check("A1 the shared checkout is DIRTY with a stamp-only delta before the merge",
      _dirty_paths(repo) == [INV], _porcelain(repo))
out = ev.merge("stampwt")
check("A2 the merge SUCCEEDS (the stamp-only leftover is not a deadlock)",
      bool(out.get("ok")), out.get("error"))
check("A3 the merge DECLARES the dropped working-tree stamp delta",
      bool(out.get("arch_worktree_stamp_dropped")), out)
check("A4 the shared checkout ends CLEAN", _porcelain(repo) == "", _porcelain(repo))
check("A5 the branch content really landed",
      "y=1" in _git(repo, "show", "HEAD:tests/acceptance/b.py").stdout)

# ---- B: restore_trunk accepts a stamp-only delta, refuses a content change ---
repo = _mk_repo("restore")
_env(repo)
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=cccc333"))
r = ev.restore_trunk("Experimental-Refactor")
check("B1 restore_trunk ACCEPTS a stamp-only delta (not 'UNIQUE edits')",
      bool(r.get("ok")) and INV in (r.get("restored") or []), r)
check("B2 the checkout is clean after the restore", _porcelain(repo) == "",
      _porcelain(repo))
# a REAL content change is still refused
_write(repo, INV, _head_blob.replace("pins=1", "pins=42"))
r2 = ev.restore_trunk("Experimental-Refactor")
check("B3 restore_trunk still REFUSES a real content change",
      r2.get("ok") is False and INV in (r2.get("refused") or []), r2)
check("B4 the refused content change is still on disk (never lost)",
      "pins=42" in open(_inv, encoding="utf-8").read())
_git(repo, "checkout", "--", INV)

# ---- C: a stamp-only delta of a NON-generated file is still refused ----------
repo = _mk_repo("nongen")
_env(repo)
_arch = os.path.join(repo, "docs", "ARCHITECTURE.md")
# ARCHITECTURE.md IS in the generated set (config/docs.yaml) — use a source file
_write(repo, "src/longrun/m.py", "v=2\n")
r3 = ev.restore_trunk("Experimental-Refactor")
check("C1 a real edit to a source file is still REFUSED by restore_trunk",
      r3.get("ok") is False and "src/longrun/m.py" in (r3.get("refused") or []), r3)

# ---- D: a MIXED dirty set is still refused, and NOTHING is dropped ----------
repo = _mk_repo("mixed")
_branch(repo, "stampmix", _add_pin)
_env(repo)
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=dddd444"))
_write(repo, "src/longrun/m.py", "v=999\n")   # a REAL unique edit beside it
out_d = ev.merge("stampmix")
check("D1 a MIXED dirty set (stamp-only doc + a real source edit) is REFUSED",
      out_d.get("ok") is False and "DIRTY" in str(out_d.get("error") or ""), out_d)
check("D2 the real source edit SURVIVED the refusal (nothing dropped)",
      "v=999" in open(os.path.join(repo, "src/longrun/m.py"),
                      encoding="utf-8").read())
check("D3 the stamp-only doc was NOT dropped either (all-or-nothing)",
      "dddd444" in open(_inv, encoding="utf-8").read(), _porcelain(repo))
_git(repo, "checkout", "--", INV)
_git(repo, "checkout", "--", "src/longrun/m.py")

# ---- E: a STAGED change on ANOTHER generated doc is never clobbered --------
repo = _mk_repo("stagedother")
_branch(repo, "stampso", _add_pin)
_env(repo)
_arch = os.path.join(repo, "docs", "ARCHITECTURE.md")
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=eeee555"))
_write(repo, "docs/ARCHITECTURE.md",
       open(_arch, encoding="utf-8").read() + "\nUNIQUE STAGED WORK\n")
_git(repo, "add", "--", "docs/ARCHITECTURE.md")
out_e = ev.merge("stampso")
check("E1 a staged change on another generated doc REFUSES the merge",
      out_e.get("ok") is False and "DIRTY" in str(out_e.get("error") or ""), out_e)
check("E2 the staged unique work is still in the index and on disk",
      "UNIQUE STAGED WORK" in open(_arch, encoding="utf-8").read()
      and "docs/ARCHITECTURE.md" in _git(repo, "diff", "--cached",
                                          "--name-only").stdout,
      _porcelain(repo))
check("E3 the stamp-only doc was not dropped while another path was staged",
      "eeee555" in open(_inv, encoding="utf-8").read(), _porcelain(repo))
_git(repo, "reset", "-q", "HEAD", "--", "docs/ARCHITECTURE.md")
_git(repo, "checkout", "--", "docs/ARCHITECTURE.md", INV)

# ---- F: a PAUSED merge (MERGE_HEAD) never takes the working-tree drop path --
repo = _mk_repo("paused")
_branch(repo, "stamppause", _add_pin)
_env(repo)
_inv = os.path.join(repo, INV)
_head_blob = _git(repo, "show", "HEAD:" + INV).stdout
_write(repo, INV, _head_blob.replace("commit=aaaa111", "commit=ffff666"))
# fake a paused merge: MERGE_HEAD present, the doc STAGED as the merge content
_git(repo, "add", "--", INV)
_git(repo, "update-ref", "MERGE_HEAD", "HEAD")
out_f = ev.merge("stamppause")
_git(repo, "update-ref", "-d", "MERGE_HEAD")
# The invariant is that the WORKING-TREE drop branch is never taken while a
# merge is paused (MERGE_HEAD present): a paused merge resumes its own staged
# content, it must not have a generated doc restored under it.
check("F1 a paused merge never takes the working-tree stamp-drop branch",
      "arch_worktree_stamp_dropped" not in out_f, out_f)
check("F2 the paused-merge path still reports a result (no crash)",
      isinstance(out_f, dict) and "ok" in out_f, out_f)
_git(repo, "reset", "-q", "HEAD", "--", INV)
_git(repo, "checkout", "--", INV)

import shutil as _shutil  # noqa: E402
_shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
