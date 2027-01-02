#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the compaction summary carries a recovery pointer) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""852dd93f8562 — the compaction summary carries a recovery pointer

WHY (converged with longrun's critique, 2026-12-15): after a compaction the
summary is all the continuation reads. The folded detail survives verbatim in
the append-only history log (`<sid>.log`, memory/stores.py round 163) and is
reachable through the EXISTING `context` tool (`action=grep` / `action=count`,
tools.py `_context_recall`, registry guidance for `context.grep`/`context.count`)
— but nothing in the summary said where to look, and message indices are
useless as a pointer because compaction itself shifts them (the tail is
re-anchored in compact_session). `chapters` read gives only a digest.

Contract (minimal, no new tool): compact_session computes a pointer from the
log itself — line range + entry timestamp range, both stable because the log
is append-only — stores it on the compaction stats as `recovery_pointer`,
and appends exactly two pointer lines to the summary block the continuation
reads, naming the existing context grep/count actions. No log (or an empty
one) means no pointer and no lines: a pointer to nothing is a lie.

Run: python3 tests/acceptance/852dd93f8562_compaction_summary_carries_a_recovery_pointer_to_the_history_log_line_and_ts_range_recoverable_with_context_grep_and_count.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import httpapi  # noqa: E402
from longrun.memory import stores  # noqa: E402

TMP = tempfile.mkdtemp(prefix="lr-recovery-pointer-")
stores.SESSIONS_DIR = TMP

SID = "pointersid1"
_LOG = (
    "=== 2026-12-01T10:00:00Z|user|message|pointersid1 ===\n"
    "first folded question about the frobnicate valve\n\n"
    "=== 2026-12-01T10:05:00Z|assistant|message|pointersid1 ===\n"
    "the frobnicate valve is set to 42\n\n"
    "=== 2026-12-01T10:09:00Z|user|message|pointersid1 ===\n"
    "kept tail message\n\n"
)
with open(os.path.join(TMP, SID + ".log"), "w", encoding="utf-8") as f:
    f.write(_LOG)
_NLINES = len(_LOG.splitlines())

_MSGS = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
         {"role": "user", "content": "c"}, {"role": "assistant", "content": "d"},
         {"role": "user", "content": "e"}]
_ptr = httpapi._recovery_pointer(SID, _MSGS, 2)
check("P1 pointer names the session log and its full line range",
      _ptr and _ptr["session"] == SID and _ptr["lines"] == [1, _NLINES]
      and _ptr["log"].endswith(SID + ".log"), _ptr)
check("P2 pointer carries the entry ts range (indices shift, ts/lines do not)",
      _ptr and _ptr["ts_first"] == "2026-12-01T10:00:00Z"
      and _ptr["ts_last"] == "2026-12-01T10:09:00Z" and _ptr["entries"] == 3, _ptr)
check("P3 folded count = messages - kept", _ptr and _ptr["folded_messages"] == 3, _ptr)
check("P4 no log -> no pointer (never a pointer to nothing)",
      httpapi._recovery_pointer("nosuchsid9", _MSGS, 2) is None)

# The two lines land in the summary block the continuation reads.
_out = [{"role": "system", "content": "[summary] the story so far"},
        {"role": "user", "content": "kept tail message"}]
_n = httpapi._append_recovery_pointer(_out, _ptr)
_lines = _out[0]["content"].splitlines()
check("L1 exactly two pointer lines are appended to the summary block",
      _n == 2 and len(_lines) == 3, _out[0]["content"])
check("L2 line 1 names the folded count, the line range and the ts range",
      "3 folded message(s)" in _lines[1] and ("lines 1-%d" % _NLINES) in _lines[1]
      and "2026-12-01T10:00:00Z" in _lines[1] and "2026-12-01T10:09:00Z" in _lines[1],
      _lines[1] if len(_lines) > 1 else "")
check("L3 line 2 names the EXISTING context grep/count actions (no new tool)",
      "context" in _lines[2] and "action=grep" in _lines[2] and "action=count" in _lines[2],
      _lines[2] if len(_lines) > 2 else "")
check("L4 a None pointer appends nothing",
      httpapi._append_recovery_pointer(_out, None) == 0 and len(_out[0]["content"].splitlines()) == 3)

# Wiring: compact_session produces the pointer and the lines; the read path
# the lines name really is the registered context grep/count.
_API = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"), encoding="utf-8").read()
_REG = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"), encoding="utf-8").read()
check("W1 compact_session computes, stores and appends the pointer",
      '_recovery_pointer(session, messages,' in _API
      and 'stats["recovery_pointer"]' in _API
      and "_append_recovery_pointer(msgs," in _API, "")
check("W2 the named read path exists in the context namespace",
      '"context.grep"' in _REG and '"context.count"' in _REG, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
