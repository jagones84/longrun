#!/usr/bin/env python3
"""d0de33d173b4 — the two self-improvement ledgers are BOUNDED.

Measured 2027-01-01 on the live home while auditing the lifecycle of every object
the app creates (operator: *"review lifecycle of all informatic objects that can be
created in the app"*): every store carries a bound — `events_keep` (200 000 rows),
`cost_retention_days` (30 d), `memory_max_records` (300), `TRASH_KEEP` (200 + 30 d),
`offload_keep_files` — except TWO, which grow with every turn and never shed a row:

  * `data/optimizer_runs.jsonl` — one row per optimizer run, **966 rows live**,
    written by `evolve/optimizer._log_run` with no cap at all;
  * `data/memory_attribution.json` — one record per memory id ever RETRIEVED,
    **891 records live**, and a memory that was invalidated or purged never left it.

What this pins:
  A  the attribution ledger stamps `last_used` on every note (helped or not);
  B  it keeps the newest `attribution_keep` records by last use, the running
     `_total` counter surviving, and is returned UNTOUCHED below the bound;
  C  the optimizer log keeps its newest `optimizer_log_keep` rows, reports how many
     it dropped, and a non-positive/unreadable bound falls back to the shipped
     2000 (never to "keep nothing");
  D  `_log_run` is wired to the trim, and the reader still reads the trimmed file;
  E  the two knobs exist in the shipped config AND its example, are editable in
     Settings > Harness, and the retention table names both ledgers.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/d0de33d173b4_*.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")

# Isolate the data home BEFORE any app import.
TMP = tempfile.mkdtemp(prefix="lr-ledger-caps-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_MEMORY_ATTRIBUTION"] = os.path.join(TMP, "memory_attribution.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_OPTIMIZER"] = "0"
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


from longrun.memory import attribution as att  # noqa: E402
from longrun.evolve import optimizer as opt  # noqa: E402

ATTR_FILE = os.environ["LONGRUN_MEMORY_ATTRIBUTION"]


def _ledger():
    with open(ATTR_FILE, encoding="utf-8") as f:
        return json.load(f)


# ── A · every note carries its clock ────────────────────────────────────────
att.note(["m1", "m2"], ["m1"], ts=1000.0)
led = _ledger()
check("A1 a noted memory carries uses/helped AND last_used",
      led["m1"].get("uses") == 1 and led["m1"].get("helped") == 1
      and led["m1"].get("last_used") == 1000.0, json.dumps(led["m1"]))
check("A2 a retrieved-but-unused memory is stamped too (that is its evidence)",
      led["m2"].get("uses") == 1 and led["m2"].get("helped") == 0
      and led["m2"].get("last_used") == 1000.0, json.dumps(led["m2"]))
check("A3 the running total counts every id of the turn",
      led.get("_total") == 2, str(led.get("_total")))
check("A4 an empty injection writes nothing",
      att.note([], []) is None and _ledger() == led)

# ── B · the bound: newest by last use, total kept, untouched below ──────────
_real_keep = att._keep
att._keep = lambda: 3
for i in range(6):                       # m1..m2 old, then 5 fresh ones
    att.note(["m%d" % (10 + i)], [], ts=2000.0 + i)
led = _ledger()
live = sorted(k for k in led if k != "_total")
check("B1 exactly `attribution_keep` records survive", len(live) == 3, str(live))
check("B2 the SURVIVORS are the most recently used",
      live == ["m13", "m14", "m15"], str(live))
check("B3 the least recently used are the ones dropped",
      "m1" not in led and "m2" not in led, str(live))
check("B4 the `_total` counter survives the prune", led.get("_total") == 8,
      str(led.get("_total")))
_d = {"a": {"uses": 1, "last_used": 5.0}, "b": {"uses": 1, "last_used": 1.0},
      "_total": 2}
check("B5 below the bound the SAME dict comes back (identity, no reshuffle)",
      att._prune(_d) is _d)
att._keep = lambda: 2
_b6 = att._prune({"_total": 9, "x": {"uses": 1}, "y": {"uses": 1, "last_used": 1.0},
                  "z": {"uses": 1, "last_used": 2.0}})
check("B6 a record with NO clock loses to a stamped one (never preferred)",
      sorted(k for k in _b6 if k != "_total") == ["y", "z"] and _b6["_total"] == 9,
      str(sorted(_b6)))
att._keep = _real_keep

# ── C/D · the optimizer log ─────────────────────────────────────────────────
log = os.path.join(os.environ["LONGRUN_DATA_DIR"], "optimizer_runs.jsonl")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
with open(log, "w", encoding="utf-8") as f:
    for i in range(10):
        f.write(json.dumps({"ts": float(i), "session": "s", "proposal": "p%d" % i}) + "\n")
check("C1 an under-bound log is left alone",
      opt._trim_log(keep=20) == 0 and sum(1 for _ in open(log, encoding="utf-8")) == 10)
_dropped = opt._trim_log(keep=4)
rows = [json.loads(ln) for ln in open(log, encoding="utf-8") if ln.strip()]
check("C2 it keeps the newest `keep` rows", len(rows) == 4, str(len(rows)))
check("C3 the LAST row is the newest one written", rows[-1]["ts"] == 9.0, str(rows[-1]))
check("C4 it reports how many rows it dropped", _dropped == 6, str(_dropped))
check("C5 a non-positive bound falls back to 2000, never to 'keep nothing'",
      opt._trim_log(keep=0) == 0 and len(rows) == 4, str(len(rows)))
_before = len(rows)
opt._log_run("sess-x", {"verdict": "noop"})
rows = [json.loads(ln) for ln in open(log, encoding="utf-8") if ln.strip()]
check("D1 `_log_run` appends a row (and the trim is wired into it)",
      len(rows) == _before + 1 and rows[-1]["session"] == "sess-x", str(rows[-1]))
check("D2 the reader still parses the trimmed file",
      len(opt.read_runs(limit=10)) == len(rows), str(len(opt.read_runs(limit=10))))
_src = open(os.path.join(SRC, "longrun", "evolve", "optimizer.py"), encoding="utf-8").read()
check("D3 the append path really calls the trim",
      "_trim_log()" in _src.split("def _log_run", 1)[1].split("def _trim_log", 1)[0])

# ── E · the wiring: config, example, Settings, the retention table ──────────
_cfg = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
_ex = open(os.path.join(REPO, "config", "examples", "tools.example.yaml"),
           encoding="utf-8").read()
check("E1 the shipped config declares both bounds",
      "optimizer_log_keep: 2000" in _cfg and "attribution_keep: 5000" in _cfg)
check("E2 the example ships the same two keys",
      "optimizer_log_keep: 2000" in _ex and "attribution_keep: 5000" in _ex)
_settings = open(os.path.join(SRC, "longrun", "core", "settings.py"), encoding="utf-8").read()
check("E3 both are editable in Settings (no knob without a door)",
      '_i("limits.optimizer_log_keep"' in _settings
      and '_i("limits.attribution_keep"' in _settings)
_arch = open(os.path.join(REPO, "docs", "ARCHITECTURE.md"), encoding="utf-8").read()
check("E4 the retention table names both ledgers",
      "Memory attribution ledger" in _arch and "Optimizer run log" in _arch)
check("E5 the attribution fallback is the shipped 5000", att._keep() == 5000,
      str(att._keep()))
check("E6 the log's configured bound is the shipped 2000 (read end to end)",
      opt.OPTIMIZER_LOG == log)
with open(log, "w", encoding="utf-8") as f:
    for i in range(2005):
        f.write(json.dumps({"ts": float(i), "session": "s", "proposal": "p"}) + "\n")
_gone = opt._trim_log()
check("E7 `_trim_log()` with no argument uses the CONFIG (2005 -> 2000)",
      _gone == 5 and sum(1 for _ in open(log, encoding="utf-8")) == 2000, str(_gone))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
