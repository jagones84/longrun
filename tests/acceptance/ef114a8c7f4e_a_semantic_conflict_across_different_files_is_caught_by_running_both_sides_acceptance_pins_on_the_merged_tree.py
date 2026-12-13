#!/usr/bin/env python3
"""ef114a8c7f4e — test oracle: semantic conflict across DIFFERENT files.

SAM-lite (arXiv 2310.02395, Detecting Semantic Conflicts with Unit Tests):
generated/changed acceptance pins are partial specifications. When one side
changes a behaviour in lib.py and the other side adds a caller + pin in
different files, git merges CLEAN and only the pin on the MERGED tree sees
the clash. merge() runs both sides' changed pins post-merge: red = RED
verdict with the restore tag. Green oracle = ok. No pin changed = honest
"no oracle" signal, never a silent pass.

Deterministic and offline: throwaway repos, no network.
"""
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:600]) if detail and not ok else ""))


def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


BASE_LIB = 'def greet(name):\n    return "hi " + name\n'
PIN = (
    "import os, sys\n"
    "sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))\n"
    "from lib import greet\n"
    "assert greet('bob') == 'hi bob', greet('bob')\n"
    "print('PIN GREEN')\n"
)


def make_repo(tag):
    tmp = tempfile.mkdtemp(prefix="evo-oracle-%s-" % tag)
    shared, evo_root = os.path.join(tmp, "shared"), os.path.join(tmp, "evo")
    os.makedirs(shared)
    os.makedirs(evo_root)
    for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
              ("checkout", "-b", "trunk")):
        git(*a, cwd=shared)
    write(os.path.join(shared, "lib.py"), BASE_LIB)
    git("add", "lib.py", cwd=shared)
    git("commit", "-m", "base", cwd=shared)
    return shared, evo_root


def env(shared, evo_root):
    os.environ["LONGRUN_EVO_REPO"] = shared
    os.environ["LONGRUN_EVO_ROOT"] = evo_root
    os.environ["LONGRUN_EVO_MERGE"] = "trunk"
    os.environ["LONGRUN_EVO_BASE"] = "trunk"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def worktree(shared, evo_root, name):
    wt = os.path.join(evo_root, "evo-" + name)
    git("worktree", "add", "-b", "evo/" + name, wt, cwd=shared)
    return wt


from longrun.core import evolution  # noqa: E402

# ---- A: branch changes lib behaviour, trunk adds caller+pin -> RED oracle ---
shared, evo_root = make_repo("a")
wt = worktree(shared, evo_root, "behave")
write(os.path.join(wt, "lib.py"), 'def greet(name):\n    return "hey " + name\n')
git("commit", "-am", "evo(behave): change greeting", cwd=wt)
write(os.path.join(shared, "caller.py"), "from lib import greet\nprint(greet('bob'))\n")
write(os.path.join(shared, "tests", "acceptance", "t_pin.py"), PIN)
git("add", "caller.py", "tests/acceptance/t_pin.py", cwd=shared)
git("commit", "-m", "trunk: caller + pin expecting hi", cwd=shared)
env(shared, evo_root)
out = evolution.merge("behave")
check("A1 semantic clash makes merge() RED verdict", out.get("ok") is False, out)
check("A2 oracle names the failing pin",
      "t_pin.py" in str((out.get("test_oracle") or {}).get("failed") or []), out.get("test_oracle"))
check("A3 restore tag offered for rollback", bool(out.get("restore")), out.get("restore"))
check("A4 merged tree carries both sides (clean merge happened)",
      open(os.path.join(shared, "lib.py"), encoding="utf-8").read().strip().endswith('"hey " + name')
      and os.path.exists(os.path.join(shared, "caller.py")))

# ---- B: compatible sides, green oracle -> ok ---------------------------------
shared, evo_root = make_repo("b")
wt = worktree(shared, evo_root, "compat")
write(os.path.join(wt, "extra.py"), "EXTRA = 1\n")
git("add", "extra.py", cwd=wt)
git("commit", "-m", "evo(compat): add extra", cwd=wt)
write(os.path.join(shared, "caller.py"), "from lib import greet\nprint(greet('bob'))\n")
write(os.path.join(shared, "tests", "acceptance", "t_pin.py"), PIN)
git("add", "caller.py", "tests/acceptance/t_pin.py", cwd=shared)
git("commit", "-m", "trunk: caller + pin", cwd=shared)
env(shared, evo_root)
out = evolution.merge("compat")
check("B1 compatible merge is ok", out.get("ok") is True, out)
check("B2 oracle green on merged tree",
      (out.get("test_oracle") or {}).get("failed") == [], out.get("test_oracle"))

# ---- C: no pin changed either side -> honest no-oracle, still merges --------
shared, evo_root = make_repo("c")
wt = worktree(shared, evo_root, "plain")
write(os.path.join(wt, "extra.py"), "EXTRA = 2\n")
git("add", "extra.py", cwd=wt)
git("commit", "-m", "evo(plain): add extra", cwd=wt)
env(shared, evo_root)
out = evolution.merge("plain")
check("C1 no-pin merge is ok", out.get("ok") is True, out)
check("C2 oracle honestly says no oracle",
      out.get("test_oracle") == "no acceptance test changed on either side — no oracle",
      out.get("test_oracle"))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
