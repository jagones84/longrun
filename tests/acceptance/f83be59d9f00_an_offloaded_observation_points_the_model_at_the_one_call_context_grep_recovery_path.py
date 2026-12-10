#!/usr/bin/env python3
"""f83be59d9f00 — an offloaded observation points the model at the one-call context grep recovery path

WHY: when a tool output is over `context.tool_obs_limit`, the model gets a file
reference and is told to read it back with `fs.read` WINDOWS. But the SAME output
is also appended verbatim to the session's lossless history log, which the
existing `context action=grep` searches with a regex in ONE call (index-free,
arXiv:2611.25123). The note named ONLY the multi-round-trip window walk, so
locating a single line in a big output cost N calls when one search would do.

This pins that the note now ALSO names the existing grep path — and does so ONLY
when the history log actually holds the whole output (its per-entry cap,
`stores.HISTORY_LOG_ENTRY_MAX`); above the cap the log truncates and the file is
the only complete copy, so advertising grep there would over-promise.

Run: python3 tests/acceptance/f83be59d9f00_an_offloaded_observation_points_the_model_at_the_one_call_context_grep_recovery_path.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-f83be59d9f00-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

# Import order matters: server.py imports agent.py, so importing the latter first
# leaves a partially initialized module (circular ImportError).
from longrun.core import server as _srv          # noqa: E402,F401
from longrun.agent import agent                    # noqa: E402
from longrun.memory import stores                  # noqa: E402
from longrun.model import context_limits as _cl    # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


agent.DATA_DIR = os.path.join(TMP, "data")

# ---- A) the cap is a SINGLE, CONFIG-backed source of truth ------------------
cap = int(getattr(stores, "HISTORY_LOG_ENTRY_MAX", 0))
check("A1 stores exposes the history-log per-entry cap",
      cap > 0, cap)
# The operator's rule: no number is a Python literal — this cap is a config value
# (`context.history_log_max`), settable live from Settings ▸ Harness. If a literal
# ever replaces the binding, this fails.
check("A1b the cap IS the config value, not a hardcoded literal",
      cap == int(_cl.get("history_log_max")), (cap, _cl.get("history_log_max")))

# Behaviourally prove `append_history_log` truncates AT that cap, so the note's
# gate and the log cannot drift.
stores.SESSIONS_DIR = os.path.join(TMP, "sessions")
try:
    stores.ensure_dirs()
except Exception:  # noqa: BLE001
    os.makedirs(stores.SESSIONS_DIR, exist_ok=True)
SID = "f83be59d9f00"
stores.append_history_log({"id": SID}, "tool", "z" * (cap + 5000), kind="tool")
log_path = stores.history_log_path(SID)
log_text = open(log_path, encoding="utf-8", errors="replace").read() if os.path.isfile(log_path) else ""
check("A2 the log truncates with the marker naming the CAP",
      ("log entry truncated at %d chars" % cap) in log_text,
      log_text[-80:])
check("A3 the log body stops at the cap",
      len(log_text) < cap + 2000, len(log_text))

# ---- B) an output WITHIN the cap names the grep path ------------------------
small = "x" * agent.CHAT_TOOL_OBS_LIMIT + "\nEND-MARKER\n" + ("y" * 500)
ref_small = agent.offload_observation({"id": "sess-f83be59d9f00"}, "shell", small)
check("B1 the fs.read window path is still advertised",
      "FULL OUTPUT FILE:" in ref_small and "fs.read" in ref_small, ref_small[:200])
check("B2 the one-call grep path is named (tool=context, action=grep)",
      '"tool":"context"' in ref_small and '"action":"grep"' in ref_small,
      ref_small[-400:])
check("B3 grep is offered as a SEARCH, distinct from the read-back walk",
      "history log" in ref_small, ref_small[-400:])
check("B4 the reference stays far smaller than the payload (context bounded)",
      len(ref_small) < len(small) // 2, (len(ref_small), len(small)))

# ---- C) an output ABOVE the cap does NOT name grep (honest gate) ------------
big = "x" * (cap + 5000)
ref_big = agent.offload_observation({"id": "sess-f83be59d9f00"}, "shell", big)
check("C1 above the cap the file path is still advertised",
      "FULL OUTPUT FILE:" in ref_big, ref_big[:200])
check("C2 above the cap the grep path is NOT advertised (no over-promise)",
      '"action":"grep"' not in ref_big, ref_big[-400:])

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
