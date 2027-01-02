#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the retry backoff is JITTERED, so a concurrent burst does not retry in lockstep.) — pins wording/structure/call-shape in model; drift reddens it with the behaviour intact
"""2b44a3ebd23d — the retry backoff is JITTERED, so a concurrent burst does not retry in lockstep.

Recent video transcriptions 2026-11-30 (Agents of Dev, "Beyond AI Doomer Hype:
Harness Engineering, Context Economics, and Agentic Workflows"): a first-hand
production lesson — a burst of ~120 concurrent calls all failed on a provider
queue-full at the SAME instant and all retried after the SAME fixed window, so
they bounced off the model again together ("I'm not randomizing the seconds …
you have a burst of 120 API calls that all fail simultaneously"). The fix is the
standard one: **jittered** exponential backoff.

Longrun's `model/rllm._open_with_retry` slept `2b44a3ebd23d` a DETERMINISTIC, doubling
`ROUTER_BACKOFF`; a batch or a set of parallel subagents that fail together thus
re-hit the router in lockstep. The wait is now spread by ±`router_backoff_jitter`
(a `limits:` config value, default 0.5; 0 restores the old behaviour).

  A  `_jittered` stays inside [delay·(1-j), delay·(1+j)] and under the ceiling
  B  a burst of same-instant calls gets MANY DIFFERENT waits (no lockstep)
  C  jitter 0 is an exact no-op (backwards compatible)
  D  the ceiling is respected even when delay·(1+j) exceeds it
  E  the knob is a config value with a tools.yaml row + env override
  F  `_open_with_retry` sleeps the jittered wait (regression pin)

Deterministic and offline: pure function + a seeded RNG, no server, no network.
Run: python3 tests/acceptance/2b44a3ebd23d_retry_jitter.py
"""
import os
import random
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1394-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import rllm as RL  # noqa: E402
from longrun.model import context_limits as CL  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


random.seed(1234)

# ── A · the wait stays in the intended band and under the ceiling ────────────
_j = RL.ROUTER_BACKOFF_JITTER
_d = 2.0
waits = [RL._jittered(_d) for _ in range(400)]
lo, hi = _d * (1 - _j), _d * (1 + _j)
check("A1 jitter is > 0 (jittering is ON)", _j > 0, _j)
check("A2 every wait is within [d·(1-j), d·(1+j)]",
      all(lo - 1e-9 <= w <= hi + 1e-9 for w in waits),
      (min(waits), max(waits), lo, hi))
check("A3 every wait is under the ceiling",
      all(w <= RL.ROUTER_BACKOFF_MAX + 1e-9 for w in waits), max(waits))

# ── B · a same-instant burst gets MANY DIFFERENT waits (no lockstep) ─────────
burst = [round(RL._jittered(0.75), 6) for _ in range(60)]
check("B1 a 60-call burst yields many distinct waits (anti-lockstep)",
      len(set(burst)) >= 20, len(set(burst)))

# ── C · jitter 0 is an exact no-op (the OLD behaviour, opt-out) ──────────────
_old = RL.ROUTER_BACKOFF_JITTER
try:
    RL.ROUTER_BACKOFF_JITTER = 0.0
    zeros = [RL._jittered(0.75) for _ in range(20)]
    check("C1 jitter 0 returns the delay unchanged (backwards compatible)",
          all(w == 0.75 for w in zeros), sorted(set(zeros)))
    # F · the OLD deterministic backoff WOULD have been a lockstep (the defect)
    check("F1 without jitter the whole burst retries at the SAME instant",
          len(set(zeros)) == 1, sorted(set(zeros)))
finally:
    RL.ROUTER_BACKOFF_JITTER = _old

# ── D · the ceiling still wins when delay·(1+j) would exceed it ──────────────
big = RL.ROUTER_BACKOFF_MAX * 3
capped = [RL._jittered(big) for _ in range(50)]
check("D1 a large base is clamped to the ceiling",
      all(w == RL.ROUTER_BACKOFF_MAX for w in capped), sorted(set(capped)))

# ── E · the knob is a config value (DEFAULTS + tools.yaml + env) ─────────────
check("E1 the key is in LIMITS_DEFAULTS", "router_backoff_jitter" in CL.LIMITS_DEFAULTS)
check("E2 the key has an env override",
      CL.LIMITS_ENV.get("router_backoff_jitter") == "LONGRUN_ROUTER_BACKOFF_JITTER")
_yaml = os.path.join(REPO, "config", "tools.yaml")
with open(_yaml, encoding="utf-8") as f:
    _txt = f.read()
check("E3 config/tools.yaml declares the knob", "router_backoff_jitter:" in _txt)
check("E4 the module binds the config value", RL.ROUTER_BACKOFF_JITTER == CL.limitf("router_backoff_jitter"))

# ── F · _open_with_retry sleeps the jittered wait (regression pin) ───────────
with open(os.path.join(REPO, "src", "longrun", "model", "rllm.py"), encoding="utf-8") as f:
    _rllm = f.read()
check("F2 _open_with_retry sleeps the jittered wait",
      "wait = _jittered(delay)" in _rllm and "time.sleep(wait)" in _rllm)
check("F3 the raw deterministic sleep is gone", "time.sleep(delay)" not in _rllm)

print("---")
ok = len(CHECKS) - len(FAILED)
print("2b44a3ebd23d: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
