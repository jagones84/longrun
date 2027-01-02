#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (job.create: refusals never instruct a reworded retry,) — pins wording/structure/call-shape in agent, orchestrate, plan; drift reddens it with the behaviour intact
"""4043e4a3b13c — job.create: refusals never instruct a reworded retry,
normalized-aim dedup reuses the existing job as an idempotent success, and a
per-session creation budget bounds a create loop.

WHY (measured 2026-12-26, session `architect`, from its own record): a cleaning
turn DECLARED "deleting the dummy jobs in batches" yet emitted `job.create` with
placeholder aims ("x", then "dummy-placeholder-do-not-create"). Every create
SUCCEEDED, so a cleaning turn minted a job instead of removing one. When a create
was blocked as a duplicate ("duplicate of job J13"), the harness failure note
instructed "fix the arguments and call the tool again", so the model MUTATED the
aim (…-23, …-24, …-25) — defeating an exact-argument duplicate guard. The fact-free
`no_progress` guard cannot see this class: every create is a NEW fact.

Contract:
  A  `jobs._normalize_aim` strips a trailing serial/counter (`…-23`, `dummy8`)
     but keeps a prose ordinal (`phase 1`), case/space-folded
  B  `JobRegistry.create` dedups on the NORMALISED aim and answers a duplicate
     as an IDEMPOTENT SUCCESS naming the existing job (`already_exists`,
     `existing`), never an error that instructs a retry
  C  `architect._consume_session_create_budget` reuses `registry.rate_consume`
     under a per-session key (`job.create@<caller>`), bounded by
     `job_create_session_cap` / `job_create_session_window_secs`
  D  a refusal carries `code:"refused"` + `retryable:False` and its text forbids
     "re-issue the create"
  E  `agent._is_nonretryable_result` recognises the refusal/duplicate shapes;
     `_refused_note` and the refused closure prompt NEVER say "fix the
     arguments and call the tool again"; the generic failure note still does

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/4043e4a3b13c_*.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

_TMP = tempfile.mkdtemp(prefix="lr-4043-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(_TMP, "jobs.json")
os.environ["LONGRUN_DATA_DIR"] = _TMP

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.agent import agent as AG       # noqa: E402
from longrun.agent import architect as AR   # noqa: E402
from longrun.orchestrate import jobs as JM  # noqa: E402
from longrun.plan import keepgoing as KG    # noqa: E402
from longrun.tools import registry as REG   # noqa: E402

TOOLS = _read("config", "tools.yaml")
JOBS_SRC = _read("src", "longrun", "orchestrate", "jobs.py")
ARCH_SRC = _read("src", "longrun", "agent", "architect.py")
AGENT_SRC = _read("src", "longrun", "agent", "agent.py")

# ---- A) normalized aim -------------------------------------------------------
_N = getattr(JM, "_normalize_aim", None)
check("A1 _normalize_aim exists", callable(_N))
check("A2 a trailing hyphen serial is stripped",
      _N is not None and _N("dummy-placeholder-do-not-create-23")
      == "dummy-placeholder-do-not-create", _N and _N("dummy-placeholder-do-not-create-23"))
check("A3 a glued serial is stripped (dummy8 -> dummy)",
      _N is not None and _N("dummy8") == "dummy", _N and _N("dummy8"))
check("A4 a prose ordinal is KEPT (phase 1 != phase 2)",
      _N is not None and _N("phase 1") == "phase 1" and _N("phase 2") == "phase 2")
check("A5 case/space folded",
      _N is not None and _N("  Fix   The  Bug-9 ") == "fix the bug")

# ---- B) create dedups on the normalized aim, idempotent success --------------
_BASE = "clean up the stale dummy jobs"
_r1 = JM.JOBS.create(_BASE + "-23", coordinator="A12", agents=["A12"])
check("B1 the first create succeeds", _r1.get("ok") is True, _r1.get("error", _r1))
_j1 = (_r1.get("job") or {}).get("id")
_r2 = JM.JOBS.create(_BASE + "-24", coordinator="A12", agents=["A12"])
check("B2 a mutated serial is REUSED, not minted anew",
      _r2.get("ok") is True and _r2.get("already_exists") is True
      and _r2.get("existing") == _j1 and (_r2.get("job") or {}).get("id") == _j1,
      _r2.get("error", _r2))
check("B3 the duplicate answer is NOT an error (no retry instruction)",
      not _r2.get("error") and "duplicate of job" not in str(_r2))
check("B4 the store still holds exactly one such job",
      len([j for j in JM.JOBS.list()["jobs"]
           if JM._normalize_aim(j.get("aim")) == JM._normalize_aim(_BASE)]) == 1)
_gl = JM.JOBS.create("dummy8", coordinator="A12", agents=["A12"])
_g2 = JM.JOBS.create("dummy9", coordinator="A12", agents=["A12"])
check("B5 the glued serial form is reused too",
      _gl.get("ok") is True and _g2.get("already_exists") is True,
      _g2.get("error", _g2))
_p1 = JM.JOBS.create("phase 1 of the rollout", coordinator="A12", agents=["A12"])
_p2 = JM.JOBS.create("phase 2 of the rollout", coordinator="A12", agents=["A12"])
check("B6 a prose ordinal pair stays DISTINCT (two jobs)",
      _p1.get("ok") is True and _p2.get("ok") is True
      and not _p2.get("already_exists"), _p2)
_d = JM._load()
_d["jobs"][_j1]["runs"] = {"A12": {"status": "done"}}
JM._save(_d)
_r7 = JM.JOBS.create(_BASE + "-25", coordinator="A12", agents=["A12"])
check("B7 a job with runs never blocks a fresh identical create",
      _r7.get("ok") is True and _r7.get("already_exists") is not True, _r7)
check("B8 the source pins the idempotent-success shape",
      '"already_exists": True' in JOBS_SRC and "_normalize_aim(aim_of(_ex))" in JOBS_SRC)

# ---- C) per-session creation budget -----------------------------------------
_CB = getattr(AR, "_consume_session_create_budget", None)
check("C1 the budget consumer exists", callable(_CB))
check("C2 config carries both knobs (tools.yaml)",
      "job_create_session_cap:" in TOOLS
      and "job_create_session_window_secs:" in TOOLS)
check("C3 keepgoing DEFAULTS mirrors the knobs",
      '"job_create_session_cap"' in _read("src", "longrun", "plan", "keepgoing.py")
      and '"job_create_session_window_secs"' in _read("src", "longrun", "plan",
                                                      "keepgoing.py"))
_KEY = "job.create@TsessB"
REG.rate_reset(_KEY)
_orig_cfg = KG.cfg
try:
    KG.cfg = lambda override=None: {"job_create_session_cap": 2,
                                    "job_create_session_window_secs": 86400}
    _a = _CB("TsessB")
    _b = _CB("TsessB")
    _c = _CB("TsessB")
finally:
    KG.cfg = _orig_cfg
    REG.rate_reset(_KEY)
check("C4 the budget refills below the cap", _a == "ok" and _b == "ok", (_a, _b))
check("C5 past the cap the create is limited with a reason",
      _c != "ok" and _c.startswith("limited:"), _c)
_orig_consume = AR._consume_session_create_budget
try:
    AR._consume_session_create_budget = lambda k: "limited: probe"
    _rb = AR._job_create({"aim": "refactor the jobs store to normalise aims"},
                         caller="A12")
finally:
    AR._consume_session_create_budget = _orig_consume
check("C6 job.create returns the budget refusal, NOT a create",
      _rb.get("ok") is False and _rb.get("code") == "refused"
      and _rb.get("retryable") is False
      and "creation budget" in (_rb.get("error") or "")
      and "do not re-issue" in (_rb.get("error") or "").lower(), _rb)
check("C7 the source pins the per-session key + reuse of rate_consume",
      'rate_consume("job.create@%s"' in ARCH_SRC)
# regression: `_open_jobs_for` must read the LIST from the read MODEL, not walk the
# dict's keys (the Addendum-2 pin stubbed this function, so the crash shipped hidden).
_open = getattr(AR, "_open_jobs_for", None)
try:
    _ids = _open("A-nobody", JM)
    _ids_ok = isinstance(_ids, list)
except Exception as _e:  # noqa: BLE001
    _ids, _ids_ok = "raised %r" % (_e,), False
check("C8 _open_jobs_for reads the job list without crashing", _ids_ok, _ids)

# ---- D) a refusal refuses the reworded retry ---------------------------------
check("D1 the placeholder refusal carries code/retryable and forbids re-issue",
      '"code": "refused", "retryable": False' in ARCH_SRC
      and "do not re-issue the" in ARCH_SRC)

# ---- E) the failure notes never say "fix the arguments" for a refusal --------
_NR = getattr(AG, "_is_nonretryable_result", None)
_RN = getattr(AG, "_refused_note", None)
check("E1 the predicate + note exist", callable(_NR) and callable(_RN))
check("E2 a refusal shape is recognised",
      _NR is not None and _NR({"ok": False, "code": "refused", "retryable": False})
      and _NR({"ok": False, "retryable": False})
      and _NR({"ok": False, "duplicate_of": "J9"})
      and _NR({"ok": False, "error": "duplicate of job J9"}))
check("E3 a plain argument error is still retryable (NOT flagged)",
      _NR is not None and not _NR({"ok": False,
                                   "error": "at least one worker agent required"}))
_note = _RN("job.create", "job.create refused: the aim is not a unit of work") \
    if _RN else ""
check("E4 the refusal note forbids reworded arguments",
      "not an argument error" in _note.lower()
      and "do not" in _note.lower()
      and "fix the arguments and call the tool again" not in _note)
_cp_ref = AG._failed_call_check_prompt("boom", True)
_cp_gen = AG._failed_call_check_prompt("boom")
check("E5 the refused closure prompt forbids a reworded retry",
      "REFUSED" in _cp_ref and "fix the arguments" not in _cp_ref)
check("E6 the generic closure prompt is unchanged (still retryable)",
      "fix the arguments" in _cp_gen and "REFUSED" not in _cp_gen)
check("E7 the source wires the branch + the threaded flag",
      "_is_nonretryable_result(sub)" in AGENT_SRC
      and "_last_failed_refusal" in AGENT_SRC)

# ---- F) Fix 1 holds: the placeholder guard still refuses a non-task ----------
_pr = getattr(AR, "_placeholder_aim_reason", None)
check("F1 a placeholder aim is refused", _pr is not None
      and bool(_pr("dummy-placeholder-do-not-create-9"))
      and bool(_pr("x")) and bool(_pr("tbd")))
check("F2 a real brief passes",
      _pr is not None and _pr("refactor the jobs store to normalise aims") == "")

# ---- G) Fix 5 holds: ENGINEERING_POLICY names the creating-tool contract -----
POLICY = _read("src", "longrun", "agent", "prompts.py")
check("G1 the creating-tools policy line is present",
      "Creating tools validate, deduplicate and are rate-bounded" in POLICY
      and "idempotent success" in POLICY)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
