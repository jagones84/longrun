#!/usr/bin/env python3
"""e78f01f5a372 — peek empty ledger falls back to a model summary shared by chapters list

WHY: `sessions.peek` (and `chapters list`, which shares the ledger render) returned
a fixed 118-char string whenever the ledger had no groups — even for a session that
had chatted for hours. That gives a coordinator NOTHING to judge reuse by. The fix
reuses the EXISTING compaction summarizer (`httpapi._summarize_with_llm`) read-only,
through ONE helper (`tools._ledger_text`) that both doors call.

This pins the four behaviours:
  (a) no ledger AND no messages -> the fixed string, UNCHANGED;
  (b) messages but empty ledger  -> the fallback marker + the stub's summary;
  (c) summarizer raises / returns None -> back to the fixed string;
  (d) BOTH doors produce the fallback (one implementation).

Deterministic: no model, no network. The summarizer is monkeypatched.

Run: python3 tests/acceptance/e78f01f5a372_peek_empty_ledger_falls_back_to_a_model_summary_shared_by_chapters_list.py
"""
import os
import shutil
import sys
import tempfile

_tmpdir = tempfile.mkdtemp(prefix="sf-peekfall-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmpdir, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmpdir, "sessions")
for _d in (os.environ["LONGRUN_DATA_HOME"], os.environ["LONGRUN_SESSIONS_DIR"]):
    os.makedirs(_d, exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []
FIXED = ("THREAD (this session): no groups yet — the session is empty or brand "
         "new. Groups appear as you chat and take on tasks.")


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import httpapi  # noqa: E402
from longrun.memory import stores as ST  # noqa: E402
from longrun.memory import threads as TH  # noqa: E402
from longrun.tools import tools as T  # noqa: E402

# ---- (a) no ledger, no messages -> the fixed string, unchanged -------------
EMPTY = "sess-peekfall-empty"
ST.get_or_create_session(EMPTY)
r = T._sessions({"action": "peek", "session": EMPTY}, EMPTY) or {}
check("A1 no ledger + no messages returns the fixed string",
      r.get("ok") is True and r.get("stdout") == FIXED, repr(r.get("stdout")))

# ---- (b) messages but empty ledger -> marker + stub summary ----------------
# The ledger is rebuilt from the transcript on demand (`_backfill`), so a session
# with messages normally HAS groups. The defect this pins is the REAL empty state:
# a ledger file present, at the current VERSION, with zero groups (e.g. written by
# an older run, or groups capped away) while the transcript is NOT empty. Build it
# directly: a current-schema doc with an empty groups list.
CHATTY = "sess-peekfall-chatty"
s = ST.get_or_create_session(CHATTY)
s["messages"] = [{"role": "user", "content": "build the thing"},
                 {"role": "assistant", "content": "done"}]
ST.save_session(s)
TH.record(s, role="user", text="build the thing")   # seeds the ledger...
# ...then empty it in place WITHOUT touching the transcript: a current-schema doc,
# zero groups. This is the state `has_groups` must detect.
import time as _time
_doc = {"v": 2, "session": CHATTY, "seq": 0, "groups": [],
        "updated": round(_time.time(), 3)}
TH._save(_doc)
check("B0 the chatty session has messages but NO ledger groups",
      len(ST.load_session(CHATTY).get("messages") or []) == 2
      and TH.has_groups(CHATTY) is False, TH.has_groups(CHATTY))

STUB = "STUB MODEL SUMMARY: the session built the thing."
_orig = httpapi._summarize_with_llm
httpapi._summarize_with_llm = lambda msgs, **kw: STUB
try:
    r = T._sessions({"action": "peek", "session": CHATTY}, CHATTY) or {}
finally:
    httpapi._summarize_with_llm = _orig
out = r.get("stdout") or ""
check("B1 empty ledger + messages falls back to the model summary",
      r.get("ok") is True
      and out.startswith("THREAD LEDGER: empty — model summary of the transcript "
                         "instead (read-only, not applied):")
      and STUB in out, repr(out))

# ---- (c) summarizer raises / returns None -> fixed string ------------------
def _boom(msgs, **kw):
    raise RuntimeError("no model")


httpapi._summarize_with_llm = _boom
try:
    r = T._sessions({"action": "peek", "session": CHATTY}, CHATTY) or {}
finally:
    httpapi._summarize_with_llm = _orig
check("C1 a raising summarizer falls back to the fixed string",
      r.get("ok") is True and r.get("stdout") == FIXED, repr(r.get("stdout")))

httpapi._summarize_with_llm = lambda msgs, **kw: None
try:
    r = T._sessions({"action": "peek", "session": CHATTY}, CHATTY) or {}
finally:
    httpapi._summarize_with_llm = _orig
check("C2 a None summarizer falls back to the fixed string",
      r.get("ok") is True and r.get("stdout") == FIXED, repr(r.get("stdout")))

# ---- (d) BOTH doors share the ONE implementation ---------------------------
httpapi._summarize_with_llm = lambda msgs, **kw: STUB
try:
    rp = T._sessions({"action": "peek", "session": CHATTY}, CHATTY) or {}
    rc = T._chapters({"action": "list", "session": CHATTY}, CHATTY) or {}
finally:
    httpapi._summarize_with_llm = _orig
check("D1 sessions.peek produces the fallback", STUB in (rp.get("stdout") or ""),
      repr(rp.get("stdout")))
check("D2 chapters.list produces the SAME fallback (one implementation)",
      STUB in (rc.get("stdout") or ""), repr(rc.get("stdout")))

# ONE helper: both doors must call it, not a copy.
import inspect  # noqa: E402
src = inspect.getsource(T._ledger_text)
check("D3 the fallback lives in ONE helper (_ledger_text)",
      # 2026-12-12: the helper calls the summariser through its PUBLIC seam
      # (`httpapi.summarize_with_llm`), so the check accepts either spelling;
      # the runtime monkeypatch above still proves it is the SAME function.
      "has_groups" in src and "summarize_with_llm" in src, src[:80])

shutil.rmtree(_tmpdir, True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
