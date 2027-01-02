#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (orchestration parity: dependency-driven worker scheduling (Paperclip-style).) — pins wording/structure/call-shape in orchestrate, src/longrun/orchestrate; drift reddens it with the behaviour intact
"""9b9cedce56e5 — orchestration parity: dependency-driven worker scheduling (Paperclip-style).

The team-job runner used a per-wave BARRIER (`waves()` + `t.join()`), so a worker
whose only dependency finished in an earlier wave still waited for EVERY unrelated
sibling in its group. `JobRegistry._schedule` starts each worker the instant ITS OWN
deps are done, up to `jobs.max_parallel_subjobs` (0 = unlimited), and fails a worker
whose dependency failed. This pins:

* B1 a declared chain (A8 -> A9 -> A11) is still enforced STRICTLY in order;
* B2 the barrier is gone: an independent worker starts BEFORE the dependent chain
  finishes (no wait for unrelated siblings);
* B3 a FAILED dependency fails the dependent ("dependency failed: …");
* B4 a dep id OUTSIDE the team never blocks (treated satisfied, like the wave model);
* B5 the skipped coordinator (and a missing session) never blocks a dependent;
* B6 a single-agent run job still runs exactly once;
* B7 the concurrency cap bounds how many workers run at once;
* B8 a dep cycle breaks loudly (no hang);
* B11 the worker brief carries the reporting line; absent when no chain;
* plus source locks (the barrier is gone, `_schedule`/`_ancestry` exist).

Deterministic: the worker runner (`_one`) is replaced by a recorder, no model, no
network, no server. Mirrors the injectable design of `session_jobs.run`.
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1451-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.orchestrate import jobs as J                       # noqa: E402
from longrun.agent import agents as A                           # noqa: E402

JOBS = J.JOBS
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- recorder replacing the real worker turn --------------------------------
REC, FAIL_AGENTS, _RLOCK = [], set(), threading.Lock()


def _rec_one(self, jid, aid, sid, msg, model=None, sub_id=None, sender=None):
    with _RLOCK:
        REC.append({"aid": aid, "ev": "start", "t": time.time(), "msg": msg})
    time.sleep(0.05)
    status = "failed" if aid in FAIL_AGENTS else "done"
    JOBS._sub_update(jid, sub_id, {"status": status, "result": "ok",
                                   "error": None if status == "done" else "boom",
                                   "ended": time.time()})
    with _RLOCK:
        REC.append({"aid": aid, "ev": "end", "t": time.time()})


J.JobRegistry._one = _rec_one


def _mkjob(agents, subs, mode="run"):
    res = JOBS.create(aim="probe aim", agents=list(agents), mode=mode)
    job_view = res.get("job") or {}
    jid = job_view.get("id") if isinstance(job_view, dict) else job_view
    assert res.get("ok") and jid, res

    def _seed(j):
        j["agents"] = list(agents)
        j["subjobs"] = {k: dict(v) for k, v in subs.items()}
        j["status"] = "running"
    JOBS._update(jid, _seed)
    return jid, JOBS.get(jid)


def _subs_for(agents, deps):
    out = {}
    for i, a in enumerate(agents, start=1):
        sid = "%s.%d" % ("SUB", i)
        out[sid] = {"id": sid, "agent": a, "status": "pending", "result": "",
                    "error": "", "assignment": "", "deps": list(deps.get(a) or [])}
    return out


def _sessions(agents, skip=()):
    return {a: "sess-" + a for a in agents if a not in skip}


def _times(aid):
    st = [r["t"] for r in REC if r["aid"] == aid and r["ev"] == "start"]
    en = [r["t"] for r in REC if r["aid"] == aid and r["ev"] == "end"]
    return (st[0] if st else None, en[0] if en else None)


def _clear():
    del REC[:]
    FAIL_AGENTS.clear()


# ---- B1 + B2: chain enforced AND no barrier --------------------------------
_clear()
AG = ["A8", "A9", "A10", "A11"]
DEPS = {"A9": ["A8"], "A11": ["A9"]}          # A8 -> A9 -> A11 ; A10 independent
subs = _subs_for(AG, DEPS)
jid, job = _mkjob(AG, subs)
JOBS._schedule(jid, job, DEPS, _sessions(AG), subs, "", None, False, None, {})
s8, e8 = _times("A8"); s9, e9 = _times("A9"); s10, e10 = _times("A10"); s11, e11 = _times("A11")
check("B1 the chain A8 -> A9 -> A11 is strictly ordered",
      e8 <= s9 and e9 <= s11, (e8, s9, e9, s11))
check("B2 the barrier is gone: the independent A10 starts before A9 ends",
      s10 is not None and s9 is not None and s10 < e9, (s10, e9))
rows = {s["agent"]: s["status"] for s in (JOBS.get(jid) or {}).get("subjobs", {}).values()}
check("B1b all four workers ended done", set(rows.values()) == {"done"}, rows)

# ---- B3: a FAILED dependency fails the dependent ---------------------------
_clear()
FAIL_AGENTS.add("A8")
subs = _subs_for(AG, DEPS)
jid, job = _mkjob(AG, subs)
JOBS._schedule(jid, job, DEPS, _sessions(AG), subs, "", None, False, None, {})
rows = {s["agent"]: s for s in (JOBS.get(jid) or {}).get("subjobs", {}).values()}
check("B3 a failed dep fails the dependent (not run)",
      rows["A9"]["status"] == "failed" and "dependency failed" in (rows["A9"]["error"] or ""),
      rows["A9"])
check("B3b the dependent's dependent also fails (no cascade run)",
      rows["A11"]["status"] == "failed", rows["A11"])
check("B3c the independent A10 still ran", rows["A10"]["status"] == "done", rows["A10"])

# ---- B4: a dep OUTSIDE the team never blocks -------------------------------
_clear()
AG2 = ["A20", "A21"]
DEPS2 = {"A21": ["A_NOPE"]}
subs = _subs_for(AG2, DEPS2)
jid, job = _mkjob(AG2, subs)
JOBS._schedule(jid, job, DEPS2, _sessions(AG2), subs, "", None, False, None, {})
rows = {s["agent"]: s["status"] for s in (JOBS.get(jid) or {}).get("subjobs", {}).values()}
check("B4 a dep not in the team is satisfied (both run)",
      rows == {"A20": "done", "A21": "done"}, rows)

# ---- B5: skipped coordinator + missing session never block -----------------
_clear()
AG3 = ["LEAD", "A30", "A31"]
DEPS3 = {"A30": ["LEAD"]}                      # A30 depends on the (skipped) coordinator
subs = _subs_for(AG3, DEPS3)
jid, job = _mkjob(AG3, subs, mode="coordinator")
JOBS._schedule(jid, job, DEPS3, _sessions(AG3), subs, "", "LEAD", True, None, {})
ran = {r["aid"] for r in REC if r["ev"] == "start"}
rows = {s["agent"]: s["status"] for s in (JOBS.get(jid) or {}).get("subjobs", {}).values()}
check("B5 the skipped coordinator runs NO worker turn", "LEAD" not in ran, ran)
check("B5b a dep on the skipped coordinator is satisfied",
      rows.get("A30") == "done" and rows.get("A31") == "done", rows)

# ---- B6: a single-agent run job still runs once ----------------------------
_clear()
AG6 = ["ONLY"]
subs = _subs_for(AG6, {})
jid, job = _mkjob(AG6, subs)
JOBS._schedule(jid, job, {}, _sessions(AG6), subs, "", None, False, None, {})
starts = [r for r in REC if r["ev"] == "start"]
check("B6 a single-agent job runs exactly once",
      len(starts) == 1 and starts[0]["aid"] == "ONLY", starts)

# ---- B7: the concurrency cap bounds workers in flight ----------------------
_clear()
AG7 = ["C1", "C2", "C3", "C4"]                 # all independent -> all ready at once
subs = _subs_for(AG7, {})
jid, job = _mkjob(AG7, subs)
_jcfg = J.config
J.config = lambda: {"subjob_depth": 3, "max_subjobs": 64, "max_parallel_subjobs": 1}
try:
    JOBS._schedule(jid, job, {}, _sessions(AG7), subs, "", None, False, None, {})
finally:
    J.config = _jcfg
events = sorted(REC, key=lambda r: r["t"])
overlap, live = False, 0
for ev in events:
    live += 1 if ev["ev"] == "start" else -1
    if live > 1:
        overlap = True
check("B7 max_parallel_subjobs=1 keeps one worker at a time",
      not overlap and len([r for r in REC if r["ev"] == "start"]) == 4, events)

# ---- B8: a dep cycle breaks loudly, no hang --------------------------------
_clear()
AG8 = ["X1", "X2"]
DEPS8 = {"X1": ["X2"], "X2": ["X1"]}           # a cycle
subs = _subs_for(AG8, DEPS8)
jid, job = _mkjob(AG8, subs)
JOBS._schedule(jid, job, DEPS8, _sessions(AG8), subs, "", None, False, None, {})
rows = {s["agent"]: s["status"] for s in (JOBS.get(jid) or {}).get("subjobs", {}).values()}
check("B8 a dep cycle terminates (workers failed, not hung)",
      set(rows.values()) == {"failed"}, rows)

# ---- B11: the worker brief carries the reporting line ----------------------
A.REGISTRY.designate("sess-lead", name="Lead", role="lead")
_lead = A.REGISTRY.resolve("Lead") or {}
A.REGISTRY.designate("sess-work", name="Worker", role="worker",
                     reports_to=(_lead.get("id") if _lead else None))
_chain = JOBS._ancestry("sess-work")
check("B11a _ancestry returns the reporting line when one exists",
      "→" in _chain, _chain)
_brief = J.JobRegistry._delegation_msg("J1", None,
                                       {"id": "J1.1", "deps": []}, "aim", "do X", _chain)
check("B11b the brief carries the reporting line when the chain exists",
      "Reporting line:" in _brief, _brief[:200])
_brief_noname = J.JobRegistry._delegation_msg("J1", None, {"id": "J1.1"}, "aim", "do X", "")
check("B11c no chain -> no reporting line, no crash",
      "Reporting line:" not in _brief_noname, _brief_noname[:120])

# ---- source locks ----------------------------------------------------------
def _read(*p):
    try:
        with open(os.path.join(REPO, *p), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


_SRC = _read("src", "longrun", "orchestrate", "jobs.py")
check("S1 the wave-barrier loop is gone from _run", "for wave in waves(list(sessions" not in _SRC)
check("S2 _schedule / _parallel_cap / _ancestry exist",
      "def _schedule(" in _SRC and "def _parallel_cap(" in _SRC and "def _ancestry(" in _SRC)
check("S3 the brief takes an ancestry argument",
      "def _delegation_msg(jid, by_label, sub, aim, mine, ancestry" in _SRC)
check("S4 the config key is declared", "max_parallel_subjobs" in _read("config", "jobs.yaml"))

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
