#!/usr/bin/env python3
"""aa6f6bc72060 — MANY sessions/agents may self-evolve at once without racing git.

RSI requirement 2 (2026-12-03). Multiple WebUI sessions, team leads and dispatched
subagents may each run `selfevolve` — each in its OWN worktree/branch — and they all
share ONE `.git`. Without serialisation, concurrent `worktree add` / `merge` /
`stash create` mutate the same refs and index and can corrupt a merge. `core/
evolution.evo_lock` is a cross-process mutex around the MUTATING verbs (reads never
take it). This test drives the REAL controller on a fixture repo from several
threads and asserts: the lock is re-entrant, N parallel creates ALL succeed, the
repo stays intact, and two creates of the SAME name cannot both win.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/aa6f6bc72060_evo_parallel_safe.py
"""
import os
import subprocess
import sys
import tempfile
import threading

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv), capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "src", "longrun", "m.py"), "w") as f:
        f.write("v=1\n")
    with open(os.path.join(repo, "tests", "acceptance", "t.py"), "w") as f:
        f.write("x=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402

    # ── A · the lock is re-entrant within a thread (a verb calling a verb) ───
    nested = {"ok": False}
    with ev.evo_lock():
        with ev.evo_lock():
            nested["ok"] = True
    check("A evo_lock is re-entrant within a thread (no self-deadlock)", nested["ok"])

    # ── B · N concurrent creates, DISTINCT names → all succeed, repo intact ──
    N = 5
    barrier = threading.Barrier(N)
    res = [None] * N

    def _mk(i):
        barrier.wait()                     # start every worker at once
        res[i] = ev.create("par-%d" % i)

    ts = [threading.Thread(target=_mk, args=(i,)) for i in range(N)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    check("B1 all %d concurrent creates succeed" % N,
          all(r and r.get("ok") for r in res),
          [str((r or {}).get("error")) for r in res])
    exps = ev.list_experiments()
    check("B2 every experiment exists as its OWN branch", len(exps) == N, len(exps))
    check("B3 each carries its base tag (a named restore point)",
          all(e.get("base") for e in exps))
    fsck = _git(repo, "fsck", "--no-progress")
    check("B4 the repository is intact after concurrent creates", fsck.returncode == 0,
          (fsck.stderr or fsck.stdout)[:200])

    # ── C · two concurrent creates of the SAME name → exactly ONE wins ────────
    barrier2 = threading.Barrier(2)
    dup = [None, None]

    def _dup(i):
        barrier2.wait()
        dup[i] = ev.create("dup-1203")

    ts2 = [threading.Thread(target=_dup, args=(i,)) for i in range(2)]
    for t in ts2:
        t.start()
    for t in ts2:
        t.join()
    wins = [r for r in dup if r and r.get("ok")]
    reused = [r for r in dup if r and r.get("ok") and r.get("reused")]
    fresh = [r for r in dup if r and r.get("ok") and not r.get("reused")]
    # 2026-12-29: re-create is idempotent reuse, not refusal. Under the lock
    # exactly one caller mints, the other reuses the same branch/worktree.
    check("C two concurrent creates of the SAME name: one mints, one reuses (no collision)",
          len(wins) == 2 and len(fresh) == 1 and len(reused) == 1
          and len({r.get("branch") for r in wins}) == 1 and len({r.get("path") for r in wins}) == 1,
          [str((r or {}).get("error")) for r in dup])

    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
              "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---\nv1510: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
