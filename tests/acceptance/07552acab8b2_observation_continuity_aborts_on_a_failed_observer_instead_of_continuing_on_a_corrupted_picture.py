#!/usr/bin/env python3
"""07552acab8b2 — observation continuity aborts on a failed observer instead of continuing on a corrupted picture

Source: Mastra *Observational Memory* (2026) and Anthropic Claude Managed Agents
"Dreaming" (2026), newly searched for the 2026-12-30 auto-scheduled harness
update. The frontier replaces lossy compaction with an append-only, dated
observation log (a background Observer plus a Reflector that condenses past a
token threshold) under a hard **fail-closed** rule: "if, for any reason, the
observer or the buffering step fails, the harness aborts the run rather than
continuing on a corrupted picture of the session". Longrun runs a two-stage
context pipeline (`model/context_engine.py`) and a batch dreaming pass
(`memory/dreaming_runner.py`) but records neither whether the log is
append-only/dated nor whether a failed observation step ABORTED — a thinner
summary looks like a good one. `harness/checks/observation_continuity.py` is the
pure, report-only half: a caller-supplied record in, a deterministic verdict
out, reached through `python3 forge.py observation-continuity <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `append_only` flags an out-of-order date (a rewrite, not an append), a
     duplicate id and an undated entry, and passes a dated, ordered, unique log;
  3. `continuity` is `continuous` with no failed step, `aborted-as-required`
     when a step failed AND the run aborted, and `continued-on-corrupted-picture`
     when a step failed and the run did NOT abort;
  4. `audit` reads `continued-on-corrupted-picture` as dominant, `log-rewritten`
     for a rewritten log, `aborted-as-required` for a clean abort, and
     `insufficient-data` for a record with neither a log nor a failed step —
     never a silent green;
  5. `advise` maps a harness profile onto the continuity it lacks;
  6. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `audit` is exercised on an empty record and `continuity` on a
record with no reported step.

Deterministic: no server, no model, no sandbox.
Run: python3 tests/acceptance/07552acab8b2_observation_continuity_aborts_on_a_failed_observer_instead_of_continuing_on_a_corrupted_picture.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-193-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import observation_continuity as OC  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


LOG = [
    {"id": "o1", "date": "2026-12-01T09:00"},
    {"id": "o2", "date": "2026-12-01T10:00"},
    {"id": "o3", "date": "2026-12-01T11:00"},
]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: an empty log has no append-only findings",
      OC.append_only([])["findings"] == [])
check("self-test: an empty record is insufficient-data",
      OC.audit({})["verdict"] == "insufficient-data")
check("self-test: a record with no reported step is continuous",
      OC.continuity({})["verdict"] == "continuous")

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(OC.FORMAT, str) and OC.FORMAT.strip() != "")

# ---- 2. append_only: dated, ordered, unique --------------------------------
clean = OC.append_only(LOG)
check("a dated, ordered, unique log has no findings",
      clean["format"] == OC.FORMAT and clean["entries"] == 3 and clean["findings"] == [], clean)
check("an out-of-order date is a rewrite, not an append",
      any(f["kind"] == "rewrite-out-of-order"
          for f in OC.append_only([{"id": "a", "date": "2026-12-02"},
                                   {"id": "b", "date": "2026-12-01"}])["findings"]))
check("a repeated id breaks the uniqueness an append-only log has",
      any(f["kind"] == "duplicate-id"
          for f in OC.append_only([{"id": "a", "date": "2026-12-01"},
                                   {"id": "a", "date": "2026-12-02"}])["findings"]))
check("an undated observation cannot be placed in the record",
      any(f["kind"] == "undated-observation"
          for f in OC.append_only([{"id": "a"}])["findings"]))

# ---- 3. continuity: fail-closed or not -------------------------------------
check("no failed step is continuous",
      OC.continuity({"observer_ok": True})["verdict"] == "continuous")
check("a failed step the run aborted on is aborted-as-required",
      OC.continuity({"observer_ok": False, "aborted": True})["verdict"]
      == "aborted-as-required")
check("a failed step with no abort is continued-on-corrupted-picture",
      OC.continuity({"buffer_ok": False})["verdict"] == "continued-on-corrupted-picture")
check("an explicit failed_steps list is honoured and named",
      OC.continuity({"failed_steps": ["reflector"]})["failed_steps"] == ["reflector"])
check("an aborted run with no failed step is still continuous",
      OC.continuity({"aborted": True})["verdict"] == "continuous")

# ---- 4. audit: the continuity verdict over the whole record -----------------
hit = OC.audit({"observation_log": LOG, "observer_ok": False})
check("a failed step the run continued on dominates the audit",
      hit["verdict"] == "continued-on-corrupted-picture"
      and any(f["kind"] == "continued-on-corrupted-picture" for f in hit["findings"]), hit)
check("a failed step the run aborted on is aborted-as-required",
      OC.audit({"observation_log": LOG, "observer_ok": False, "aborted": True})["verdict"]
      == "aborted-as-required")
check("a rewritten log reads log-rewritten",
      OC.audit({"observation_log": [{"id": "a", "date": "2026-12-02"},
                                    {"id": "b", "date": "2026-12-01"}]})["verdict"]
      == "log-rewritten")
check("a clean log with no failed step is continuous",
      OC.audit({"observation_log": LOG})["verdict"] == "continuous")
check("an empty record is insufficient-data with a no-log finding",
      OC.audit({})["verdict"] == "insufficient-data"
      and any(f["kind"] == "no-log" for f in OC.audit({})["findings"]))

# ---- 5. advise maps a harness profile onto the continuity it lacks ---------
ready = {k: True for k in ("append_only_log", "observations_dated",
                           "traces_observations_to_source", "aborts_on_failed_observer",
                           "resumes_from_log")}
check("an observation-continuous harness has no gaps", OC.advise(ready)["findings"] == [])
gaps = OC.advise({})
check("an unmeasured harness is told what it lacks",
      any(f["kind"] == "no-append-only" for f in gaps["findings"])
      and any(f["kind"] == "no-abort" for f in gaps["findings"]), gaps)

# ---- 6. the CLI route exists and is classified as a round group ------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(x for x in ap._actions if hasattr(x, "choices") and x.choices)
check("forge.py exposes an observation-continuity group",
      "observation-continuity" in sub.choices)
cmd = (sub.choices["observation-continuity"].get_default("fn")
       if "observation-continuity" in sub.choices else None)
check("the observation-continuity handler is a round group `cmd_harness` will list",
      cmd is not None
      and (getattr(cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([x.choices for x in sub.choices["observation-continuity"]._actions
         if getattr(x, "choices", None)] or [()])[0]
check("the group reaches append-only/continuity/audit/advise",
      {"append-only", "continuity", "audit", "advise"} <= set(acts), acts)


# ---- 7. review hardening: non-dict inputs + tolerant order/step parsing ----
# evolve.review (muse-ember) 2026-12-30: the module says "never raises" but
# .items()/.get() ran on list/str input, a bare string `failed_steps` was
# iterated character-by-character, and date order was a lexicographic compare
# ('9' > '10'). Each is a wrong verdict on a plausible record.
check("a non-dict record never raises in continuity/audit/advise",
      OC.continuity("nope")["verdict"] == "continuous"
      and OC.audit([1, 2])["verdict"] == "insufficient-data"
      and isinstance(OC.advise(["x"])["findings"], list))
check("a bare string failed_steps is ONE step, not its characters",
      OC.continuity({"failed_steps": "reflector"})["failed_steps"] == ["reflector"],
      OC.continuity({"failed_steps": "reflector"})["failed_steps"])
check("numeric timestamps order numerically (9 before 10)",
      OC.append_only([{"id": "a", "ts": "9"}, {"id": "b", "ts": "10"}])["findings"] == [],
      OC.append_only([{"id": "a", "ts": "9"}, {"id": "b", "ts": "10"}])["findings"])
check("a real out-of-order pair is still caught with numeric ts",
      any(f["kind"] == "rewrite-out-of-order"
          for f in OC.append_only([{"id": "a", "ts": "10"},
                                   {"id": "b", "ts": "9"}])["findings"]))
check("mixed ISO offsets compare as instants, not strings",
      OC.append_only([{"id": "a", "date": "2026-12-01T10:00:00+02:00"},
                      {"id": "b", "date": "2026-12-01T09:00:00+00:00"}])["findings"] == [],
      OC.append_only([{"id": "a", "date": "2026-12-01T10:00:00+02:00"},
                      {"id": "b", "date": "2026-12-01T09:00:00+00:00"}])["findings"])
check("a list document is read as the observation log itself",
      OC.audit(LOG)["verdict"] in OC.VERDICTS and OC.audit(LOG)["entries"] == 3,
      OC.audit(LOG))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
