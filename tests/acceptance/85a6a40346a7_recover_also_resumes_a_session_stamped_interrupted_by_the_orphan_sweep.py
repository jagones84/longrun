#!/usr/bin/env python3
"""85a6a40346a7 — recover() also resumes a session the orphan sweep stamped interrupted.

WHY (operator, 2026-12-18: "why did the restart stop too? It shouldn't do it — you
should have continued after the restart"): after a service restart this session sat
with the transcript notice "the harness resumes it automatically when it can" and
NOTHING resumed it until the operator typed "Proceed" by hand.

The resume promised by that notice is `inflight.recover()`, but recover() built its
work list from `data/inflight_turns.json` ∪ `turnstate.resumable()` only:

  * the clean drain (`_drain_and_exit` → the turn parks → `turn_end`) REMOVES the
    inflight record;
  * a kill that lands before the loop's first checkpoint leaves no turnstate file.

So `reconcile_orphan_turns` stamped `sess["interrupted"]`, printed the promise, and
no later boot ever looked at that session again. Every stamped orphan is recover()
work now, and the stamp is cleared once the continuation is really delivered.

Deterministic: no server, no model — load/active/deliver injected.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-orphan-resume-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight as I  # noqa: E402
from longrun.util import paths as P  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _orphan_sess():
    """A session the orphan sweep closed: trailing user turn + the stamp, notice."""
    return {
        "id": "s-orphan",
        "interrupted": {"effect": "unknown_effect", "executed": 0, "at": 1.0},
        "messages": [
            {"role": "user", "content": "do the thing"},
            {"role": "assistant", "content": "working"},
            {"role": "user", "content": "keep going"},
            {"role": "assistant", "content": "⚠️ error: previous turn was interrupted "
                                              "by a service restart — the harness "
                                              "resumes it automatically when it can"},
        ],
    }


# --- the state the live incident left behind: no inflight record, no checkpoint ---
for p in (I.RESUMED, I.STOP_MARK):
    try:
        os.remove(p)
    except OSError:
        pass
I.clear()
with open(os.path.join(P.SESSIONS_DIR, "s-orphan.json"), "w", encoding="utf-8") as fh:
    import json
    json.dump(_orphan_sess(), fh)

calls = []
rep = I.recover(60, 10,
                load=lambda sid: _orphan_sess() if sid == "s-orphan" else None,
                active=lambda sid: False,
                deliver=lambda sid, text: calls.append((sid, text)) or {"ok": True},
                clear_after=False)
check("A1 a session stamped interrupted IS resumed even with no inflight record",
      "s-orphan" in (rep.get("resumed") or []), rep)
check("A2 the continuation carries the resume marker",
      len(calls) == 1 and calls[0][0] == "s-orphan"
      and I.is_resume_text(calls[0][1]), calls)

# --- the stamp is cleared once the continuation is delivered (no re-delivery) ---
try:
    with open(os.path.join(P.SESSIONS_DIR, "s-orphan.json"), encoding="utf-8") as fh:
        _now = json.load(fh)
    check("B2 the saved session no longer carries the interrupted stamp",
          not _now.get("interrupted"), _now.get("interrupted"))
except Exception as e:  # noqa: BLE001
    check("B2 the saved session no longer carries the interrupted stamp", False, e)

# --- a session that was NOT stamped is never touched ---
calls.clear()
rep2 = I.recover(60, 10,
                 load=lambda sid: ({"id": sid, "messages": [{"role": "user", "content": "hi"}]}
                                   if sid == "s-quiet" else None),
                 active=lambda sid: False,
                 deliver=lambda sid, text: calls.append((sid, text)) or {"ok": True},
                 clear_after=False)
check("C1 a healthy session is not resumed", rep2.get("resumed") == [] and not calls, rep2)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
