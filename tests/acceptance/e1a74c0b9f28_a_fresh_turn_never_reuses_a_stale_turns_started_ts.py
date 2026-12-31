#!/usr/bin/env python3
"""e1a74c0b9f28 — the turn CLOCK: a fresh run never reuses a previous turn's `started_ts`.

Deterministic — no model, no server, no network. Regression for the 2026-12-31
journal (session 0503fade9ec5), where `chat.run` records carried an EARLIER turn's
`started_ts` (1798739088.596): `turnstate.begin()` adopted a previous checkpoint's
origin whenever it was called with no `started_ts` — including when the leftover
checkpoint belonged to a DIFFERENT, already-ended turn. The inflight record closes
at turn end and the origin is adopted ONLY for a same-turn re-begin.

Contract (turnstate checkpoint):
  A) a `begin()` with no origin while the checkpoint was touched within
     `PRESERVE_WINDOW_SECS` (a same-turn re-begin) PRESERVES the origin;
  B) a `begin()` with no origin while the checkpoint is STALE (older than the
     window) stamps a NEW origin — never the stale one;
  C) an EXPLICIT origin (a resumed turn) is always honoured, so the continuous
     restart clock is untouched;
  D) the preserve window is BOUNDED.

Contract (inflight record — the clock's durable twin):
  E) `begin()` records the origin and `end()` CLOSES the record (the file no
     longer lists the session) — a turn that ended leaves nothing behind;
  F) the NEXT `begin()` stamps a FRESH origin, never the closed record's — a
     later run cannot inherit a previous turn's `started_ts`;
  G) `end()` with a STALE token leaves a NEWER turn's record alone (the record
     belongs to the turn that owns it).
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

# E/F/G: the inflight record (the clock's durable twin) closes at turn end and is
# never reused by the NEXT turn.
from longrun.core import inflight as _inf  # noqa: E402

_inf.begin("s2", object(), started_ts=333.0)
check("E1 inflight.begin records the origin",
      (_inf.snapshot().get("s2") or {}).get("started_ts") == 333.0, _inf.snapshot().get("s2"))
_tokA = object()
_inf.begin("s2", _tokA, started_ts=333.0)
_inf.end("s2", _tokA)
check("E2 inflight.end CLOSES the record (a finished turn leaves nothing)",
      "s2" not in _inf.snapshot(), _inf.snapshot())
_inf.begin("s2", object())          # a fresh turn, no explicit origin
_rec = _inf.snapshot().get("s2") or {}
check("F the NEXT turn stamps a FRESH origin, never the closed one",
      _rec.get("started_ts") != 333.0 and abs((_rec.get("started_ts") or 0) - time.time()) < 5.0,
      _rec)
# a STALE token must not drop a newer turn's record. Both tokens stay referenced
# so `id()` cannot be reused (a freed object's id WOULD collide and mask the check).
_owner_tok = object()
_stale_tok = object()
_inf.begin("s3", _owner_tok, started_ts=444.0)
_inf.end("s3", _stale_tok)
check("G a stale token leaves a NEWER turn's record alone",
      "s3" in _inf.snapshot(), _inf.snapshot().get("s3"))

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
