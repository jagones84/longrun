#!/usr/bin/env python3
"""610fc0c543e9 — a restart-interrupted turn resumes in place: resume marker, NO banner.

Operator (2026-12-31): after a landing restart the WebUI showed THREE contradictory
things for ONE interrupted turn — "WORKED FOR 0.0S · 20 STEPS", a "[Harness restart]
resume", and an ERROR banner ("… the harness resumes it automatically when it can …
if nothing follows, send a new message to continue"). An interrupted turn has ONE
truthful presentation: it RESUMES IN PLACE (the resume marker) with NO error banner.
A banner may appear ONLY when a resume is genuinely impossible.

Locked here:
  A  the orphan sweep RECORDS the interruption and appends NO error banner (measured
     2026-12-31: session `architect` — banner, resume, banner; the resume is itself a
     user message, so a restart landing before its reply re-orphaned the session and
     re-bannered it);
  A2 the stamp is the idempotence key (a second sweep is a no-op);
  B  the resume path (`inflight.recover`) delivers the [Harness restart] marker;
  C  the transcript carries NO error banner for that interruption.

Deterministic: temp data home, injectable load/active/deliver, no server, no model.
Run: python3 tests/acceptance/610fc0c543e9_a_restart_interrupted_turn_resumes_in_place_with_the_resume_marker_and_no_error_banner.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-resume-marker-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I          # noqa: E402
from longrun.memory import stores               # noqa: E402
from longrun.util import paths as P             # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


for _p in (I.RESUMED, I.STOP_MARK):
    try:
        os.remove(_p)
    except OSError:
        pass
I.clear()

SID = "s-resume"
stores.save_session({"id": SID, "title": SID, "created": 0,
                     "messages": [{"role": "user", "content": "do the long thing"}]})

# --- A: the sweep RECORDS the interruption and appends no banner -------------
n1 = stores.reconcile_orphan_turns(SID)
check("A1 the sweep records the interruption", n1 == 1, n1)
n2 = stores.reconcile_orphan_turns(SID)
check("A2 a second sweep is a no-op (the stamp is the idempotence key)", n2 == 0, n2)
_saved = stores.load_session(SID)
check("A3 no error banner is appended (the tail is still the operator's turn)",
      (_saved.get("messages") or [])[-1].get("role") == "user",
      _saved.get("messages")[-1])
check("A4 the interruption is stamped for the resume",
      bool(_saved.get("interrupted")), _saved.get("interrupted"))

# --- B: the resume path delivers the [Harness restart] marker ----------------
calls = []
rep = I.recover(60, 10,
                load=lambda sid: stores.load_session(sid) if sid == SID else None,
                active=lambda sid: False,
                deliver=lambda sid, text: calls.append((sid, text)) or {"ok": True},
                clear_after=False)
check("B1 the interruption IS resumed", SID in (rep.get("resumed") or []), rep)
check("B2 the continuation carries the [Harness restart] marker",
      len(calls) == 1 and calls[0][0] == SID and I.is_resume_text(calls[0][1]), calls)

# --- C: no error banner anywhere in that transcript --------------------------
_after = stores.load_session(SID)
_banners = [m for m in (_after.get("messages") or [])
            if (m.get("meta") or {}).get("error") is True
            or m.get("error") is True
            or "interrupted by a service restart" in str(m.get("content") or "")]
check("C1 the transcript carries NO error banner for the interruption",
      not _banners, _banners)

with open(os.path.join(REPO, "src", "longrun", "memory", "stores.py"),
          encoding="utf-8") as _f:
    _src = _f.read()
_block = _src.split("def reconcile_orphan_turns(", 1)
_block = _block[1] if len(_block) > 1 else ""
_nxt = _block.find("\ndef ")
_block = _block[:_nxt] if _nxt >= 0 else _block
check("C2 the sweep never appends an error notice",
      "ERROR_PREFIX" not in _block and "append_message(" not in _block,
      "reconcile must record only; the resume owns the presentation")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
