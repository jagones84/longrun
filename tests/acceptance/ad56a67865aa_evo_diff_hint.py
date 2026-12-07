#!/usr/bin/env python3
"""ad56a67865aa — evolve.diff never clips silently: a truncated diff carries a hint.

Found in the self-evolution controller: `evolve.diff` capped the returned diff at
`limit` lines (default 400) and reported `truncated: true` — but nothing about how
much was dropped or where to read the rest, so an agent could merge an experiment
believing it had seen the whole diff. The reply now carries a `hint` naming the
cap, the total and the worktree path. Deterministic, fixture repo, no network.
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "src", "longrun", "m.py"), "w") as f:
        f.write("v=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402

    c = ev.create("big")
    with open(os.path.join(c["path"], "src", "longrun", "m.py"), "w") as f:
        f.write("\n".join("line %d" % i for i in range(60)) + "\n")
    _git(c["path"], "commit", "-aqm", "big change")

    big = ev.diff("big", limit=5)
    check("A a diff over the cap reports truncated + a hint naming the rest",
          big.get("ok") and big.get("truncated") is True and "hint" in big
          and "clipped" in big.get("hint", "") and c["path"] in big.get("hint", ""),
          big.get("hint"))
    check("B the returned diff is exactly the cap",
          len(big["diff"].splitlines()) == 5, len(big["diff"].splitlines()))
    small = ev.diff("big", limit=1000)
    check("C a diff under the cap is NOT truncated and carries no hint",
          small.get("ok") and small.get("truncated") is False and "hint" not in small,
          small.get("hint"))
    ev.abandon("big")
    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---\nv1505: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
