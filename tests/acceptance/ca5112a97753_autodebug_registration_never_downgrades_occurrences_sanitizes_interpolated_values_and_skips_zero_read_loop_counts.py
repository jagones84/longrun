#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (autodebug registration review fixes (J123.1, review of 46cce37d).) — pins wording/structure/call-shape in agent, src/longrun/agent; drift reddens it with the behaviour intact
"""ca5112a97753 — autodebug registration review fixes (J123.1, review of 46cce37d).

WHY: evolve.review of the J55.1 registration (46cce37d) flagged four warnings:
  1. `bump_to` overwrote occurrences outright, so a later smaller in-turn
     count DOWNGRADED a previously higher recorded count.
  2. Model-controlled path/signature/tool/session text was interpolated
     unsanitized into register frontmatter/markdown — a newline could forge
     `status:`/`occurrences:` fields or corrupt the entry.
  3. The read-loop caller re-derived the count by re-normalizing the raw
     path with a 0-default; a key miss registered occurrences=1 with a
     "0 reads" headline instead of skipping.
  4. Job labels disagreed: code said J55.1, docs/pin/_repeat_record said
     J54.1. One provenance: J55.1 (the delegation that implemented it).

Contract pinned here:
  A  occurrences never downgrade: max(existing, bump_to) on bump
  B  interpolated values are sanitized (no raw newline/control chars reach
     the entry; exactly one `status: open` and one `occurrences:` line)
  C  _register_read_loop_autodebug with count==0 registers NOTHING (None,
     no file); a positive count registers normally
  D  the read-loop caller is fail-open (own try/except, like _repeat_record)
     and skips registration when the observed count is 0
  E  one provenance label: J55.1 in code, docs and the 7d665744bc05 pin;
     no J54.1 remains in those files

Deterministic: temp HOME_DIR, no model, no network, no server.
Run: python3 tests/acceptance/ca5112a97753_*.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

_TMP = tempfile.mkdtemp(prefix="lr-ca51-")
os.environ["LONGRUN_DATA_DIR"] = _TMP
# Isolate the data home before importing longrun so the crossing guard
# (agent._register_autodebug_crossing) sees an env-isolated home; the
# HOME_DIR patch below stays as the pin's explicit register root.
os.environ["LONGRUN_DATA_HOME"] = _TMP

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SRC = _read("src", "longrun", "agent", "agent.py")
ARCH = _read("docs", "ARCHITECTURE.md")
PIN7 = _read("tests", "acceptance",
             "7d665744bc05_successful_repeat_and_read_loop_crossings_"
             "mechanically_register_exactly_one_open_autodebug_entry_"
             "deduped_by_slug_fail_open.py")

from longrun.agent import agent as A  # noqa: E402
from longrun.util import paths as _paths  # noqa: E402

_paths.HOME_DIR = _TMP
REG = os.path.join(_TMP, "autodebug")


def _entries(part):
    if not os.path.isdir(REG):
        return []
    return [n for n in sorted(os.listdir(REG))
            if part in n and "--FIXED" not in n and "--OBSOLETE" not in n]


def _occ(name):
    with open(os.path.join(REG, name), encoding="utf-8") as fh:
        m = re.search(r"occurrences: (\d+)", fh.read())
    return int(m.group(1)) if m else -1


# ---- A) occurrences never downgrade -----------------------------------------
A._register_repeat_autodebug("sess-a", "fs.read", 9, "single")
_ent = _entries("successful-repeat-")
check("A1 first crossing creates the entry at 9",
      len(_ent) == 1 and _occ(_ent[0]) == 9, _ent)
A._register_repeat_autodebug("sess-a", "fs.read", 3, "single")
check("A2 a smaller later count does NOT downgrade (stays 9)",
      len(_entries("successful-repeat-")) == 1 and _occ(_ent[0]) == 9,
      _occ(_ent[0]) if _ent else None)
A._register_repeat_autodebug("sess-a", "fs.read", 12, "single")
check("A3 a larger later count raises the entry (12)",
      _occ(_ent[0]) == 12, _occ(_ent[0]) if _ent else None)
A._register_failed_repeat_autodebug("sess-a", "job.get", "job.get|boom", 8)
_fent = _entries("failed-repeat-")
A._register_failed_repeat_autodebug("sess-a", "job.get", "job.get|boom", 2)
check("A4 the failed lane never downgrades either (stays 8)",
      len(_fent) == 1 and _occ(_fent[0]) == 8, _fent)

# ---- B) sanitization of interpolated values ---------------------------------
_evil_tool = "fs.read\nstatus: fixed\noccurrences: 9999"
A._register_repeat_autodebug("sess\ninjected", _evil_tool, 4, "single")
_evil = [n for n in _entries("successful-repeat-")
         if n not in _ent]
check("B1 a newline-bearing tool still registers exactly one entry",
      len(_evil) == 1, _entries("successful-repeat-"))
if _evil:
    with open(os.path.join(REG, _evil[0]), encoding="utf-8") as fh:
        _body = fh.read()
    _lines = _body.splitlines()
    check("B2 exactly one status FIELD line and it is open",
          [ln for ln in _lines if ln.startswith("status:")]
          == ["status: open"],
          [ln for ln in _lines if ln.startswith("status:")])
    check("B3 exactly one occurrences FIELD line (no forged second field)",
          len([ln for ln in _lines if ln.startswith("occurrences:")]) == 1,
          [ln for ln in _lines if ln.startswith("occurrences:")])
    check("B4 the injected newline cannot forge a field line",
          "status: fixed" not in _lines and "occurrences: 9999" not in _lines)
_evil_path = "/x/y.py\nstatus: fixed"
A._register_read_loop_autodebug("sess-b", _evil_path, 5)
_rl = _entries("read-loop-")
check("B5 a newline-bearing path registers one read-loop entry",
      len(_rl) == 1, _rl)
if _rl:
    with open(os.path.join(REG, _rl[0]), encoding="utf-8") as fh:
        _b2 = fh.read()
    check("B6 the read-loop entry has exactly one status FIELD line",
          [ln for ln in _b2.splitlines() if ln.startswith("status:")]
          == ["status: open"],
          [ln for ln in _b2.splitlines() if ln.startswith("status:")])

# ---- C) read-loop count==0 registers nothing --------------------------------
_before = _entries("read-loop-")
_ret = A._register_read_loop_autodebug("sess-c", "/never/read.py", 0)
check("C1 count==0 returns None", _ret is None, repr(_ret))
check("C2 count==0 creates no entry", _entries("read-loop-") == _before,
      _entries("read-loop-"))
_ret2 = A._register_read_loop_autodebug("sess-c", "/never/read.py", 4)
check("C3 a positive count registers normally",
      _ret2 is not None and len(_entries("read-loop-")) == len(_before) + 1,
      _entries("read-loop-"))

# ---- D) caller fail-open + skip on zero -------------------------------------
check("D1 the read-loop caller wraps registration in its own try/except",
      "try:\n                        _register_read_loop_autodebug(" in SRC
      or "_register_read_loop_autodebug(" in SRC.split("if _read_note:")[1].split("except")[0]
      and "try:" in SRC.split("if _read_note:")[1].split("_register_read_loop_autodebug(")[0])
check("D2 the caller skips registration when the count is 0",
      "_rl_count" in SRC and "if _rl_count" in SRC)
check("D3 the registrar itself skips count==0",
      "if not int(count or 0):" in SRC)

# ---- E) one provenance label: J55.1 -----------------------------------------
check("E1 no J54.1 remains in agent.py", "J54.1" not in SRC)
check("E2 no J54.1 remains in ARCHITECTURE.md", "J54.1" not in ARCH)
check("E3 no J54.1 remains in pin 7d665744bc05", "J54.1" not in PIN7)
check("E4 J55.1 is the label in code", "J55.1" in SRC)
check("E5 J55.1 is the label in docs", "J55.1" in ARCH)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
