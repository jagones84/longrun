#!/usr/bin/env python3
"""42714d709f85 — IR-5 + IR-4: the optimizer log has a reader, and the live `chat.done` carries
the turn duration the UI already reads.

Topic: the integration audit (`.agent/docs/plans/2026-11/2026-11-30_integration-audit.md`).
  * IR-5 — `optimizer_runs.jsonl` was write-only; `evolve/optimizer.read_runs` reads it and
    the CLI adapter (`forge.py optimizer runs`) surfaces it.
  * IR-4 — the feed's `chat.done` omitted `duration_s` while the client reads
    `d.duration_s`; `events.turn_end` and the agent's completion now carry it.

What this pins:
  A  `optimizer.read_runs` — empty when absent, parses rows newest-last, honours `limit`,
     skips a corrupt line;
  B  `events.turn_end` publishes a `chat.done` CARRYING `duration_s` for a real bracket,
     and still publishes one (no duration, no crash) when no turn is active;
  C  the agent completion publish and the events fallback both name `duration_s`;
  D  the CLI wiring — `forge.py` owns the `optimizer runs` group and its handler.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/42714d709f85_optimizer_runs_and_duration.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1338-")
OS_LOG = os.path.join(TMP, "optimizer_runs.jsonl")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OPTIMIZER_LOG"] = OS_LOG
os.environ["LONGRUN_OPTIMIZER"] = "0"
for d in ("data", "sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── A · optimizer.read_runs ─────────────────────────────────────────────────
from longrun.evolve import optimizer as opt  # noqa: E402

check("A1 no log yet -> []", opt.read_runs() == [])
with open(OS_LOG, "w", encoding="utf-8") as f:
    f.write(json.dumps({"ts": 1.0, "session": "s1", "proposal": None}) + "\n")
    f.write("this is not json\n")
    f.write(json.dumps({"ts": 2.0, "session": "s2", "proposal": "P1"}) + "\n")
rows = opt.read_runs()
check("A2 a corrupt line is skipped, the two good rows remain", len(rows) == 2, len(rows))
check("A3 newest is LAST", rows[-1]["session"] == "s2", rows)
check("A4 limit keeps the newest", [r["session"] for r in opt.read_runs(1)] == ["s2"],
      opt.read_runs(1))
check("A5 the rows are parsed dicts", isinstance(rows[0], dict) and rows[0]["session"] == "s1", rows[0])

# ── B · events.turn_end carries duration_s ──────────────────────────────────
import longrun.core.events as ev  # noqa: E402

captured = []
_orig = ev.publish


def _rec(kind, **data):
    captured.append((kind, data))


try:
    ev.publish = _rec
    tok = ev.turn_begin("sess-dur")
    time.sleep(0.02)
    ev.turn_end("sess-dur", tok)
finally:
    ev.publish = _orig
done = [d for k, d in captured if k == "chat.done"]
check("B1 a real bracket publishes chat.done", len(done) == 1, done)
check("B2 that chat.done CARRIES duration_s >= 0",
      bool(done) and isinstance(done[-1].get("duration_s"), (int, float))
      and done[-1]["duration_s"] >= 0, done[-1] if done else None)

captured.clear()
try:
    ev.publish = _rec
    ev.turn_end("nobody", None)
finally:
    ev.publish = _orig
done = [d for k, d in captured if k == "chat.done"]
check("B3 no active turn still publishes chat.done (no crash)", len(done) == 1, done)
check("B4 no ts -> no duration_s (never a fabricated 0)",
      bool(done) and "duration_s" not in done[-1], done[-1] if done else None)

# ── C · the two publish sites name duration_s (read-only pins) ──────────────
with open(os.path.join(SRC, "longrun", "agent", "agent.py"), encoding="utf-8") as fh:
    agent_src = fh.read()
check("C1 the agent completion publish carries duration_s",
      'duration_s=(_turn_stats or {}).get("duration_s")' in agent_src)
with open(os.path.join(SRC, "longrun", "core", "events.py"), encoding="utf-8") as fh:
    events_src = fh.read()
check("C2 the events fallback publish carries duration_s",
      'publish("chat.done", session=sid, duration_s=_dur)' in events_src)

# ── D · CLI wiring (read-only pins) ─────────────────────────────────────────
with open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8") as fh:
    forge_src = fh.read()
check("D1 forge owns the optimizer group", 'add_parser("optimizer")' in forge_src)
check("D2 forge owns the handler", "def cmd_optimizerruns(" in forge_src)
check("D3 the handler imports the reader",
      "from longrun.evolve import optimizer as optimizer_mod" in forge_src)
check("D4 the handler calls read_runs", "optimizer_mod.read_runs(" in forge_src)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
