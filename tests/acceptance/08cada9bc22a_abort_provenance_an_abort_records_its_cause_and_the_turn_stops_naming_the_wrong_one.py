#!/usr/bin/env python3
"""08cada9bc22a — an abort records its CAUSE, and the turn stops accusing the human

WHY (operator, 2026-12-12 19:34, after a turn died while he pressed nothing):

    "why his stop? is soem constarint turns or else? i didnt stopeed"

The turn's final line was `⏹ Interrupted by the user.` — and he had NOT pressed
Stop. Measured in the event store: `chat.abort {session: architect, stopped:
{terminal: true, job: 0}}` at 19:33:58, i.e. the scoped branch of
`POST /api/chat/abort`, but nothing anywhere recorded WHO asked, so the agent
loop could only guess and guessed the operator.

The contract pinned here:

  A `push_abort(sid, reason=...)` stores the reason; `abort_reason(sid)` reads it.
  B `push_abort(sid)` with NO reason still aborts (every older caller works) and
    reports an EMPTY reason — unknown must never become an accusation.
  C `clear_abort(sid)` drops the reason WITH the flag: a stale cause would label
    the NEXT turn with an abort that has already ended.
  D the agent loop renders the operator label ONLY for `stop`/`stop_all`/unknown;
    a `client_gone` (or any other named cause) renders its own truthful line.
  E every abort call site passes its reason — a silent call site is how the
    accusation came back.

Offline and deterministic: pure module calls plus source-shape reads.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import steering  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


OPERATOR_LABEL = "\u23f9 Interrupted by the user."

# ---- A. the reason travels with the flag -----------------------------------
SID = "abort-prov-a"
steering.clear_abort(SID)
steering.push_abort(SID, "client_gone")
check("A1 the flag is set", steering.is_aborted(SID) is True)
check("A2 the CAUSE is recorded", steering.abort_reason(SID) == "client_gone",
      steering.abort_reason(SID))
steering.clear_abort(SID)

# ---- B. an older caller (no reason) keeps working, with no invented cause ---
SID = "abort-prov-b"
steering.clear_abort(SID)
_ret = steering.push_abort(SID)
check("B1 push_abort(sid) still aborts (backward compatible)",
      steering.is_aborted(SID) is True and _ret is True)
check("B2 an unknown cause is EMPTY, never a guess",
      steering.abort_reason(SID) == "", steering.abort_reason(SID))
steering.clear_abort(SID)

# ---- C. the reason dies with the flag --------------------------------------
SID = "abort-prov-c"
steering.push_abort(SID, "session_delete")
steering.clear_abort(SID)
check("C1 the flag is gone", steering.is_aborted(SID) is False)
check("C2 the CAUSE is gone too (no stale label for the next turn)",
      steering.abort_reason(SID) == "", steering.abort_reason(SID))

# ---- D. the label names the real cause -------------------------------------
_agent = read("src/longrun/agent/agent.py")
# 2026-12-13 (bughunt): D1 used to be a bare substring, so it PASSED on the
# buggy `steering.abort_reason(sess["id"])` — `agent.py` imports the FUNCTION
# (`from longrun.util.steering import … abort_reason`), it never binds the
# MODULE `steering`, so that call raised NameError on every real abort. The pin
# now also forbids the unimported module prefix, which is what made the bug
# invisible: the substring matched a call that could never run.
check("D1 the abort branch calls the IMPORTED cause reader (not an unbound module)",
      "abort_reason(sess[\"id\"])" in _agent
      and "steering.abort_reason" not in _agent,
      "agent.py must call the imported abort_reason, never `steering.abort_reason`")
check("D2 a disconnected client is named as such, not blamed on the user",
      "the client that opened it disconnected" in _agent)
check("D3 the operator label survives for a REAL stop",
      OPERATOR_LABEL in _agent)
# The label resolver must be the thing the branch calls, and it must map at
# least one non-operator cause — else D1/D2 could pass on a dead helper.
_i = _agent.find("def _abort_label(")
check("D4 the label resolver exists and maps named causes",
      _i >= 0 and "\"client_gone\"" in _agent[_i:_i + 1400], _i)

# ---- E. every call site carries its cause ----------------------------------
_SITES = [
    ("src/longrun/core/httpapi.py", "client_gone"),
    ("src/longrun/core/httpapi.py", "stop_all"),
    ("src/longrun/core/httpapi.py", "stop"),
    ("src/longrun/core/httpapi.py", "session_delete"),
    ("src/longrun/core/telegram/channel.py", "telegram_stop"),
    ("src/longrun/util/delivery.py", "delegate_stop"),
    ("src/longrun/memory/stores.py", "session_clear"),
]
for path, reason in _SITES:
    src = read(path)
    check("E %s passes its reason" % path.rsplit("/", 1)[-1].replace(".py", "") + ":" + reason,
          ('push_abort(%s)' % reason) in src or ('push_abort(%s)' % ('"%s"' % reason)) in src
          or ('"%s")' % reason) in src, reason)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
