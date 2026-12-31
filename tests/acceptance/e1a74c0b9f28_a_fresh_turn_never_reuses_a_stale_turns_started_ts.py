#!/usr/bin/env python3
"""e1a74c0b9f28 — a FRESH turn never reuses a stale turn's `started_ts`.

Deterministic — no model, no server, no network. Regression for the 2026-12-31
journal (session 0503fade9ec5), where `chat.run` records carried an EARLIER turn's
`started_ts` (1798739088.596): `turnstate.begin()` adopted a previous checkpoint's
origin whenever it was called with no `started_ts` — including when the leftover
checkpoint belonged to a DIFFERENT, already-ended turn. The inflight record now
closes at turn end and the origin is adopted ONLY for a same-turn re-begin.

Contract:
  A) a `begin()` with no origin while the checkpoint was touched within
     `PRESERVE_WINDOW_SECS` (a same-turn re-begin) PRESERVES the origin;
  B) a `begin()` with no origin while the checkpoint is STALE (older than the
     window) stamps a NEW origin — never the stale one;
  C) an EXPLICIT origin (a resumed turn) is always honoured, so the continuous
     restart clock is untouched.
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-ts-")
os.environ["LONGRUN_DATA_DIR"] = TMP

checks = []


def check(name, passed, detail=""):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not passed) else ""))


from longrun.core import turnstate as TS  # noqa: E402

# A: open a checkpoint, then re-begin it at once (the same-turn re-begin shape).
TS.begin("s1", started_ts=111.0)
_o_a = TS.begin("s1")
check("A a same-turn re-begin PRESERVES the origin", _o_a == 111.0, _o_a)

# B: age the checkpoint far beyond any sane window WITHOUT going through begin
# (which would refresh `ts`), then a fresh begin must NOT inherit the old origin.
_cur = TS.load("s1")
_cur["ts"] = time.time() - 600.0
with open(os.path.join(TMP, "turnstate", "s1.json"), "w", encoding="utf-8") as _fh:
    json.dump(_cur, _fh)
_o_b = TS.begin("s1")
check("B a STALE checkpoint's origin is NOT reused (a fresh turn stamps now)",
      _o_b != 111.0 and abs(_o_b - time.time()) < 5.0, _o_b)

# D: the preserve window is BOUNDED — an origin stays adoptable only for a
# same-turn re-begin, never for an arbitrarily old checkpoint.
_window = getattr(TS, "PRESERVE_WINDOW_SECS", None)
check("D the preserve window exists and is bounded (<= 60 s)",
      isinstance(_window, (int, float)) and 0 < _window <= 60, _window)

# C: an explicit origin (a resumed turn) is always honoured.
_o_c = TS.begin("s1", started_ts=222.0)
check("C an EXPLICIT origin (a resume) is honoured", _o_c == 222.0, _o_c)

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
