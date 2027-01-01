#!/usr/bin/env python3
"""evolve.merge must VERIFY its result before reporting ok.

WHY (autodebug 20261230-1915): evolve.merge{self:true} returned ok=true with
merge_commit 2d0b8c38bb04 and a restore tag, but that object did not exist,
the trunk never moved, and no restore tag was created. A second identical
call merged correctly. The merge path composed ok:True from _head_sha()
without proving the commit exists, is an ancestor of the target branch, or
that the branch was actually integrated -- a success surface that can lie.

Covers:
  A helper refuses a sha git cat-file -e cannot resolve (the symptom)
  B helper refuses a real commit NOT an ancestor of the target branch
  C helper refuses when branch tip not integrated (trunk unmoved)
  D helper accepts a genuine merge commit
  E a genuine evolution.merge() still returns ok, merge_commit resolves
  F re-merging an already-integrated branch is a truthful no-op ok

Deterministic offline: throwaway repos under temp dir.
Run: python3 tests/acceptance/b035f4860a3d_evolve_merge_verifies_result_before_reporting_ok.py
"""
import os, shutil, subprocess, sys, tempfile
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))
RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:600]) if detail and not ok else ""))
def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)
_TMPDIRS = []
def make_repo(tag):
    tmp = tempfile.mkdtemp(prefix="evo-verify-%s-" % tag); _TMPDIRS.append(tmp)
    shared, evo_root = os.path.join(tmp, "shared"), os.path.join(tmp, "evo")
    os.makedirs(shared); os.makedirs(evo_root)
    for a in (("init",), ("config","user.email","t@t"), ("config","user.name","t"), ("checkout","-b","trunk")):
        git(*a, cwd=shared)
    return shared, evo_root
def env(shared, evo_root):
    os.environ["LONGRUN_EVO_REPO"]=shared; os.environ["LONGRUN_EVO_ROOT"]=evo_root
    os.environ["LONGRUN_EVO_MERGE"]="trunk"; os.environ["LONGRUN_EVO_BASE"]="trunk"; os.environ["LONGRUN_EVO_ENABLED"]="1"
def write(path, text):
    with open(path,"w",encoding="utf-8") as f: f.write(text)
def head(cwd): return git("rev-parse","HEAD",cwd=cwd).stdout.strip()
from longrun.core import evolution
check("0 helper exists", callable(getattr(evolution,"verify_merge_result",None)))
shared, evo_root = make_repo("main")
write(os.path.join(shared,"m.py"),"x = 1\n"); git("add","m.py",cwd=shared); git("commit","-m","base",cwd=shared)
pre_head = head(shared)
wt = os.path.join(evo_root,"evo-clean"); git("worktree","add","-b","evo/clean",wt,cwd=shared)
write(os.path.join(wt,"m.py"),"x = 2\n"); git("commit","-am","evo(clean): bump x",cwd=wt)
branch_tip = git("rev-parse","evo/clean",cwd=shared).stdout.strip()
env(shared, evo_root)
_bogus = "2d0b8c38bb04" + "0"*28
_r = evolution.verify_merge_result(_bogus,"trunk","evo/clean",pre_head)
check("A1 nonexistent merge_commit is refused", _r.get("ok") is False, _r)
check("A2 refusal names unresolvable commit", "cat-file" in str(_r.get("error") or "") or "resolve" in str(_r.get("error") or ""), _r)
_r = evolution.verify_merge_result(branch_tip,"trunk","evo/clean",pre_head)
check("B1 non-ancestor commit is refused", _r.get("ok") is False, _r)
check("B2 refusal names ancestry", "ancestor" in str(_r.get("error") or ""), _r)
_r = evolution.verify_merge_result(pre_head,"trunk","evo/clean",pre_head)
check("C1 unmoved trunk with unintegrated branch is refused", _r.get("ok") is False, _r)
out = evolution.merge("clean")
check("E1 genuine merge returns ok", out.get("ok") is True, out)
_mc = out.get("merge_commit") or ""; _th = head(shared)
check("E2 merge_commit resolves", bool(_mc) and git("cat-file","-e","%s^{commit}"%_mc,cwd=shared).returncode==0, out)
check("E3 merge_commit is ancestor of trunk", git("merge-base","--is-ancestor",_mc,"trunk",cwd=shared).returncode==0, out)
check("E4 merge_commit is trunk tip (state moved)", _th.startswith(_mc) and _th!=pre_head, out)
check("E5 branch change on trunk", open(os.path.join(shared,"m.py"),encoding="utf-8").read()=="x = 2\n")
_r = evolution.verify_merge_result(_th,"trunk","evo/clean",pre_head)
check("D1 genuine merge commit verifies", _r.get("ok") is True, _r)
out2 = evolution.merge("clean")
check("F1 re-merge integrated branch ok", out2.get("ok") is True, out2)
check("F2 no-op merge_commit is real trunk HEAD", head(shared).startswith(out2.get("merge_commit") or "\x00"), out2)
for _d in _TMPDIRS: shutil.rmtree(_d, ignore_errors=True)
print("---"); print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
