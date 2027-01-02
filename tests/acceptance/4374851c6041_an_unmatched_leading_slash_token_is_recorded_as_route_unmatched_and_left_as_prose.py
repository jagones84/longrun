#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (an unmatched LEADING `/token` is RECORDED, not silently prose.) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""4374851c6041 — an unmatched LEADING `/token` is RECORDED, not silently prose.

WHY (ReVERIFY-REGANTI, 2026-12-25): the gap report for S-2026-12-24-002 (Reganti,
"8 patterns") reopened pattern 2 (routing → fallback on uncertain classification).
longrun's dispatch is deterministic and lives in ONE place — `apply_skill_slash`
(`agent/agent.py`), called from `assemble_turn`. A `/<token>` that resolves to no
UI command, plugin, user command or skill was returned as PLAIN PROSE with NO
trace at all (`return m.group(0)  # unknown token = prose`): a mistyped `/skill`
or `/cmd` vanished into the generic loop and nothing — log, event, metric — said
the attempt had missed. That is the silent fallback the report asked to close.

Contract:
  A  `apply_skill_slash(message, unresolved=[...])` reports a LEADING unmatched
     token into `unresolved`, while the message is returned BYTE-IDENTICAL (an
     unknown token is still prose, never a repair)
  B  the trace is LEADING-ONLY: a mid-message `/token` (a path, not a command
     attempt) is NEVER reported — the branch cannot become prose noise
  C  a built-in UI command (`/status`) and a slash-free message report NOTHING
  D  `apply_skill_slash` keeps working with NO `unresolved` argument (back-compat)
  E  `assemble_turn` records ONE durable `route.unmatched` event (the explicit,
     recorded fallback), and the record is queryable from the durable log

Deterministic: no model, no network, no server. The behavioural half runs in an
ISOLATED child (throwaway LONGRUN_* dirs) so nothing reaches the live data home.
Run: python3 tests/acceptance/4374851c6041_an_unmatched_leading_slash_token_is_recorded_as_route_unmatched_and_left_as_prose.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SRC = _read("src", "longrun", "agent", "agent.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A/D/E: source contract (the named branch + the recorded trace) -----------
check("A1 apply_skill_slash takes the optional `unresolved` trace list",
      "def apply_skill_slash(message, unresolved=None):" in SRC)
check("A2 the unmatched returns go through the NAMED `_miss()` branch",
      "def _miss():" in SRC
      and "return _miss()" in SRC
      and "unresolved.append(token)" in SRC)
check("B1 the trace is LEADING-only (the branch reads the regex capture)",
      'leading = m.group(1) == ""' in SRC
      and "if leading and unresolved is not None:" in SRC)
check("B2 the raw prose returns are gone (both became `_miss()`)",
      "# unknown token = prose\n" not in SRC)
check("E1 assemble_turn calls apply_skill_slash with the trace list",
      "apply_skill_slash(message, unresolved=_unresolved)" in SRC)
check("E2 assemble_turn publishes ONE durable `route.unmatched` event",
      '_events.publish("route.unmatched"' in SRC
      and 'from longrun.core import events as _events' in SRC)

# ---- A/B/C/D/E: behaviour in an ISOLATED child -------------------------------
TMP = tempfile.mkdtemp(prefix="route-unmatched-")
env = os.environ.copy()
env["REPO"] = REPO
for k, v in (("LONGRUN_DATA_DIR", "data"), ("LONGRUN_SESSIONS_DIR", "sessions"),
             ("LONGRUN_GRAPHS_DIR", "graphs"), ("LONGRUN_THREADS_DIR", "threads")):
    os.makedirs(os.path.join(TMP, v), exist_ok=True)
    env[k] = os.path.join(TMP, v)
env["LONGRUN_DB"] = os.path.join(TMP, "events.db")

CHILD = r'''
import json, os, sys
sys.path.insert(0, os.path.join(os.environ["REPO"], "src"))
from longrun.agent.agent import apply_skill_slash
from longrun.core import events

out = {}
u = []
out["a1_msg"] = apply_skill_slash("/nope-xyz please do it", unresolved=u)
out["a1_tok"] = list(u)

u2 = []
out["a2_msg"] = apply_skill_slash("look at /nope-xyz here", unresolved=u2)
out["a2_tok"] = list(u2)

u3 = []
apply_skill_slash("/status", unresolved=u3)
out["c1_tok"] = list(u3)

u4 = []
apply_skill_slash("plain message, no slash", unresolved=u4)
out["c2_tok"] = list(u4)

out["d1"] = apply_skill_slash("/nope-xyz please do it")   # no `unresolved` arg

events.publish("route.unmatched", session="s1", token="nope-xyz")
out["e1_rows"] = events.query_events(kind="route.unmatched", limit=5)
print(json.dumps(out))
'''

try:
    proc = subprocess.run([sys.executable, "-c", CHILD], env=env, cwd=REPO,
                          capture_output=True, text=True, timeout=120)
    data = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 else {}
    err = (proc.stderr or "")[-400:]
except Exception as exc:  # noqa: BLE001
    data, err = {}, repr(exc)

check("A3 a LEADING unmatched token is reported; the message stays IDENTICAL",
      data.get("a1_tok") == ["nope-xyz"]
      and data.get("a1_msg") == "/nope-xyz please do it",
      {"tok": data.get("a1_tok"), "msg": data.get("a1_msg"), "err": err})
check("B3 a MID-message `/token` is NEVER reported (no prose noise)",
      data.get("a2_tok") == [] and data.get("a2_msg") == "look at /nope-xyz here",
      data.get("a2_tok"))
check("C1 a built-in UI command reports nothing", data.get("c1_tok") == [], data.get("c1_tok"))
check("C2 a slash-free message reports nothing", data.get("c2_tok") == [], data.get("c2_tok"))
check("D1 back-compat: no `unresolved` argument still returns prose unchanged",
      data.get("d1") == "/nope-xyz please do it", data.get("d1"))
check("E3 the `route.unmatched` record is durable and queryable",
      bool(data.get("e1_rows"))
      and data["e1_rows"][0].get("data", {}).get("token") == "nope-xyz",
      data.get("e1_rows"))

print("\n4374851c6041: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
