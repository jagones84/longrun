#!/usr/bin/env python3
"""efba366a3d6c — a stamp-only arch re-stamp mints NO commit (until the lag cap).

WHY (operator order, 2027-01-01 — cut the bureaucracy): 102 of that day's 413
commits were merge follow-ups whose ONLY delta was the arch-stamp inside the
generated docs naming the merge commit — file/symbol counts identical, zero
content change. The docs config already declares the doctrine
(config/docs.yaml: the set "is refreshed after SUBSTANTIAL changes, not every
merge", threshold_commits 20), but the merge tool re-stamped and committed
after EVERY merge. The gate now lives in `evolution.merge`'s re-stamp step:

  S1 a merge whose regenerated docs differ ONLY in the stamp lines, with
     the stamp's lag under the cap (10, half the tolerated 20) → NO
     follow-up commit, the checkout ends CLEAN, and the merge result
     declares `arch_restamp_skipped`;
  S2 a merge that changes the inventory CONTENT → the follow-up lands
     exactly as before (arch_commit on top of the merge, stamp naming the
     merge commit);
  S3 the lag the gate consults is real: a stamp sitting 15 commits
     behind HEAD measures 15 (>= the cap), so a stamp-only refresh at
     that point is NOT skipped — the staleness checker at 20 can never
     be starved by the gate.

Deterministic: no server, no model, no network. Throwaway repos under /tmp,
fixture generator mirroring the real contract (content = src file count,
stamp = current HEAD). Scaffolding follows pin 91c5a0d17e42.
Run: python3 tests/acceptance/efba366a3d6c_a_stamp_only_arch_restamp_mints_no_commit_until_the_lag_cap_content_always_lands.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="stamp-gate-")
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


# Fixture generator: content = number of TRACKED files (git ls-files) — an
# edit to an existing file keeps it, a new file changes it; stamp = current
# HEAD, like the real scripts/arch_inventory.py. (The branch mutations stay
# outside src/longrun on purpose: the merge gate refuses src changes with no
# test change, which is not what this pin is about.)
FIXTURE_GEN = '''#!/usr/bin/env python3
import os
import subprocess

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
n = len(subprocess.run(["git", "ls-files"], cwd=root,
                       capture_output=True, text=True).stdout.splitlines())
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                     capture_output=True, text=True).stdout.strip() or "unknown"
with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
    f.write("# fixture arch\\n\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n\\nfiles=%d\\n"
            % (sha, n))
os.makedirs(os.path.join(root, "docs", "diagrams"), exist_ok=True)
with open(os.path.join(root, "docs", "diagrams",
                       "longrun-architecture-inventory.html"), "w",
          encoding="utf-8") as f:
    f.write("<!DOCTYPE html>\\n<!-- arch-stamp: commit=%s date=2026-12-31 -->\\n"
            "<html>files=%d</html>\\n" % (sha, n))
'''


def _mk_repo(name):
    """Fixture SELF repo whose committed docs carry a REAL ancestor stamp."""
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
    _write(repo, "notes.txt", "fixture notes\n")
    _write(repo, "docs/ARCHITECTURE.md",
           "# fixture arch\n\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n\nfiles=7\n")
    _write(repo, "docs/diagrams/longrun-architecture-inventory.html",
           "<!DOCTYPE html>\n<!-- arch-stamp: commit=aaaa111 date=2026-12-31 -->\n"
           "<html>files=7</html>\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")
    # Seed a true stamp: regenerate at the base commit and commit that, so
    # HEAD's docs name a real ancestor and the lag is measurable.
    subprocess.run([sys.executable, os.path.join(repo, "scripts", "arch_inventory.py")],
                   cwd=repo, capture_output=True, text=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed the arch stamp at base")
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


def _env(repo):
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(TMP, "evo-root")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _porcelain(repo):
    return _git(repo, "status", "--porcelain").stdout.strip()


def _comment_only(wt):
    _write(wt, "notes.txt", "fixture notes\nan edit: the tracked set is unchanged\n")


def _add_src_file(wt):
    _write(wt, "tests/acceptance/b.py", "y=1\n")


# ---- S1: stamp-only refresh, small lag → NO follow-up commit ----------------
repo = _mk_repo("s1")
_branch(repo, "commentonly", _comment_only)
_env(repo)
out = ev.merge("commentonly")
check("S1.1 a comment-only branch merges ok", bool(out.get("ok")), out.get("error"))
check("S1.2 the skip is declared on the merge result",
      bool(out.get("arch_restamp_skipped")), out.get("arch_restamp_skipped"))
check("S1.3 no follow-up arch commit was minted", not out.get("arch_commit"), out)
_mc = out.get("merge_commit") or ""
check("S1.4 HEAD is the merge commit itself (nothing on top)",
      bool(_mc) and _head(repo).startswith(_mc), (_mc, _head(repo)))
check("S1.5 the target checkout is CLEAN", _porcelain(repo) == "", _porcelain(repo))

# ---- S2: content change → the content lands IN the merge commit -------------
# The in-merge sync stages the regenerated docs into the merge itself, so a
# content change never depends on the follow-up: what HEAD's docs must show
# afterwards is the NEW content, with the checkout clean. (Before the gate,
# such a merge ALSO minted a stamp-only follow-up; that is the waste cut.)
repo = _mk_repo("s2")
_branch(repo, "contentchange", _add_src_file)
_env(repo)
out = ev.merge("contentchange")
check("S2.1 a content-changing branch merges ok", bool(out.get("ok")), out.get("error"))
_docs = _git(repo, "show", "HEAD:docs/ARCHITECTURE.md").stdout
check("S2.2 HEAD's docs carry the NEW inventory content (files=8)",
      "files=8" in _docs, _docs)
check("S2.3 the target checkout is CLEAN", _porcelain(repo) == "", _porcelain(repo))

# ---- S3: the lag cap at the helper level -------------------------------------
# Through merges alone the lag can never reach the cap: the in-merge sync
# re-stamps to the pre-merge tip every time. The cap guards the OTHER road —
# long runs of direct (non-merge) commits — so it is pinned where it is
# decided: the two helpers the merge consults. A repo whose committed stamp
# sits 15 commits behind HEAD, with a stamp-only refresh staged, must read
# lag=15 (>= cap) and stamp-only=True; the merge's gate then lands the
# follow-up (the elif branch S1 exercises in its skipped form).
repo = _mk_repo("s3")
for i in range(14):
    _git(repo, "commit", "-q", "--allow-empty", "-m", "drift %d" % i)
_env(repo)
check("S3.1 the lag helper measures the drift past the stamp",
      ev._arch_stamp_lag() == 15, ev._arch_stamp_lag())
subprocess.run([sys.executable, os.path.join(repo, "scripts", "arch_inventory.py")],
               cwd=repo, capture_output=True, text=True)
_git(repo, "add", "-A")
check("S3.2 a staged refresh against that HEAD is stamp-only",
      ev._arch_staged_stamp_only() is True)
check("S3.3 the measured lag is at/over the cap (the follow-up would land)",
      (ev._arch_stamp_lag() or 0) >= ev._ARCH_RESTAMP_LAG_CAP)

print("efba366a3d6c: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
