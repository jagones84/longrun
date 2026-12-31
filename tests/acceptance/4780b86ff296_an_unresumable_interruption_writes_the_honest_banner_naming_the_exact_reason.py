#!/usr/bin/env python3
"""4780b86ff296 — an unresumable interruption writes the honest banner naming the reason.

Operator (2026-12-31): the banner may appear ONLY when a resume is genuinely impossible,
and then it must say exactly that — never the ambiguous "if nothing follows, send a new
message to continue". The old notice was written for EVERY interruption (as an error),
so it also lied when the harness DID resume.

Locks:
  A  a deliberate stop (the resume window is exhausted) is a resume that is genuinely
     impossible → `inflight.recover` writes the ONE honest banner naming that reason;
  B  the banner carries `error_detail == "interrupted-unresumable"` and does NOT contain
     "if nothing follows";
  C  the CONTRAST: a resumable interruption writes NO banner (only the resume).

Deterministic: temp data home, injectable load/active/deliver, no server, no model.
Run: python3 tests/acceptance/4780b86ff296_an_unresumable_interruption_writes_the_honest_banner_naming_the_exact_reason.py
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-cannot-resume-")
for _k in ("DATA_DIR", "SESSIONS_DIR", "CONFIG_DIR", "GRAPH_DIR", "RUNS_DIR",
           "EDITS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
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


def _write(sid, extra=None):
    sess = {"id": sid, "title": sid, "created": 0,
            "interrupted": {"effect": "unknown_effect", "executed": 0, "at": time.time()},
            "messages": [{"role": "user", "content": "carry on"}]}
    if extra:
        sess.update(extra)
    with open(os.path.join(P.SESSIONS_DIR, sid + ".json"), "w", encoding="utf-8") as fh:
        json.dump(sess, fh)


# --- A/B: a deliberate stop = a genuinely impossible resume → the honest banner
for _p in (I.RESUMED, I.STOP_MARK):
    try:
        os.remove(_p)
    except OSError:
        pass
I.clear()
_write("s-unresumable")
# an OLD stop marker (older than the resume window) = a deliberate stop, not a restart
with open(I.STOP_MARK, "w", encoding="utf-8") as fh:
    json.dump({"ts": time.time() - 3600.0, "pid": 1, "reason": "exit"}, fh)

calls = []
rep = I.recover(60, 10,
                load=lambda sid: stores.load_session(sid),
                active=lambda sid: False,
                deliver=lambda sid, text: calls.append((sid, text)) or {"ok": True},
                clear_after=False)
check("A1 a deliberate stop resumes nothing", not calls and rep.get("stopped") is True,
      (rep, calls))

_sess = stores.load_session("s-unresumable")
_last = (_sess.get("messages") or [])[-1]
_text = str(_last.get("content") or "")
check("A2 the interrupted turn gets the ONE honest banner",
      _last.get("role") == "assistant" and _last.get("error") is True, _last)
check("A3 the banner NAMES the exact reason",
      "could not be resumed" in _text and "stopped" in _text, _text)
check("A4 the banner is tagged 'interrupted-unresumable' (not the resumable stamp)",
      _last.get("error_detail") == "interrupted-unresumable", _last.get("error_detail"))
check("A5 the ambiguous 'if nothing follows' wording is GONE",
      "if nothing follows" not in _text, _text)

# --- C: the CONTRAST — a resumable interruption writes NO banner --------------
try:
    os.remove(I.STOP_MARK)                     # no deliberate stop → resumable
except OSError:
    pass
try:
    os.remove(os.path.join(P.SESSIONS_DIR, "s-unresumable.json"))
except OSError:
    pass
I.clear()
_write("s-resumable")
calls.clear()
rep2 = I.recover(60, 10,
                 load=lambda sid: stores.load_session(sid),
                 active=lambda sid: False,
                 deliver=lambda sid, text: calls.append((sid, text)) or {"ok": True},
                 clear_after=False)
check("C1 a resumable interruption IS resumed",
      "s-resumable" in (rep2.get("resumed") or []) and len(calls) == 1, (rep2, calls))
_after = stores.load_session("s-resumable")
_banners = [m for m in (_after.get("messages") or []) if m.get("error") is True]
check("C2 …and gets NO banner (the resolution succeeds silently)", not _banners, _banners)

# --- D: the owner + the wording live in the resume module ---------------------
with open(os.path.join(REPO, "src", "longrun", "core", "inflight.py"),
          encoding="utf-8") as _f:
    _src = _f.read()
check("D1 inflight OWNS the honest 'could not resume' banner",
      "def _write_cannot_resume(" in _src and "could not " in _src
      and "be resumed automatically" in _src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
