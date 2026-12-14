#!/usr/bin/env python3
"""eb46bf19847d — parked checkpoint-only turns resume at boot and rollback names the broken worktree

WHY: session 642391 (2026-12-14): a clean drain parks the turn (`turnstate.park`)
then `turn_end` drops its volatile `inflight_turns.json` cursor, so boot
`recover()` saw an empty snapshot and the parked turn NEVER resumed — session
stopped, "all INTERRUPTED", and nobody got the rollback error message. And
`failed.json` named no worktree, so the repair could not land in THAT worktree.

Run: python3 tests/acceptance/eb46bf19847d_parked_checkpoint_only_turns_resume_at_boot_and_rollback_names_the_broken_worktree.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A. a checkpoint-only parked turn resumes at boot ------------------------
tmp = tempfile.mkdtemp(prefix="eb46-")
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import inflight as IF  # noqa: E402
from longrun.core import turnstate as TS  # noqa: E402

TS._DIR = os.path.join(tmp, "turnstate")
_old_inflight, _old_resumed, _old_stop = IF.INFLIGHT, IF.RESUMED, IF.STOP_MARK
IF.INFLIGHT = os.path.join(tmp, "inflight_turns.json")
IF.RESUMED = os.path.join(tmp, "inflight_resumed.json")
IF.STOP_MARK = os.path.join(tmp, "last_stop.json")

sid = "sessresume1"
TS.begin(sid, iters=3, work_steps=2, total_work_steps=5, nudges=0)
TS.park(sid)  # a clean drain leaves exactly this, no inflight cursor
check("A1 inflight snapshot is empty (drained)", IF.snapshot() == {})

seen = []
_orig_continue = IF._continue_turnstate
IF._continue_turnstate = lambda s, st: seen.append((s, dict(st)))  # noqa: E731
try:
    out = IF.recover(load=lambda s: {"id": s, "messages": []},
                     active=lambda s: False,
                     deliver=lambda s, t: seen.append((s, t)))
    for _ in range(50):
        if seen:
            break
        time.sleep(0.1)
    check("A2 checkpoint-only parked turn is resumed", sid in out["resumed"],
          str(out))
    check("A3 continuation was spawned with its counters",
          seen and seen[0][0] == sid and seen[0][1].get("state") == "parked"
          and seen[0][1].get("iters") == 3, str(seen))
    # idempotence: the same interruption is delivered at most once
    seen.clear()
    out2 = IF.recover(load=lambda s: {"id": s, "messages": []},
                      active=lambda s: False,
                      deliver=lambda s, t: seen.append((s, t)))
    time.sleep(0.3)
    check("A4 same interruption is not resumed twice",
          sid not in out2["resumed"] and seen == [], str(out2))

    # A5 — a rollback restart older than the window is NOT a deliberate stop
    # (drill2 measured live: `service.resume stopped: true`, checkpoint dropped).
    # An OLD stop marker + a FRESH failure record at/after it = a restart.
    import time as _time
    sid2 = "sessresume2"
    TS.begin(sid2, iters=1)
    TS.park(sid2)
    with open(IF.STOP_MARK, "w") as fh:
        json.dump({"ts": _time.time() - 1000, "reason": "signal:15"}, fh)
    _st_dir = os.path.join(tmp, "evo")
    os.makedirs(_st_dir, exist_ok=True)
    with open(os.path.join(_st_dir, "failed.json"), "w") as fh:
        json.dump({"tag": "evo/watchdog-failed-x",
                   "ts": _time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                        _time.localtime())}, fh)
    os.environ["LONGRUN_WD_STATE"] = _st_dir
    seen.clear()
    out3 = IF.recover(window_secs=60,
                      load=lambda s: {"id": s, "messages": []},
                      active=lambda s: False,
                      deliver=lambda s, t: seen.append((s, t)))
    for _ in range(50):
        if seen:
            break
        time.sleep(0.1)
    check("A5 rollback after the stop marker resumes (not stopped)",
          sid2 in out3["resumed"] and not out3["stopped"], str(out3))
    # A6 — same old stop without a rollback record: still a deliberate stop.
    os.remove(os.path.join(_st_dir, "failed.json"))
    TS.begin(sid2, iters=1)
    TS.park(sid2)
    IF.RESUMED and os.path.exists(IF.RESUMED) and os.remove(IF.RESUMED)
    with open(IF.STOP_MARK, "w") as fh:
        json.dump({"ts": _time.time() - 1000, "reason": "signal:15"}, fh)
    seen.clear()
    out4 = IF.recover(window_secs=60,
                      load=lambda s: {"id": s, "messages": []},
                      active=lambda s: False,
                      deliver=lambda s, t: seen.append((s, t)))
    check("A6 old stop + no rollback record still stops",
          sid2 not in out4["resumed"] and out4["stopped"] is True, str(out4))
finally:
    IF._continue_turnstate = _orig_continue
    IF.INFLIGHT, IF.RESUMED, IF.STOP_MARK = _old_inflight, _old_resumed, _old_stop

# --- B. the watchdog names the broken worktree in failed.json ----------------
SCRIPT = os.path.join(REPO, "src", "longrun", "watchdog.py")


def _git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    state = os.path.join(d, "state")
    os.makedirs(repo)
    os.makedirs(state)
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f"), "w") as fh:
        fh.write("a\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    good = _git(repo, "rev-parse", "HEAD").stdout.strip()
    wt = os.path.join(d, "wt")
    _git(repo, "worktree", "add", "-q", "-b", "evo(x)", wt)
    with open(os.path.join(wt, "g"), "w") as fh:
        fh.write("x\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "evo(x): broken")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge evo(x)", "evo(x)")
    with open(os.path.join(state, "last_good"), "w") as fh:
        fh.write(good + "\n")

    def run_wd(extra):
        e = dict(os.environ)
        e.update({"LONGRUN_WD_REPO": repo, "LONGRUN_WD_STATE": state,
                  "LONGRUN_WD_GRACE": "0", "LONGRUN_WD_NO_RESTART": "1"})
        e.update(extra)
        return subprocess.run([sys.executable, SCRIPT], env=e,
                              capture_output=True, text=True)

    run_wd({"LONGRUN_WD_HEALTH_CMD": "false", "LONGRUN_WD_STARTED_AT": "0"})
    rec = json.load(open(os.path.join(state, "failed.json")))
    check("B1 failed.json names the broken worktree path", rec.get("worktree") == wt,
          str(rec))
    check("B2 failed.json names the evolution branch", rec.get("branch") == "evo(x)",
          str(rec.get("branch")))

    # --- C. the agent block renders it (and stays clean without it) --------
    os.environ["LONGRUN_WD_STATE"] = state
    from longrun.core import evolution as EV  # noqa: E402

    blk = EV.boot_failure_block()
    check("C1 block names the worktree", ("The broken worktree is `%s`" % wt) in blk,
          blk[:200])
    with open(os.path.join(state, "failed.json")) as fh:
        rec2 = json.load(fh)
    rec2.pop("worktree")
    rec2.pop("branch")
    with open(os.path.join(state, "failed.json"), "w") as fh:
        json.dump(rec2, fh)
    blk2 = EV.boot_failure_block()
    check("C2 no worktree: no worktree line, still renders",
          "The broken worktree is" not in blk2 and "fix it" in blk2, blk2[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
