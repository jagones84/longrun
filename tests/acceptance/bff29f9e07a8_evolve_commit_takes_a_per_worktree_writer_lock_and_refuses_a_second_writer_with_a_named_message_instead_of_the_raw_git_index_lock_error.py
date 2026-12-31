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
  E  deletion needs POSITIVE proof of death: an incomplete /proc scan never deletes
  F  the refusal is CROSS-PROCESS, not just cross-thread
  G  a second decorated verb (rebase) answers the same way
  H  a shell merely SITTING in the worktree is not a writer
  I  an UNRESOLVABLE name FAILS CLOSED, and a keyword-only call still locks
  J  acquire -> release -> acquire takes the real flock again (no phantom owner)
  K  a REAL git writer is detected (incl. --git-dir=<v> / GIT_DIR); a mere
     MENTION is not; a sibling worktree is never cross-matched
  L  abandon / continue_op / abort_op answer the same refusal
  M  the pre-unlink identity is stronger than (inode, mtime)

LINUX-ONLY HELPERS: the /proc-based checks (E/F/H/K) read `/proc/<pid>`; where that
is unavailable or unreadable the pin asserts the documented FAIL-SAFE behaviour
(never reclaim) instead of a vacuous green.

Deterministic: temp fixture repo, no model, no network, no server.
Run: python3 tests/acceptance/bff29f9e07a8_evolve_commit_takes_a_per_worktree_writer_lock_and_refuses_a_second_writer_with_a_named_message_instead_of_the_raw_git_index_lock_error.py
"""
import os
import shutil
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

    # The env this pin mutates is restored in a finally: a mid-test failure must
    # never leak LONGRUN_EVO_* into a later test of the same process.
    _prev_env = {k: os.environ.get(k) for k in ENV_KEYS}
    try:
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

        def _hold_and_call(fn):
            """Call `fn` while ANOTHER thread really holds the worktree lock."""
            ready, release = threading.Event(), threading.Event()

            def _holder():
                with ev.worktree_write_lock(wt):
                    ready.set()
                    release.wait(10)

            th = threading.Thread(target=_holder)
            th.start()
            ready.wait(10)
            try:
                return fn()
            finally:
                release.set()
                th.join(10)

        # ── A · a second writer on the SAME worktree gets the named refusal ──
        _poke("A")
        t0 = time.time()
        second = _hold_and_call(lambda: ev.commit(
            "wt-writer", "second writer must be refused", changes=["x"], why="pin"))
        waited = time.time() - t0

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

        # ── B · the happy path is UNCHANGED: one writer, one commit, lock free ─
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

        # ── C · a STALE index.lock (dead process) never blocks for ever ──────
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
        check("C3 the stale lock file is gone", not os.path.exists(index_lock))
        with open(index_lock, "w") as f:
            f.write("")
        _fresh = ev._stale_index_lock(wt) == ""
        os.remove(index_lock)
        check("C4 _stale_index_lock REFUSES a FRESH lock (a live writer is not stolen)",
              _fresh)

        # ── D · git's raw text is mapped to the SAME named refusal ───────────
        raw = ("fatal: Unable to create '%s': File exists.\nAnother git process "
               "seems to be running in this repository" % index_lock)
        mapped = ev._explain_index_lock(raw, wt)
        check("D1 raw git index.lock text maps to the named refusal",
              ev.WORKTREE_WRITER_BUSY in mapped and wt in mapped, mapped)
        check("D2 an unrelated git error is left alone (no false mapping)",
              ev._explain_index_lock("fatal: not a git repository", wt) == "")
        check("D3 a message that only MENTIONS index.lock is not remapped ",
              ev._explain_index_lock("error: pathspec index.lock did not match", wt) == "")

        # ── E · deletion needs POSITIVE proof of death ───────────────────────
        old = time.time() - (ev._WT_STALE_SECONDS + 600)
        with open(index_lock, "w") as f:
            f.write("")
        os.utime(index_lock, (old, old))
        _real_scan_fn = ev._proc_writer_scan          # the ONE scanner the code calls
        ev._proc_writer_scan = lambda *a, **k: ([], False)   # no writer, NO proof
        try:
            kept = ev._stale_index_lock(wt) == "" and os.path.exists(index_lock)
        finally:
            ev._proc_writer_scan = _real_scan_fn
        check("E1 an incomplete /proc scan NEVER deletes an old lock (fail safe)", kept)
        if ev._proc_scan_complete():
            removed = bool(ev._stale_index_lock(wt))
            check("E2 with a COMPLETE /proc scan and no live writer it IS reclaimed",
                  removed and not os.path.exists(index_lock))
        else:
            check("E2 skipped: no readable /proc — the lock is KEPT by design",
                  os.path.exists(index_lock) and ev._stale_index_lock(wt) == "")
            os.path.exists(index_lock) and os.remove(index_lock)

        # ── F · the refusal is CROSS-PROCESS, not just cross-thread ──────────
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
        check("F2 ... and never git's raw text", "fatal:" not in oerr, oerr)

        # ── G · a SECOND decorated verb refuses the SAME way ─────────────────
        _poke("G")
        reb = _hold_and_call(lambda: ev.rebase("wt-writer"))
        rerr = str(reb.get("error") or "")
        check("G1 evolve.rebase answers the SAME named refusal",
              reb.get("ok") is False and reb.get("busy") is True
              and ev.WORKTREE_WRITER_BUSY in rerr and wt in rerr, reb)

        # ── H · a shell that merely SITS in the worktree is not a writer ─────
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
            if ev._proc_scan_complete():
                check("H2 ... so an old index.lock IS reclaimed while it sits there",
                      bool(ev._stale_index_lock(wt)))
            else:
                # never a vacuous green: with no readable /proc the documented
                # behaviour is to KEEP the lock, which is what is asserted here
                check("H2 skipped: no readable /proc — the lock is KEPT by design",
                      os.path.exists(index_lock) and ev._stale_index_lock(wt) == "")
            os.path.exists(index_lock) and os.remove(index_lock)
        finally:
            squatter.kill()
            squatter.wait(10)

        # ── I · lock name resolution follows the VERB's own resolver ─────────
        # Round 3: an unresolvable name must NOT mask the verb's own legitimate
        # error; the named refusal is for the ONE case where the name resolved
        # but no lock path could be derived (the write would go unprotected).
        ran = {"n": 0}
        LOCK_OK = {"lock": False}

        @ev._wt_serialised
        def _probe(experiment=None, name=None):
            ran["n"] += 1
            if not _valid_or_missing(name):
                return {"ok": False, "error": "unknown experiment %r (no worktree)" % name}
            return {"ok": True}

        def _valid_or_missing(nm):
            return bool(ev._valid_name(nm)) and os.path.isdir(ev._worktree_path(ev._valid_name(nm)))

        # (a) the verb's OWN error answers, unchanged — not masked by the lock
        unknown = ev.commit("no-such-experiment-xyz", "must not mask the verb error")
        xerr = str(unknown.get("error") or "")
        check("I1 an UNKNOWN experiment answers the verb's OWN error, not the lock refusal",
              unknown.get("ok") is False and ev.WORKTREE_LOCK_UNRESOLVED not in xerr
              and ("unknown experiment" in xerr or "invalid experiment name" in xerr),
              unknown)
        invalid = ev.commit("bad name/..", "must not mask the verb error")
        ierr = str(invalid.get("error") or "")
        check("I2 an INVALID name answers the verb's OWN error too",
              invalid.get("ok") is False and ev.WORKTREE_LOCK_UNRESOLVED not in ierr
              and "invalid experiment name" in ierr, invalid)
        # (b) name + tree RESOLVED but no lock path derivable -> FAIL CLOSED
        _real_lp = ev._lock_path
        ev._lock_path = lambda *a, **k: None
        try:
            lost = _probe(experiment="wt-writer")
        finally:
            ev._lock_path = _real_lp
        lerr = str(lost.get("error") or "")
        check("I3 a RESOLVED tree with no derivable lock path FAILS CLOSED",
              lost.get("ok") is False and ev.WORKTREE_LOCK_UNRESOLVED in lerr
              and "evolve._probe" in lerr and "wt-writer" in lerr, lost)
        # a NON-STANDARD calling convention still resolves the worktree
        by_kw = _hold_and_call(lambda: _probe(experiment="wt-writer"))
        check("I4 a KEYWORD-only call convention still takes the worktree lock",
              by_kw.get("ok") is False and by_kw.get("busy") is True
              and ev.WORKTREE_WRITER_BUSY in str(by_kw.get("error") or ""), by_kw)

        # ── I-bis · ONE deadline for the whole call, real elapsed in the message
        _t0 = time.time()
        _slow = _hold_and_call(lambda: ev.commit(
            "wt-writer", "deadline probe", changes=["d"], why="pin"))
        _elapsed = time.time() - _t0
        _serr = str(_slow.get("error") or "")
        check("I5 the whole call stays inside ONE timeout budget (< 1.6x)",
              _elapsed < 1.6 * 0.5 + 1.0, "%.2fs for a 0.5s budget" % _elapsed)
        _reported = [int(x) for x in __import__("re").findall(r"waited (\d+)s", _serr)]
        check("I6 the message reports the REAL elapsed wait, not the raw timeout",
              bool(_reported) and _reported[0] <= 1,
              _serr or "no waited field")

        # ── J · acquire -> release -> acquire (no stale 0-count ownership) ───
        with ev.worktree_write_lock(wt):
            _inside = ev._lock_path(wt) in ev._held_locks()
        _after = ev._lock_path(wt) not in ev._held_locks()
        served = {}

        def _real_probe():
            fh, got = ev._flock_exclusive(ev._lock_path(wt), 0.2)
            served["got"] = got
            ev._flock_release(fh, got)

        with ev.worktree_write_lock(wt):
            _again = ev._lock_path(wt) in ev._held_locks()
            tp = threading.Thread(target=_real_probe)
            tp.start()
            tp.join(5)
        check("J1 the held entry is dropped at count 0 (no phantom ownership)",
              _inside and _after, "inside=%s after=%s" % (_inside, _after))
        check("J2 the NEXT acquire takes the REAL flock again (a 2nd writer is blocked)",
              _again and served.get("got") is False,
              "again=%s other_got=%s" % (_again, served.get("got")))

        # ── K · a REAL git writer is detected, a mere MENTION is not ─────────
        # A writer is identified by its COMM, so the stand-in sets a git* name
        # with PR_SET_NAME and then sleeps: a copy of /bin/sleep DIED on `-C`,
        # so there was no process left to find.
        FAKE_GIT = ("import ctypes, time; "
                    "ctypes.CDLL(None).prctl(15, b'git-writer', 0, 0, 0); "
                    "time.sleep(30)")

        def _fake_git(*argv, **kw):
            env = kw.pop("env", None)
            return subprocess.Popen([sys.executable, "-c", FAKE_GIT] + list(argv),
                                    stdout=subprocess.DEVNULL, env=env,
                                    start_new_session=True)
        sib = ev.create("sib-10")
        sib_wt = sib.get("path") or ev._worktree_path("sib-10")
        _hold = _fake_git("-C", wt)
        try:
            time.sleep(0.6)
            check("K1 our OWN process is never counted as a competing writer",
                  os.getpid() not in ev._live_git_writers(wt))
            check("K2 a real git process on this worktree IS a live writer",
                  _hold.pid in ev._live_git_writers(wt), ev._live_git_writers(wt))
            check("K3 a SIBLING worktree (evo-sib-10) is not cross-matched",
                  _hold.pid not in ev._live_git_writers(sib_wt))
        finally:
            _hold.kill()
            _hold.wait(10)
        gd = _fake_git("--git-dir=%s" % gitdir)
        try:
            time.sleep(0.6)
            check("K4 --git-dir=<value> names the worktree's git dir: a live writer",
                  gd.pid in ev._live_git_writers(wt), ev._live_git_writers(wt))
        finally:
            gd.kill()
            gd.wait(10)
        ev_hold = _fake_git(env=dict(os.environ, GIT_DIR=gitdir))
        try:
            time.sleep(0.6)
            check("K5 GIT_DIR in the environment: also a live writer",
                  ev_hold.pid in ev._live_git_writers(wt), ev._live_git_writers(wt))
        finally:
            ev_hold.kill()
            ev_hold.wait(10)
        mention = subprocess.Popen(["bash", "-c", "sleep 20", "editor", wt])
        try:
            time.sleep(0.3)
            check("K6 a NON-git program merely MENTIONING the path is not a writer",
                  mention.pid not in ev._live_git_writers(wt), ev._live_git_writers(wt))
        finally:
            mention.kill()
            mention.wait(10)
        # a NON-git program (wrapper / libgit2 host / IDE) that names the tree
        # through an EXPLICIT git path option IS a writer (evolve.review r2)
        non_git_writer = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)",
             "--git-dir=%s" % gitdir], start_new_session=True)
        try:
            time.sleep(0.4)
            check("K7 a NON-git program naming --git-dir=<tree> IS a live writer",
                  non_git_writer.pid in ev._live_git_writers(wt),
                  ev._live_git_writers(wt))
        finally:
            non_git_writer.kill()
            non_git_writer.wait(10)

        # ── L · the OTHER decorated verbs refuse the same way ────────────────
        outs = _hold_and_call(lambda: {
            "abandon": ev.abandon("wt-writer"),
            "continue_op": ev.continue_op("wt-writer"),
            "abort_op": ev.abort_op("wt-writer"),
        })
        for verb, res in outs.items():
            verr = str(res.get("error") or "")
            check("L %s answers the SAME named refusal" % verb,
                  res.get("ok") is False and res.get("busy") is True
                  and ev.WORKTREE_WRITER_BUSY in verr and wt in verr, res)

        # ── M · the pre-unlink identity is stronger than (inode, mtime) ──────
        with open(index_lock, "w") as f:
            f.write("")
        _a = ev._lock_identity(os.stat(index_lock))
        os.remove(index_lock)
        with open(index_lock, "w") as f:
            f.write("x")                       # a RECREATED lock
        _b = ev._lock_identity(os.stat(index_lock))
        os.remove(index_lock)
        check("M1 a recreated index.lock has a DIFFERENT identity than the old one",
              _a != _b and len(_a) == 4, "%s vs %s" % (_a, _b))
        check("M2 the identity carries inode, size, mtime_ns AND ctime_ns",
              len(_a) == 4 and _a[1] == 0 and _b[1] == 1,
              "%s vs %s" % (_a, _b))
    finally:
        for k, _v in _prev_env.items():
            if _v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = _v

print("\n---\nbff29f9e07a8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
