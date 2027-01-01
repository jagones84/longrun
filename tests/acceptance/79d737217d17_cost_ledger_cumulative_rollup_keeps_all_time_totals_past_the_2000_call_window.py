#!/usr/bin/env python3
"""79d737217d17 — cost ledger cumulative rollup keeps all time totals past the 2000 call window

WHY: `costs._save` wrote `led[-MAX_CALLS:]` (MAX_CALLS = 2000), so the ledger
DROPPED every older row and `summarise` / `all_summary` summed only the surviving
window. Measured on the operator's data home (2027-01-01): 6 session ledgers sat
at exactly 2000 entries and `cost.status{session:'telegram'}` answered
"2000 call(s)" — the CAP, not the truth — so the 30-session total ($49.60 /
19345 calls) was a sum of already-truncated files, and the same undercount
reached `spent_today` (the daily money hard stop), `by_model` and
`cost_per_success`.

The fix: the same per-session JSON carries a CUMULATIVE rollup beside the rolling
`entries` window; every append folds the row into the rollup BEFORE the slice, so
nothing is lost. All-time numbers come from the rollup; a `timeframe` window still
reads the retained entries and says so.

  A  after 2500 appends the all-time total is ALL 2500 calls, not the 2000 cap
  B  the retained window still honours MAX_CALLS (the file stays bounded)
  C  a timeframe window still reads the retained entries, and says so
  D  the file on disk carries the rollup beside the entries
  E  a legacy ledger (bare list, no rollup) still reads and SAYS its all-time
     numbers were derived from the retained rows
  F  the cross-session total uses the rollup
  G  spent_today (the daily money hard stop) is exact past the cap
  H  the per-model breakdown and cost_per_success use the rollup
  I  the whole-session `for_run` path reports the all-time truth

Deterministic: temp dirs, $1/1M token prices, no model, no network, no server.
Run: python3 tests/acceptance/79d737217d17_cost_ledger_cumulative_rollup_keeps_all_time_totals_past_the_2000_call_window.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-roll-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
# 1 USD / 1M tokens each way, so 1000 prompt tokens == $0.001 (a priced row).
os.environ["LONGRUN_PRICES"] = '{"m": [1, 1]}'
os.makedirs(os.environ["LONGRUN_COSTS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import lifecycle  # noqa: E402
from longrun.model import costs  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


N = 2500                      # well past MAX_CALLS (2000)
PER = 0.001                   # 1000 prompt tokens at $1/1M
SID = "roll-1"
USAGE = {"prompt_tokens": 1000, "completion_tokens": 0}

for _i in range(N):
    costs.record(SID, "m", USAGE)

s = costs.summary(SID, tail=5)
check("A1 all-time calls sum ALL %d appends (not the %d cap)" % (N, costs.MAX_CALLS),
      s.get("calls") == N, s.get("calls"))
check("A2 all-time total_usd sums all %d calls" % N,
      abs(float(s.get("total_usd") or 0) - N * PER) < 1e-6, s.get("total_usd"))
check("A3 all-time tokens_in sum all %d calls" % N,
      s.get("tokens_in") == N * 1000, s.get("tokens_in"))
check("A4 the all-time read says the rollup was STORED, not derived",
      s.get("rollup_basis") == "stored", s.get("rollup_basis"))

check("B1 the retained window is still bounded by MAX_CALLS",
      len(costs._load(SID)) == costs.MAX_CALLS, len(costs._load(SID)))
_rec = s.get("recent") or []
check("B2 `recent` comes from the retained window, newest first",
      len(_rec) == 5
      and float(_rec[0].get("ts") or 0) >= float(_rec[-1].get("ts") or 0),
      len(_rec))

win = costs.summary(SID, since=time.time() - 3600)
check("C1 a timeframe window still reads the retained entries (the cap)",
      win.get("calls") == costs.MAX_CALLS, win.get("calls"))
check("C2 the window's usd is the retained rows' usd",
      abs(float(win.get("total_usd") or 0) - costs.MAX_CALLS * PER) < 1e-6,
      win.get("total_usd"))
check("C3 a windowed read never claims to be the all-time rollup",
      win.get("rollup_basis") == "window", win.get("rollup_basis"))

with open(costs.path(SID), encoding="utf-8") as f:
    disk = json.load(f)
check("D1 the ledger file is an object carrying `entries` + `rollup`",
      isinstance(disk, dict) and isinstance(disk.get("entries"), list)
      and isinstance(disk.get("rollup"), dict), type(disk).__name__)
check("D2 `entries` is the bounded window",
      len(disk.get("entries") or []) == costs.MAX_CALLS,
      len(disk.get("entries") or []))
check("D3 the stored rollup counts every call",
      int((disk.get("rollup") or {}).get("calls") or 0) == N,
      (disk.get("rollup") or {}).get("calls"))
check("D4 the stored rollup carries the usd",
      abs(float((disk.get("rollup") or {}).get("usd") or 0) - N * PER) < 1e-6,
      (disk.get("rollup") or {}).get("usd"))

# ---- E: a ledger written BEFORE the rollup (a bare list) still reads ---------
LEG = "legacy-1"
_lrow = {"ts": time.time(), "model": "m", "prompt": 1000, "completion": 0,
         "cached": 0, "cache_write": 0, "usd": PER, "src": "estimate",
         "run": None, "status": "completed", "usage_basis": "reported"}
with open(costs.path(LEG), "w", encoding="utf-8") as f:
    json.dump([dict(_lrow) for _ in range(3)], f)
ls = costs.summary(LEG)
check("E1 a legacy bare-list ledger still reads (3 calls, $0.003)",
      ls.get("calls") == 3 and abs(float(ls.get("total_usd") or 0) - 3 * PER) < 1e-6,
      (ls.get("calls"), ls.get("total_usd")))
check("E2 it SAYS the all-time numbers were DERIVED from the retained rows",
      ls.get("rollup_basis") == "derived", ls.get("rollup_basis"))
costs.record(LEG, "m", USAGE)
ls2 = costs.summary(LEG)
check("E3 the next append keeps the old rows AND stores a rollup",
      ls2.get("calls") == 4 and ls2.get("rollup_basis") == "stored",
      (ls2.get("calls"), ls2.get("rollup_basis")))
with open(costs.path(LEG), encoding="utf-8") as f:
    _ldisk = json.load(f)
check("E4 the upgraded file holds the rollup beside the entries",
      isinstance(_ldisk, dict) and len(_ldisk.get("entries") or []) == 4
      and int((_ldisk.get("rollup") or {}).get("calls") or 0) == 4,
      (_ldisk if not isinstance(_ldisk, dict) else
       (len(_ldisk.get("entries") or []), (_ldisk.get("rollup") or {}).get("calls"))))

# ---- F: the cross-session total ---------------------------------------------
agg = costs.all_summary()
check("F1 the cross-session total counts every stored call",
      agg.get("calls") == N + 4, agg.get("calls"))
check("F2 and its usd includes them all",
      abs(float(agg.get("total_usd") or 0) - (N + 4) * PER) < 1e-6,
      agg.get("total_usd"))

# ---- G: the daily money hard stop reads the same truth ----------------------
check("G1 spent_today counts every call made today, past the cap",
      abs(costs.spent_today(SID) - N * PER) < 1e-6, costs.spent_today(SID))

# ---- H: the per-model breakdown and cost_per_success ------------------------
check("H1 by_model counts every call of the model",
      ((s.get("by_model") or {}).get("m") or {}).get("calls") == N,
      (s.get("by_model") or {}).get("m"))
cps = costs.cost_per_success(SID, end=lifecycle.END_GOAL_REACHED)
check("H2 cost_per_success's all-time spend is the rollup total",
      abs(float(cps.get("total_usd") or 0) - N * PER) < 1e-6, cps.get("total_usd"))
check("H3 and it counts every call", cps.get("calls") == N, cps.get("calls"))

# ---- I: the whole-session run-cost path -------------------------------------
fr = costs.for_run(SID, None)
check("I1 the whole-session for_run path reports the all-time truth",
      fr.get("calls") == N and abs(float(fr.get("usd") or 0) - N * PER) < 1e-6, fr)

# ---- J: a CORRUPT / partial stored rollup degrades, never crashes -----------
BAD = "corrupt-1"
_good = {"ts": time.time(), "model": "m", "prompt": 1000, "completion": 0,
         "cached": 0, "cache_write": 0, "usd": PER, "src": "estimate",
         "run": None, "status": "completed", "usage_basis": "reported"}
with open(costs.path(BAD), "w", encoding="utf-8") as f:
    json.dump({"entries": [_good, _good],
               "rollup": {"calls": "not-a-number", "by_model": [1, 2, 3]}}, f)
try:
    _bs = costs.summary(BAD)
    check("J1 a mangled rollup degrades to the derived read (2 calls, $0.002)",
          _bs.get("calls") == 2 and abs(float(_bs.get("total_usd") or 0) - 2 * PER) < 1e-6
          and _bs.get("rollup_basis") == "derived",
          (_bs.get("calls"), _bs.get("total_usd"), _bs.get("rollup_basis")))
    check("J2 the cross-session total survives it",
          isinstance(costs.all_summary().get("calls"), int))
except Exception as _exc:  # noqa: BLE001
    check("J1 a mangled rollup degrades to the derived read (2 calls, $0.002)",
          False, "raised %s: %s" % (type(_exc).__name__, _exc))
    check("J2 the cross-session total survives it", False, "raised")

# ---- K: a direct _save without a rollup must NOT shrink what is stored ------
SHR = "shrink-1"
for _i in range(costs.MAX_CALLS + 5):
    costs.record(SHR, "m", USAGE)
_before = int(costs.all_summary().get("calls") or 0)
costs._save(SHR, costs._load(SHR))          # a bare-list caller, no rollup
check("K1 a bare _save overwrites nothing the file already knew",
      int((json.load(open(costs.path(SHR), encoding="utf-8")).get("rollup") or {})
          .get("calls") or 0) == costs.MAX_CALLS + 5,
      (json.load(open(costs.path(SHR), encoding="utf-8")).get("rollup") or {}).get("calls"))
check("K2 the cross-session total did not shrink",
      int(costs.all_summary().get("calls") or 0) == _before, costs.all_summary().get("calls"))

# ---- L: unpriced / failed / missing-usage rows are counted, NEVER faked -----
UNP = "unpriced-1"
for _i in range(costs.MAX_CALLS + 3):
    costs.record(UNP, "m", {"note": "counterless"})    # opaque: no price, no tokens
_us = costs.summary(UNP)
check("L1 an unpriced ledger sums all its calls and reports usd 0.0 (never a fake price)",
      _us.get("calls") == costs.MAX_CALLS + 3 and _us.get("unknown_calls") == costs.MAX_CALLS + 3
      and _us.get("total_usd") == 0.0, (_us.get("calls"), _us.get("unknown_calls"), _us.get("total_usd")))
check("L2 cost_per_success on an unpriced-only ledger is None, never 0.0",
      costs.cost_per_success(UNP, end="goal_reached").get("cost_per_success_usd") is None,
      costs.cost_per_success(UNP, end="goal_reached"))

# ---- M: a PARTIAL stored rollup is not trusted as the whole truth ------------
PART = "partial-1"
with open(costs.path(PART), "w", encoding="utf-8") as f:
    json.dump({"entries": [_good, _good], "rollup": {"calls": 999}}, f)
_ps = costs.summary(PART)
check("M1 a rollup missing its counters degrades to the derived read",
      _ps.get("calls") == 2 and _ps.get("rollup_basis") == "derived",
      (_ps.get("calls"), _ps.get("rollup_basis")))

# ---- N: corrupt INNER fields degrade too (no bool/str trusted) ---------------
INNER = "inner-1"
_full = dict(costs._empty_rollup())
_full.update({"calls": 5, "usd": 0.005, "by_model": {"m": {"calls": "x"}}})
with open(costs.path(INNER), "w", encoding="utf-8") as f:
    json.dump({"entries": [_good], "rollup": _full}, f)
_ns = costs.summary(INNER)
check("N1 a by_model bucket with a string `calls` is rejected (derived, 1 row)",
      _ns.get("calls") == 1 and _ns.get("rollup_basis") == "derived",
      (_ns.get("calls"), _ns.get("rollup_basis")))

# ---- O: the daily money stop answers a whole day even with NO by_day --------
NOB = "nobyday-1"
_roll0 = costs._empty_rollup()
_roll0.update({"calls": 900, "priced_calls": 900, "usd": 0.9, "by_day": {}})
with open(costs.path(NOB), "w", encoding="utf-8") as f:
    json.dump({"entries": [dict(_good, usd=0.002)], "rollup": _roll0}, f)
check("O1 a missing by_day bucket never DROPS the retained row it should cover",
      abs(costs.spent_today(NOB) - 0.002) < 1e-9, costs.spent_today(NOB))

# ---- P: a rollup rebuilt after corruption SAYS it is derived ----------------
REC = "recovered-1"
with open(costs.path(REC), "w", encoding="utf-8") as f:
    json.dump({"entries": [_good], "rollup": {"calls": "broken"}}, f)
costs.record(REC, "m", USAGE)
_rs = costs.summary(REC)
check("P1 after a corrupt rollup the rebuild is reported as DERIVED, not complete",
      _rs.get("rollup_basis") == "derived" and _rs.get("calls") == 2,
      (_rs.get("rollup_basis"), _rs.get("calls")))

# ---- Q: review round 3 — a corrupt ledger must NEVER crash or poison a total --

# Q1 (fix 1): a non-numeric `ts` in a caller-supplied row must not raise out of
# `_rollup_add` / `_rollup_from_rows` — the by_day bucket is simply skipped.
try:
    _r = costs._rollup_from_rows([{"ts": "not-a-number", "model": "m",
                                   "prompt": 10, "usd": 0.001}])
    check("Q1 a non-numeric ts folds into the counters and skips only by_day",
          _r.get("calls") == 1 and abs(float(_r.get("usd") or 0) - 0.001) < 1e-9
          and _r.get("by_day") == {}, (_r.get("calls"), _r.get("by_day")))
except Exception as _exc:  # noqa: BLE001
    check("Q1 a non-numeric ts folds into the counters and skips only by_day",
          False, "raised %s: %s" % (type(_exc).__name__, _exc))
try:
    _r2 = costs._rollup_from_rows([{"ts": float("inf"), "model": "m", "prompt": 1}])
    check("Q1b an out-of-range ts (inf) does not raise either",
          _r2.get("calls") == 1, _r2.get("calls"))
except Exception as _exc:  # noqa: BLE001
    check("Q1b an out-of-range ts (inf) does not raise either", False, str(_exc))

# Q2 (fix 2): NaN / Infinity / a negative count is NOT a trusted stored number.
for _bad_name, _bad_val in (("nan", float("nan")), ("inf", float("inf")),
                            ("neg", -5)):
    _b = costs._empty_rollup()
    _b.update({"calls": 7, "priced_calls": 7, "usd": 0.007})
    _b["calls" if _bad_name != "nan" else "usd"] = _bad_val
    _p = "poison-" + _bad_name
    with open(costs.path(_p), "w", encoding="utf-8") as f:
        json.dump({"entries": [_good], "rollup": _b}, f)
    _ps2 = costs.summary(_p)
    check("Q2 a stored rollup with %s is rejected (derived, 1 row)" % _bad_name,
          _ps2.get("rollup_basis") == "derived" and _ps2.get("calls") == 1,
          (_ps2.get("rollup_basis"), _ps2.get("calls")))

# Q3 (fix 3): a bucket missing its inner keys is NOT a valid stored rollup.
for _shape, _blk in (("empty-bucket", {"m": {}}), ("partial-bucket", {"m": {"calls": 1}})):
    _b3 = costs._empty_rollup()
    _b3.update({"calls": 3, "priced_calls": 3, "usd": 0.003, "by_model": _blk})
    _p3 = "inner-" + _shape
    with open(costs.path(_p3), "w", encoding="utf-8") as f:
        json.dump({"entries": [_good], "rollup": _b3}, f)
    _s3 = costs.summary(_p3)
    check("Q3 a by_model bucket with %s is rejected (derived, 1 row)" % _shape,
          _s3.get("rollup_basis") == "derived" and _s3.get("calls") == 1,
          (_s3.get("rollup_basis"), _s3.get("calls")))

# Q4 (fix 4): a bare `_save` with a SMALLER window must not replace a bigger stored
# rollup, and a corrupt stored rollup stays flagged `recovered` after the rewrite.
SHR2 = "shrink-2"
for _i in range(costs.MAX_CALLS + 7):
    costs.record(SHR2, "m", USAGE)
costs._save(SHR2, costs._load(SHR2)[-10:])       # a 10-row window, no rollup
_sh2 = json.load(open(costs.path(SHR2), encoding="utf-8")).get("rollup") or {}
check("Q4 a bare _save with a 10-row window keeps the cumulative %d" % (costs.MAX_CALLS + 7),
      int(_sh2.get("calls") or 0) == costs.MAX_CALLS + 7, _sh2.get("calls"))
REC2 = "recovered-2"
with open(costs.path(REC2), "w", encoding="utf-8") as f:
    json.dump({"entries": [_good], "rollup": {"calls": "broken"}}, f)
costs._save(REC2, [_good])                       # a bare _save over a corrupt rollup
_rr = json.load(open(costs.path(REC2), encoding="utf-8")).get("rollup") or {}
check("Q4b a bare _save over a corrupt rollup keeps the `recovered` provenance",
      bool(_rr.get("recovered")) and costs.summary(REC2).get("rollup_basis") == "derived",
      (_rr.get("recovered"), costs.summary(REC2).get("rollup_basis")))

# Q5 (fix 5): a RECOVERED rollup's by_day is NOT exact — the daily stop must not
# trust a rebuilt bucket as the whole day.
REC3 = "recovered-3"
_r3 = costs._empty_rollup()
_r3.update({"calls": 5, "priced_calls": 5, "usd": 0.5, "recovered": True,
            "by_day": {costs._day_key(time.time()): {"calls": 5, "usd": 0.5}}})
with open(costs.path(REC3), "w", encoding="utf-8") as f:
    json.dump({"entries": [dict(_good, usd=0.002)], "rollup": _r3}, f)
check("Q5 a recovered by_day is not trusted as exact (the retained row is counted)",
      abs(costs.spent_today(REC3) - 0.002) < 1e-9, costs.spent_today(REC3))

# Q6 (fix 6): an extreme by_day key must not crash the daily-stop path.
EXT = "extreme-day"
_r6 = costs._empty_rollup()
_r6.update({"calls": 1, "priced_calls": 1, "usd": 0.001,
            "by_day": {"9999-99-99": {"calls": 1, "usd": 0.001}}})
with open(costs.path(EXT), "w", encoding="utf-8") as f:
    json.dump({"entries": [dict(_good, usd=0.002)], "rollup": _r6}, f)
try:
    _e6 = costs.spent_today(EXT)
    check("Q6 an extreme by_day key is skipped, the retained row still counted",
          abs(_e6 - 0.002) < 1e-9, _e6)
except Exception as _exc:  # noqa: BLE001
    check("Q6 an extreme by_day key is skipped, the retained row still counted",
          False, "raised %s: %s" % (type(_exc).__name__, _exc))

# Q7 (fix 7): `_read_store` reports the discarded flag itself — `record()` must not
# re-open the file (no second parse per append).
import inspect  # noqa: E402
_src = inspect.getsource(costs.record)
check("Q7 record() no longer re-reads the ledger via _discarded_rollup",
      "_discarded_rollup" not in _src and "discarded" in _src,
      [l for l in _src.splitlines() if "discard" in l][:3])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
