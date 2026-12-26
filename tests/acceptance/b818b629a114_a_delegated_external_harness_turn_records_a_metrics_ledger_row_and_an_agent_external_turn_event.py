#!/usr/bin/env python3
"""b818b629a114 — a delegated external harness turn records a metrics ledger row and an agent external turn event

WHY: the metaharness "paperclip" delegation runs a whole turn on an external
binary (Claude Code / Codex), but that branch of `agent.chat_once` RETURNS
before the in-process loop's `runmetrics.start`. Measured on the live tree: a
delegated turn left NO metrics ledger row (`data/runs/`), NO `agent.*` event and
NO classified failure — the harness's own loop was a black box in the
observability seam (G1). This pin instruments that seam through ONE helper and
proves the ledger row, the event and the failure classification all appear.

The test uses FAKE harnesses (temp binaries), so it needs no real auth and
spends no external quota. Run:
    python3 tests/acceptance/b818b629a114_a_delegated_external_harness_turn_records_a_metrics_ledger_row_and_an_agent_external_turn_event.py
"""
import os
import sys
import tempfile
import textwrap

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-extharness-rec-")
# Isolate the ledger + the event log BEFORE any longrun import (both read their
# dirs at import time). battery.sh already exports these knobs.
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(_tmp, "runs")
for _d in ("sessions", "cfg", "data", "runs"):
    os.makedirs(os.path.join(_tmp, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

_fake_bin = os.path.join(_tmp, "fakeharness")
_boom_bin = os.path.join(_tmp, "failharness")
_providers_path = os.path.join(_tmp, "providers.yaml")
with open(_providers_path, "w", encoding="utf-8") as _f:
    _f.write("providers:\n"
             "  - id: fake-harness\n    name: Fake Harness\n    kind: harness\n"
             "    harness: %s\n    models: []\n"
             "  - id: fail-harness\n    name: Fail Harness\n    kind: harness\n"
             "    harness: %s\n    models: []\n"
             "  - id: missing-harness\n    name: Missing Harness\n    kind: harness\n"
             "    harness: /no/such/extharness-binary\n    models: []\n"
             % (_fake_bin, _boom_bin))
os.environ["LONGRUN_PROVIDERS"] = _providers_path
os.environ["LONGRUN_PROVIDERS_LOCAL"] = os.path.join(_tmp, "providers.local.yaml")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.harness.execution import external as ex
from longrun.model import runmetrics as rm
from longrun.core import events

# ---- fixtures ---------------------------------------------------------------
fake = os.path.join(_tmp, "fakeharness")
with open(fake, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        #!/usr/bin/env python3
        import sys
        data = sys.stdin.read()
        sys.stdout.write("EXT-ECHO:" + data.strip() + "\\n")
        sys.exit(0)
        '''))
os.chmod(fake, 0o755)

boom = os.path.join(_tmp, "failharness")
with open(boom, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        #!/usr/bin/env python3
        import sys
        sys.stderr.write("boom\\n")
        sys.exit(3)
        '''))
os.chmod(boom, 0o755)

cfg_path = os.path.join(_tmp, "harness.yaml")
with open(cfg_path, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        run_timeout_s: 20
        max_output_chars: 100000
        drivers:
          fake:
            match: [fakeharness]
            argv: []
            prompt_via: stdin
            resume_flag: "--resume"
          boom:
            match: [failharness]
            argv: []
            prompt_via: stdin
        '''))
os.environ["LONGRUN_EXTHARNESS_CFG"] = cfg_path

# ---- A: the helper exists ---------------------------------------------------
check("A1 external.record_delegated_turn is exported", callable(getattr(ex, "record_delegated_turn", None)))

# ---- B: a GOOD delegated turn leaves a ledger row ---------------------------
_good = ex.delegate_turn({"workspace": _tmp}, "ping", model="fake-harness")
check("B0 the delegated seam ran on the fake harness", _good is not None and _good.get("ok") is True, _good)
_good["duration_ms"] = 1234            # a deterministic clock for the ledger check
_out = ex.record_delegated_turn({"id": "sess-good"}, _good, model="fake-harness")
row = rm.get("sess-good")
check("B1 the good turn wrote a metrics ledger row", isinstance(row, dict), row)
check("B2 the row is a clean 'done' run", isinstance(row, dict)
      and row.get("outcome") == "done" and row.get("failure_cause") is None, row)
check("B3 the row carries the CALLER's clock + the model ref",
      isinstance(row, dict) and row.get("duration_s") == 1.2 and row.get("model") == "fake-harness", row)
check("B4 the helper returns the classification it wrote",
      _out.get("ok") is True and _out.get("failure_cause") is None
      and _out.get("failure_layer") is None, _out)

# ---- C: the good turn published an agent.external_turn event ----------------
_evs = events.query_events(session="sess-good", kind=ex.EVENT_KIND)
check("C1 the good turn published an agent.external_turn event", len(_evs) >= 1, _evs)
_d0 = (_evs[0].get("data") if _evs else {}) or {}
check("C2 the event says it succeeded and names the harness",
      _d0.get("ok") is True and _d0.get("provider") == "fake-harness"
      and _d0.get("harness") == _good.get("harness") and bool(_d0.get("harness")), _d0)
check("C3 the event carries the harness duration", _d0.get("duration_ms") == 1234, _d0)

# ---- D: a FAILING delegated turn is classified ------------------------------
_bad = ex.delegate_turn({"workspace": _tmp}, "x", model="fail-harness")
check("D0 the delegated seam failed on the boom harness", _bad is not None and _bad.get("ok") is False, _bad)
_bout = ex.record_delegated_turn({"id": "sess-bad"}, _bad, model="fail-harness")
brow = rm.get("sess-bad")
check("D1 the failing turn wrote a 'failed' ledger row",
      isinstance(brow, dict) and brow.get("outcome") == "failed", brow)
check("D2 the failing row carries one of the four legacy cause buckets",
      isinstance(brow, dict) and brow.get("failure_cause") in
      ("provider", "budget", "model", "harness"), brow)
check("D3 the failing row carries an engineering layer",
      isinstance(brow, dict) and brow.get("failure_layer") in ("harness", "loop", "graph"), brow)
check("D4 the helper returns the same classification it wrote",
      _bout.get("failure_cause") == (brow or {}).get("failure_cause")
      and _bout.get("failure_layer") == (brow or {}).get("failure_layer"), _bout)
_bevs = events.query_events(session="sess-bad", kind=ex.EVENT_KIND)
_bd = (_bevs[0].get("data") if _bevs else {}) or {}
check("D5 the failure published its own event with the same cause",
      len(_bevs) >= 1 and _bd.get("ok") is False
      and _bd.get("failure_cause") == _bout.get("failure_cause"), _bd)

# ---- E: a MISSING binary is also classified (never a silent black box) ------
_miss = ex.delegate_turn({}, "x", model="missing-harness")
check("E0 a missing harness is an honest failed dict", isinstance(_miss, dict) and _miss.get("ok") is False, _miss)
mout = ex.record_delegated_turn({"id": "sess-miss"}, _miss, model="missing-harness")
mrow = rm.get("sess-miss")
check("E1 the missing-binary turn still wrote a ledger row with a cause",
      isinstance(mrow, dict) and mrow.get("failure_cause") is not None, mrow)
check("E2 its stop reason names the external harness",
      mout.get("stop_reason") == ex.FAIL_STOP, mout)

# ---- F: a timeout maps to the budget bucket ---------------------------------
_tres = {"ok": False, "timeout": True, "duration_ms": 500, "exit_code": -9,
         "harness": "fake-harness", "provider": "fake-harness"}
tput = ex.record_delegated_turn({"id": "sess-timeout"}, _tres, model="fake-harness")
trow = rm.get("sess-timeout")
check("F1 a timed-out harness turn classifies as a budget cause in the harness layer",
      isinstance(trow, dict) and trow.get("failure_cause") == "budget"
      and trow.get("failure_layer") == "harness" and tput.get("stop_reason") == "timeout", trow)

# ---- G: the helper is dishonest-proof ---------------------------------------
_g = ex.record_delegated_turn(None, None)
check("G1 garbage in, an honest dict out, never a raise", isinstance(_g, dict), _g)

_dres = ex.record_delegated_turn({"id": "sess-dur"}, {"ok": False,
                                 "duration_ms": "12.5", "error": "boom"},
                                 model="fake-harness")
check("G2 a float-string duration_ms never raises",
      isinstance(_dres, dict) and _dres.get("ok") is False, _dres)
check("G3 an external-harness failure lands in the HARNESS layer",
      _dres.get("failure_layer") == "harness", _dres)

# ---- H: the seam is WIRED into chat_once ------------------------------------
_agentsrc = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
_blk = _agentsrc[_agentsrc.index("if _delegated is not None:"):]
_llm = _blk.index("tool_ctx = _server().chat_tool_context()")
check("H1 chat_once records the delegated turn", "record_delegated_turn" in _blk[:_llm])
check("H2 the record happens BEFORE the delegated branch returns",
      "record_delegated_turn" in _blk[:_llm]
      and _blk.index("record_delegated_turn") < _blk.index("return _dtext"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
