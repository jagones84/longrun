#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the same tool failing with the same error signature past) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""02640d43a46b — the same tool failing with the same error signature past
the failed-repeat cap no longer stops the turn (the chain is forgiven
with the recorded exact failure), and job.create refuses a duplicate of
an identical created job.

Measured 2026-12-21 (session 76c7c41238a9, ASKME, turn 23:02-23:13 UTC):
the real work landed (evolve commit 310cd7a9, merge 934d0a83), then the
degraded model filled the board with duplicate jobs J20-J30 (identical
aim + coordinator A12 + workers, all status "created", never dispatched,
cost 0) and, in cleanup, emitted `job.create` 29 times with only
{"aim": "dummy ignore ..."} — a DIFFERENT aim text every time — and no
`agents`, refused every time with the same semantic error ("at least one
worker agent required in 'agents'"). `job.delete` was emitted 0 times.

Why the existing guards did not bound the FAILED chain:
  * JAG-183 refuses a verbatim re-run of the LAST failed call — every
    dummy aim changed the call hash, and interleaved successes cleared
    the remembered hash, so it never fired on this chain.
  * `blocked_repeat_cap` ceilings that same verbatim chain only.
  * The SUCCESS cap (`repeat_success_cap`) DID fire — the turn's
    stop_reason is `same_call_repeat`, on the repeated `job.get J20`
    (5 identical observations) — but only after 100 iterations / 633 s:
    the failing chain itself was unbounded. (This also answers the
    standing question whether the success cap covers job.get: it does;
    it fired exactly at cap on byte-identical observations.)

Contract pinned here (C/D amended 2026-12-26, operator order: NO repeat
guard — success or failure — kills a turn any more):
  A  `failed_repeat_cap` resolves like its siblings, flooring at 1
  B  `failure_signature` keys on (tool, structured failure kind/phase/
     error_type) or the error's first line — never on the args
  C  the turn loop counts failures per signature across the WHOLE turn;
     past the cap the chain is FORGIVEN (count restarts), the observation
     carries a visible REPEAT WARNING (failed) with the RECORDED EXACT
     failure, a durable `repeat.failed_answered` event is recorded and an
     autodebug entry is written; gate-only and benign outcomes never
     feed it; the turn NEVER stops for it
  D  the knob is config (tools.yaml + keepgoing DEFAULTS mirror), no
     `_kg_stop_reason` assignment names a repeat guard any more, and the
     /api/tools whitelist persists the knob
  E  both renderers label the stop and the WebUI knob is a real field
  F  `JobRegistry.create` answers a duplicate of an identical job still
     in "created" state with empty runs by REUSING it — an idempotent
     success naming the original (never an error), on a NORMALISED aim
     (trailing serial stripped, 2026-12-26 addendum 3); distinct jobs and
     re-creating after delete still work

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/02640d43a46b_*.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

_TMP = tempfile.mkdtemp(prefix="lr-02640-")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(_TMP, "jobs.json")
os.environ["LONGRUN_DATA_DIR"] = _TMP


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SRC = _read("src", "longrun", "agent", "agent.py")
KG = _read("src", "longrun", "plan", "keepgoing.py")
LC = _read("src", "longrun", "memory", "lifecycle.py")
TOOLS = _read("config", "tools.yaml")
API = _read("src", "longrun", "core", "api_v02.py")
UI = _read("webui", "assets", "app", "14-models-approvals.js")
TG = _read("src", "longrun", "core", "telegram", "render.py")
HTML = _read("webui", "index.html")
PANEL = _read("webui", "assets", "app", "16-tools-panels.js")
JOBS = _read("src", "longrun", "orchestrate", "jobs.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- A) the ceiling exists and resolves like its siblings -------------------
from longrun.agent import agent as A  # noqa: E402

check("A1 the resolver exists", callable(getattr(A, "failed_repeat_cap", None)))
check("A2 the fallback constant is 3", getattr(A, "FAILED_REPEAT_CAP", None) == 3,
      getattr(A, "FAILED_REPEAT_CAP", None))
_resolve = getattr(A, "failed_repeat_cap", None)
check("A3 a runtime-block value wins",
      _resolve is not None and _resolve({"failed_repeat_cap": 5}) == 5)
check("A4 it floors at 1 (0 cannot stop the FIRST failure)",
      _resolve is not None and _resolve({"failed_repeat_cap": 0}) == 1
      and _resolve({"failed_repeat_cap": -3}) == 1)
check("A5 the env override is honoured",
      os.environ.get("LONGRUN_FAILED_REPEAT_CAP") is not None
      or "LONGRUN_FAILED_REPEAT_CAP" in SRC)

# ---- B) the signature keys on the error, never the args ---------------------
_sig = getattr(A, "failure_signature", None)
_s1 = _sig("job.create", {"failure": {"kind": "semantic", "phase": "handler",
                                      "error_type": "semantic"}}, "") if _sig else None
_s2 = _sig("job.create", {"failure": {"kind": "semantic", "phase": "handler",
                                      "error_type": "semantic"}}, "") if _sig else None
check("B1 the structured failure record gives a stable signature", bool(_s1) and _s1 == _s2)
_s3 = _sig("job.create", {"error": "aim required"}, "") if _sig else None
check("B2 a different error is a different signature", bool(_s3) and _s3 != _s1)
_s4 = _sig("job.get", {"failure": {"kind": "semantic", "phase": "handler",
                                   "error_type": "semantic"}}, "") if _sig else None
check("B3 a different tool is a different signature", bool(_s4) and _s4 != _s1)
_s5 = _sig("shell.exec", {}, "boom: something broke\nsecond line") if _sig else ""
check("B4 the text fallback uses the error's first line only",
      _s5.endswith("boom: something broke") and "second line" not in _s5, _s5)
_s6 = _sig("job.create", {"failure": {"kind": "semantic", "phase": "handler",
                                      "error_type": "semantic"},
                          "error": "at least one worker agent required"}, "") if _sig else None
_s7 = _sig("job.create", {"failure": {"kind": "semantic", "phase": "handler",
                                      "error_type": "semantic"},
                          "error": "duplicate of job J9"}, "") if _sig else None
check("B5 same structured kind, different error text = different signature",
      bool(_s6) and bool(_s7) and _s6 != _s7)
_s8 = _sig("job.create", {"failure": {"kind": "semantic", "phase": "handler",
                                      "error_type": "semantic"},
                          "error": "at least one worker agent required"}, "") if _sig else None
check("B6 same structured kind + same error text = same signature (args vary freely)",
      bool(_s8) and _s8 == _s6)
_s9 = _sig("job.get", {"error": "job not found: J990"}, "") if _sig else None
_s10 = _sig("job.get", {"error": "job not found: J997"}, "") if _sig else None
check("B7 an error echoing the varying arg (its id/number) is still ONE signature",
      bool(_s9) and _s9 == _s10, _s9)

# ---- C) past the ceiling the chain is FORGIVEN, never a stop ----------------
check("C1 the cap is read once per turn from the runtime block",
      "_failed_repeat_cap = failed_repeat_cap(_runtime_cfg)" in SRC)
check("C2 failures are counted per signature across the whole turn",
      "_fail_sig_n[_sig] += 1" in SRC and "_fail_sig_n = Counter()" in SRC)
check("C3 the gate is failure-only (no gate-only, no benign exits)",
      "if _tool_failed and not _gate_only and not _benign_exit:" in SRC)
check("C4 past the cap the chain is forgiven (count restarts), warned and "
      "recorded — and NO stop reason is assigned",
      "_fail_sig_n[_sig] > _failed_repeat_cap" in SRC
      and "_fail_sig_n[_sig] = 0" in SRC
      and "_repeat_fail_record(" in SRC
      and "_repeat_fail_warn_note(" in SRC
      and '_kg_stop_reason = "failed_repeat"' not in SRC
      and '_kg_stop_reason = "blocked_repeat"' not in SRC)
check("C5 the crossing registers an autodebug entry",
      "_register_failed_repeat_autodebug(" in SRC
      and 'os.path.join(str(_paths.HOME_DIR), "autodebug")' in SRC)
check("C6 the recorded failure is the FULL observation, never a slice",
      "_fail_obs_by_sig[_sig] = obs" in SRC
      and "_last_failed_err = obs[:300]" not in SRC
      and '[:300]' not in SRC.split("def _repeat_block_note")[1].split("def ")[0])

# ---- D) config + blocking-stop registration ---------------------------------
check("D1 config/tools.yaml carries runtime.failed_repeat_cap",
      re.search(r"^\s{2}failed_repeat_cap:\s*3\b", TOOLS, re.M) is not None)
check("D2 keepgoing DEFAULTS mirrors the same key and value",
      '"failed_repeat_cap": 3' in KG)
check("D3 the lifecycle list keeps the historical labels for past turns, "
      "but the turn loop can no longer produce them",
      '"failed_repeat"' in LC
      and '_kg_stop_reason = "failed_repeat"' not in SRC
      and '_kg_stop_reason = "blocked_repeat"' not in SRC)
check("D4 the /api/tools runtime whitelist persists the knob",
      '"failed_repeat_cap"' in API)

# ---- E) labels + UI knob ------------------------------------------------------
check("E1 the WebUI STOP_LABEL names failed_repeat",
      "failed_repeat: " in UI and "stopped repeating a failing call" in UI)
check("E2 the Telegram twin names failed_repeat",
      '"failed_repeat": ' in TG and "stopped repeating a failing call" in TG)
check("E3 the WebUI knob is a form field with the same default",
      'id="rtFailRep"' in HTML and 'numField("rtFailRep", 3)' in PANEL
      and 'r.failed_repeat_cap ?? 3' in PANEL)

# ---- F) job.create dedup, both directions ------------------------------------
from longrun.orchestrate import jobs as JM  # noqa: E402

_r1 = JM.JOBS.create("compact the plan panel", coordinator="A12", agents=["A12"])
check("F1 a first create works", _r1.get("ok") is True, _r1.get("error", ""))
_j1 = (_r1.get("job") or {}).get("id")
_r2 = JM.JOBS.create("compact the plan panel", coordinator="A12", agents=["A12"])
check("F2 an identical created job is REUSED as an idempotent success "
      "(never an error that instructs a retry)",
      _r2.get("ok") is True and _r2.get("already_exists") is True
      and _r2.get("existing") == _j1
      and (_r2.get("job") or {}).get("id") == _j1, _r2.get("error", _r2))
check("F3 the store still holds exactly one such job",
      len([j for j in JM.JOBS.list()["jobs"]
           if j.get("aim") == "compact the plan panel"]) == 1)
_r3 = JM.JOBS.create("compact the plan panel", coordinator="A12", agents=["A12", "A9"])
check("F4 a different worker set is a distinct job", _r3.get("ok") is True,
      _r3.get("error", ""))
_r4 = JM.JOBS.create("a different brief", coordinator="A12", agents=["A12"])
check("F5 a different aim is a distinct job", _r4.get("ok") is True, _r4.get("error", ""))
_d = JM.JOBS.delete(_j1)
_r5 = JM.JOBS.create("compact the plan panel", coordinator="A12", agents=["A12"])
check("F6 after deleting the original, the same create works again",
      _d.get("ok") is True and _r5.get("ok") is True, _r5.get("error", ""))
# a job that has RUN never blocks a fresh identical create
_j5 = (_r5.get("job") or {}).get("id")
_store = JM._load()
_store["jobs"][_j5]["runs"] = {"A12": {"status": "done"}}
JM._save(_store)
_r6 = JM.JOBS.create("compact the plan panel", coordinator="A12", agents=["A12"])
check("F7 a job with runs does not block an identical fresh create",
      _r6.get("ok") is True, _r6.get("error", ""))

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
