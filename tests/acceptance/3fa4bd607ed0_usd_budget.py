#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the daily MONEY hard stop (Paperclip-class per-agent budget).) — pins wording/structure/call-shape in core, orchestrate, src/longrun/core; drift reddens it with the behaviour intact
"""3fa4bd607ed0 — the daily MONEY hard stop (Paperclip-class per-agent budget).

The harness already had a per-run TOKEN ceiling (`budget.max_tokens_per_run`) and a
runs-per-day agent cap, but no money cap: an unattended routine or a dependency
wave could spend past any budget unnoticed. This pins the ported mechanism:

* `budget.max_usd_per_day` (config/tools.yaml) is read by `_effective_usd_budget`;
  0 / negative / garbage = off, an explicit argument still wins;
* `costs.spent_today` reads the SAME priced ledger the Cost panel reads, from the
  local midnight — unpriced rows are skipped, never counted as a fake 0;
* `api_v02.usd_gate` reports `{over,spent,cap,warn,warn_pct}`;
* `agent_run_v2` stops a run with `termination="budget"` once the session's spend
  reaches the cap, announcing `budget_capped`;
* `jobs.JobRegistry._run_agent` REFUSES a turn for an over-cap agent (returns "")
  WITHOUT starting a worker, so the job fails loudly.

Deterministic: router stubbed, no model, no network, no server.
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1449-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
# 1 USD / 1M tokens each way, so N tokens == N/1e6 USD (a priced, deterministic row).
os.environ["LONGRUN_PRICES"] = '{"m": [1, 1]}'
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A             # noqa: E402
from longrun.model import costs as C               # noqa: E402
from longrun.tools import registry                 # noqa: E402
from longrun.orchestrate import jobs as J          # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _cfg(cap=None, warn=None):
    block = registry.load_config().setdefault("budget", {})
    saved = (block.get("max_usd_per_day"), block.get("warn_pct"))
    if cap is not None:
        block["max_usd_per_day"] = cap
    if warn is not None:
        block["warn_pct"] = warn
    return saved


def _restore(saved):
    block = registry.load_config().setdefault("budget", {})
    block["max_usd_per_day"], block["warn_pct"] = saved


def _seed(sid, tokens):
    """Price one call of `tokens` prompt tokens at $1/1M -> that many USD."""
    return C.record(sid, "m", {"prompt_tokens": int(tokens), "completion_tokens": 0})


# ---- A. the config entry -----------------------------------------------------
_eff = getattr(A, "_effective_usd_budget", None)
check("A0 api_v02._effective_usd_budget exists", callable(_eff))
if callable(_eff):
    saved = _cfg(cap=0)
    try:
        check("A1 zero means OFF", _eff(None) is None, _eff(None))
    finally:
        _restore(saved)
    saved = _cfg(cap=5.0)
    try:
        check("A2 the config value reaches the gate", _eff(None) == 5.0, _eff(None))
        check("A3 an explicit argument wins", _eff(2.0) == 2.0, _eff(2.0))
    finally:
        _restore(saved)
    saved = _cfg(cap=-1)
    try:
        check("A4 a negative cap is OFF", _eff(None) is None)
    finally:
        _restore(saved)
    saved = _cfg(cap="not-a-number")
    try:
        check("A5 garbage is OFF, never a raise", _eff(None) is None)
    finally:
        _restore(saved)

# ---- B. spent_today reads the priced ledger ---------------------------------
_mid = C.local_midnight()
check("B0 local_midnight is a past instant within 24h",
      0 < (time.time() - _mid) <= 86400 + 5, _mid - time.time())
check("B1 an empty ledger spends 0", C.spent_today("s-none") == 0.0)
_seed("s-spend", 900_000)
check("B2 900k tokens at $1/1M is $0.90", C.spent_today("s-spend") == 0.9,
      C.spent_today("s-spend"))
C.record("s-spend", "m", {"note": "counterless"})   # unpriced row must not count
check("B3 an unpriced row is skipped, not a fake 0",
      C.spent_today("s-spend") == 0.9, C.spent_today("s-spend"))

# ---- C. the gate -------------------------------------------------------------
check("C0 api_v02.usd_gate exists", callable(getattr(A, "usd_gate", None)))
saved = _cfg(cap=1.0, warn=0.8)
try:
    g = A.usd_gate("s-spend")     # spent 0.90, cap 1.00
    check("C1 spend between warn and cap warns but does not trip",
          g["warn"] is True and g["over"] is False, g)
    _seed("s-spend", 300_000)     # -> 1.20 total, over the 1.00 cap
    g = A.usd_gate("s-spend")
    check("C2 spend at/over the cap trips", g["over"] is True, g)
    check("C3 the gate reports the same number as the ledger",
          abs(g["spent"] - C.spent_today("s-spend")) < 1e-9, (g["spent"], C.spent_today("s-spend")))
finally:
    _restore(saved)
saved = _cfg(cap=0)
try:
    check("C4 with the cap off the gate never trips", A.usd_gate("s-spend")["over"] is False)
finally:
    _restore(saved)
check("C5 no session never trips", A.usd_gate("")["over"] is False)

# ---- D. the v2 loop really stops --------------------------------------------
from longrun.core import server as srv_mod          # noqa: E402
_orig_router = getattr(srv_mod, "router_stream", None)


def _fake_router(msgs, model, on_delta, usage=None, **kw):
    if usage is not None:
        usage.update({"prompt_tokens": 4, "completion_tokens": 2})
    return '{"thought":"x","action":"finish","summary":"done"}', ""


srv_mod.router_stream = _fake_router
A._srv = lambda: srv_mod
_events = []


def _ev(kind, **data):
    _events.append((kind, data))


try:
    saved = _cfg(cap=0)
    try:
        out = A.agent_run_v2("3fa4bd607ed0 no cap", max_steps=2, model="m", on_event=_ev,
                             session="s-none")
        check("D1 with no cap the run completes as today",
              out.get("termination") == "completed", out)
    finally:
        _restore(saved)

    saved = _cfg(cap=1.0, warn=0.8)
    try:
        _seed("s-cap", 2_000_000)     # $2.00 already spent today, cap $1.00
        out = A.agent_run_v2("3fa4bd607ed0 capped", max_steps=2, model="m", on_event=_ev,
                             session="s-cap")
        check("D2 an over-cap session stops the run as 'budget'",
              out.get("termination") == "budget", out)
        check("D3 the stop is announced with budget_capped",
              any(k == "agent.finish" and d.get("budget_capped") for k, d in _events),
              _events[-4:])
        check("D4 the run stops before doing work (one iteration)",
              len(out.get("trace") or []) == 1, out.get("trace"))

        _seed("s-warn", 850_000)     # $0.85 of a $1.00 cap -> warn band, not over
        _events.clear()
        out = A.agent_run_v2("3fa4bd607ed0 warn", max_steps=2, model="m", on_event=_ev,
                             session="s-warn")
        check("D5 a run in the warn band completes AND warns once",
              out.get("termination") == "completed"
              and any(k == "agent.budget_warning" for k, d in _events), _events[-5:])
    finally:
        _restore(saved)
finally:
    if _orig_router is not None:
        srv_mod.router_stream = _orig_router

# ---- E. a job turn is refused before a worker starts -------------------------
def _boom():
    raise AssertionError("a worker must NOT start when the agent is over its daily cap")


_orig_srv = J._srv
J._srv = _boom
try:
    saved = _cfg(cap=1.0, warn=0.8)
    try:
        _seed("s-job", 5_000_000)     # $5.00 spent, cap $1.00
        out = J.JOBS._run_agent("s-job", "do the work")
        check("E1 an over-cap job turn returns nothing (fails loudly)", out == "", repr(out))
    finally:
        _restore(saved)
finally:
    J._srv = _orig_srv

# ---- F. source locks (the caps are really wired into both loops) -------------
def _read(*parts):
    try:
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


_SRC = _read("src", "longrun", "core", "api_v02.py")
_JSRC = _read("src", "longrun", "orchestrate", "jobs.py")
check("F1 the v2 loop resolves the cap",
      "usd_budget = _effective_usd_budget(usd_budget)" in _SRC)
check("F2 the v2 loop checks the cap after a call",
      "usd_gate(session, usd_budget)" in _SRC and '"budget"' in _SRC)
check("F3 the job turn is gated before it runs",
      "usd_gate(sid)" in _JSRC and "_av02.usd_budget_message" in _JSRC)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
