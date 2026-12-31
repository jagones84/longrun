#!/usr/bin/env python3
"""bff29f9e07a8 — ONE WRITER PER CHECKOUT is ENFORCED on an evolve worktree.

Autodebug 2026-12-31-1235-architect-evolve-commit-index-lock-two-writers: two
sessions committed in the SAME evolve worktree at the same moment and the
second one died with git's raw text —

    fatal: Unable to create '.../worktrees/evo-<n>/index.lock': File exists.
    Another git process seems to be running in this repository

`evo_lock` serialised the REPO-WIDE mutating verbs but never the two writers of
ONE worktree, and `commit` relayed `git commit`'s stderr verbatim. `commit`
(and the other worktree git-writes: abandon/rebase/continue/abort) now take the
worktree's OWN lock (`worktree_write_lock`) and answer a named refusal.

  A  a second writer on the same worktree is REFUSED BY NAME — the error is
     `WORKTREE_WRITER_BUSY`, names the worktree, and is never git's raw
     `index.lock` text; nothing is committed
  B  the happy path is UNCHANGED: one writer commits as before (subject, sha,
     ok=True) and the lock is released afterwards
  C  a STALE `index.lock` (old mtime, no live git process in that tree) is
     cleared and the commit lands — a dead writer never blocks for ever
  D  git's raw `index.lock` text is mapped to the SAME named refusal even when
     the flock is unavailable (the safety net `_explain_index_lock`)

Deterministic: temp fixture repo, no model, no network, no server.
Run: python3 tests/acceptance/bff29f9e07a8_evolve_commit_takes_a_per_worktree_writer_lock_and_refuses_a_second_writer_with_a_named_message_instead_of_the_raw_git_index_lock_error.py
"""
import os
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


ENV_KEYS = ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
            "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED", "LONGRUN_EVO_WT_WAIT")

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
    os.environ["LONGRUN_EVO_WT_WAIT"] = "0.5"   # bounded: the pin never waits 20s

    from longrun.core import evolution as ev  # noqa: E402

    made = ev.create("wt-writer")
    check("0 fixture experiment worktree created", made.get("ok"), made.get("error"))
    wt = made.get("path") or ev._worktree_path("wt-writer")
    gitdir = ev._abs_git_dir(wt)
    index_lock = os.path.join(gitdir, "index.lock")

    def _poke(tag):
        with open(os.path.join(wt, "src", "longrun", "m.py"), "a") as f:
            f.write("# %s\n" % tag)

    # ── A · a second writer on the SAME worktree gets the named refusal ──────
    # The lock is really held by another writer of this worktree — the exact
    # 2026-12-31 collision — and `commit` must refuse, not relay git's text.
    _poke("A")
    held = {}
    ready = threading.Event()
    release = threading.Event()

    def _other_writer():
        with ev.worktree_write_lock(wt):
            held["ok"] = True
            ready.set()
            release.wait(10)

    th = threading.Thread(target=_other_writer)
    th.start()
    ready.wait(10)
    t0 = time.time()
    second = ev.commit("wt-writer", "second writer must be refused",
                       changes=["x"], why="pin")
    waited = time.time() - t0
    release.set()
    th.join(10)

    err = str(second.get("error") or "")
    check("A1 a second writer is refused (ok=False, busy=True)",
          second.get("ok") is False and second.get("busy") is True, second)
    check("A2 the refusal carries the STABLE marker %s" % ev.WORKTREE_WRITER_BUSY,
          ev.WORKTREE_WRITER_BUSY in err, err)
    check("A3 the refusal NAMES the busy worktree", wt in err, err)
    check("A4 it says another writer is active and nothing was written",
          "another writer is active" in err and "nothing was written" in err, err)
    check("A5 it is NEVER git's raw index.lock text",
          "fatal:" not in err
          and "Another git process seems to be running" not in err, err)
    check("A6 the wait was BOUNDED (did not hang)", waited < 8, "%.1fs" % waited)
    head = ev._head_sha(wt)
    log = _git(wt, "log", "-1", "--format=%s").stdout.strip()
    check("A7 nothing was committed by the refused writer",
          "second writer must be refused" not in log, log + " @" + head[:8])

    # ── B · the happy path is UNCHANGED: one writer, one commit, lock free ───
    _poke("B")
    one = ev.commit("wt-writer", "single writer commits as before",
                    changes=["one bullet"], why="happy path pin")
    check("B1 a single writer still commits (ok=True, sha, subject)",
          one.get("ok") is True and bool(one.get("commit"))
          and str(one.get("subject") or "").startswith("evo(wt-writer): "), one)
    check("B2 the commit really landed on the branch",
          _git(wt, "log", "-1", "--format=%s").stdout.strip()
          == "evo(wt-writer): single writer commits as before",
          _git(wt, "log", "-1", "--format=%s").stdout.strip())
    _probe_fh, _probe_got = ev._flock_exclusive(ev._lock_path(wt), 0.2)
    ev._flock_release(_probe_fh, _probe_got)
    check("B3 the worktree lock is RELEASED after the verb", _probe_got is True)
    check("B4 no index.lock is left behind by a clean commit",
          not os.path.exists(index_lock))

    # ── C · a STALE index.lock (dead process) never blocks for ever ──────────
    _poke("C")
    with open(index_lock, "w") as f:
        f.write("")
    old = time.time() - (ev._WT_STALE_SECONDS + 600)
    os.utime(index_lock, (old, old))
    t0 = time.time()
    stale = ev.commit("wt-writer", "stale index lock is cleared",
                      changes=["c"], why="stale lock pin")
    waited = time.time() - t0
    check("C1 an OLD, process-less index.lock is cleared and the commit lands",
          stale.get("ok") is True and bool(stale.get("commit")), stale)
    check("C2 the stale case did not hang (returned at once)",
          waited < 8, "%.1fs" % waited)
    check("C3 the stale lock file is gone",
          not os.path.exists(index_lock))
    with open(index_lock, "w") as f:
        f.write("")
    _fresh = ev._stale_index_lock(wt) == ""
    os.remove(index_lock)
    check("C4 _stale_index_lock REFUSES a FRESH lock (a live writer is not stolen)", _fresh)

    # ── D · git's raw text is mapped to the SAME named refusal (flock-less) ──
    raw = ("fatal: Unable to create '%s': File exists.\nAnother git process "
           "seems to be running in this repository" % index_lock)
    mapped = ev._explain_index_lock(raw, wt)
    check("D1 raw git index.lock text maps to the named refusal",
          ev.WORKTREE_WRITER_BUSY in mapped and wt in mapped, mapped)
    check("D2 an unrelated git error is left alone (no false mapping)",
          ev._explain_index_lock("fatal: not a git repository", wt) == "")
    check("D3 a message that only MENTIONS index.lock is not remapped ",
          ev._explain_index_lock("error: pathspec index.lock did not match", wt) == "")

    # ── E · deletion needs POSITIVE proof of death (no /proc -> never delete) ─
    old = time.time() - (ev._WT_STALE_SECONDS + 600)
    with open(index_lock, "w") as f:
        f.write("")
    os.utime(index_lock, (old, old))
    _real_scan = ev._proc_scan_complete
    real_writers = ev._live_git_writers
    ev._live_git_writers = lambda _p: []          # no live writer visible
    ev._proc_scan_complete = lambda: False        # ...but no PROOF either
    try:
        kept = ev._stale_index_lock(wt) == "" and os.path.exists(index_lock)
    finally:
        ev._proc_scan_complete = _real_scan
        ev._live_git_writers = real_writers
    check("E1 an incomplete /proc scan NEVER deletes an old lock (fail safe)", kept)
    if _real_scan():
        removed = bool(ev._stale_index_lock(wt))
        check("E2 with a COMPLETE /proc scan and no live writer it IS reclaimed",
              removed and not os.path.exists(index_lock))
    else:
        check("E2 skipped: this platform exposes no readable /proc (never reclaims)",
              os.path.exists(index_lock))
        os.path.exists(index_lock) and os.remove(index_lock)

    # ── F · the refusal is CROSS-PROCESS, not just cross-thread ──────────────
    _poke("F")
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time; sys.path.insert(0, %r); "
         "from longrun.core import evolution as ev; "
         "ctx = ev.worktree_write_lock(%r); ctx.__enter__(); "
         "print('HELD', flush=True); time.sleep(15)" % (os.path.join(REPO, "src"), wt)],
        stdout=subprocess.PIPE, text=True)
    try:
        holder.stdout.readline()                  # wait until it really holds it
        other = ev.commit("wt-writer", "cross process second writer",
                          changes=["f"], why="pin")
    finally:
        holder.kill()
        holder.wait(10)
    oerr = str(other.get("error") or "")
    check("F1 a writer in ANOTHER PROCESS is refused by the same named refusal",
          other.get("ok") is False and other.get("busy") is True
          and ev.WORKTREE_WRITER_BUSY in oerr and wt in oerr, other)
    check("F2 ... and never git's raw text",
          "fatal:" not in oerr, oerr)

    # ── G · a SECOND decorated verb refuses the SAME way ─────────────────────
    _poke("G")
    ready2 = threading.Event()
    release2 = threading.Event()

    def _other2():
        with ev.worktree_write_lock(wt):
            ready2.set()
            release2.wait(10)

    th2 = threading.Thread(target=_other2)
    th2.start()
    ready2.wait(10)
    reb = ev.rebase("wt-writer")
    release2.set()
    th2.join(10)
    rerr = str(reb.get("error") or "")
    check("G1 evolve.rebase answers the SAME named refusal",
          reb.get("ok") is False and reb.get("busy") is True
          and ev.WORKTREE_WRITER_BUSY in rerr and wt in rerr, reb)

    # ── H · a shell that merely SITS in the worktree is not a writer ─────────
    # (a non-git process with cwd inside the tree once blocked reclamation for
    # ever; the battery's own runners do exactly that)
    squatter = subprocess.Popen(["bash", "-c", "sleep 20"], cwd=wt)
    try:
        time.sleep(0.3)
        check("H1 a non-git process with cwd in the tree is NOT a live writer",
              squatter.pid not in ev._live_git_writers(wt),
              ev._live_git_writers(wt))
        old = time.time() - (ev._WT_STALE_SECONDS + 600)
        with open(index_lock, "w") as f:
            f.write("")
        os.utime(index_lock, (old, old))
        check("H2 ... so an old index.lock is still reclaimed while it sits there",
              bool(ev._stale_index_lock(wt)) if ev._proc_scan_complete() else True,
              "scan incomplete")
        os.path.exists(index_lock) and os.remove(index_lock)
    finally:
        squatter.kill()
        squatter.wait(10)

    for k in ENV_KEYS:
        os.environ.pop(k, None)

print("\n---\nbff29f9e07a8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
