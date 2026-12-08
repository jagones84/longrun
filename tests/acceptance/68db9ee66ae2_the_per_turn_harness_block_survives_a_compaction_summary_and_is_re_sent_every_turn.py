#!/usr/bin/env python3
"""68db9ee66ae2 — the per-turn harness block survives a compaction summary.

WHY (measured 2026-12-08, session `architect`, 279 messages, compacted minutes
before). `agent.user_turn_context` carries the MEMORY INDEX and `state_block`
(the standing rules + the LIVE task list + the harness-state line) on every user
turn, so they survive compaction and a resumed run can cite them (v657).

The dedup that saves ~1.7k tokens/turn used to test each block against ONE
string built from the WHOLE history. `state_block` is REBUILT each turn and
embeds VOLATILE data, and a compaction summarizes the old user turns into a
synthetic message that quotes large parts of that block — so the substring test
answered "already present" for the WHOLE block and DROPPED it. Measured: the
first user turn after a compact carried neither the standing rules nor the task
list (user_turn_context 2568 chars, containing neither marker, while state_block
itself was 12528 chars). After the fix the same call returns 15098 chars
carrying both.

Contract (structural, on the real source — no model call, no live session):
  A the whole-history blob comparison is GONE
  B the comparison is against the PREVIOUS USER TURN only
  C `state_block` is still one of the parts and the dedup still exists (the
    ~1.7k-token saving for the stable memory index is not reverted)
  D the reason is recorded next to the code

Run: python3 tests/acceptance/68db9ee66ae2_the_per_turn_harness_block_survives_a_compaction_summary_and_is_re_sent_every_turn.py
"""
import io
import os
import re
import sys
import tokenize

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENT = os.path.join(REPO, "src", "longrun", "agent", "agent.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


with open(AGENT, encoding="utf-8") as _f:
    SRC = _f.read()

# The function under test, sliced out so the assertions cannot read another
# function's dedup.
_start = SRC.find("def user_turn_context(")
_end = SRC.find("\ndef assemble_turn(", _start)
FUNC = SRC[_start:_end] if _start != -1 and _end != -1 else ""


# The assertions must read CODE, not prose: the fix carries a comment that QUOTES
# the old filter to explain why it was wrong, so a plain text search would report
# removed code as still present. Comments are stripped with the real tokenizer —
# no regex guessing about strings versus comments.
def _code_only(src):
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
                            tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING):
                continue
            out.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        return src
    return " ".join(out)


RAW = _code_only(FUNC)
# A whitespace-insensitive view, so formatting inside the expression cannot make
# a correct check fail.
CODE = re.sub(r"\s+", "", RAW) if RAW else ""

# ---- A. the whole-history blob comparison is gone --------------------------
check("A1 user_turn_context was located", bool(FUNC), (_start, _end))
check("A2 the history-blob filter is GONE (no `p not in _blob`)",
      "pnotin_blob" not in CODE)
check("A3 no `_blob` is built from the whole history any more",
      "_blob" not in CODE)
check("A4 the old whole-history join is absent",
      "forminhistory" not in CODE)

# ---- B. it compares against the PREVIOUS USER TURN -------------------------
check("B1 a previous-user variable exists", "_prev_user" in CODE)
check("B2 the history is walked in REVERSE to find the last user turn",
      "reversed(history" in CODE)
check("B3 the block is filtered against that previous turn",
      "pnotin_prev_user" in CODE)
check("B4 the previous turn is taken only when role == 'user'",
      bool(re.search(r'get\(["\']role["\']\)==["\']user["\']', CODE)))

# ---- C. the block and the saving are both still there ----------------------
check("C1 state_block is still one of the parts",
      "state_block(session_id=session_id)" in CODE)
check("C2 the dedup still filters (the saving is not reverted)",
      "parts=[pforpinpartsif" in CODE)
check("C3 the failure path still cannot drop a block",
      "never drop a block on a bad history" in FUNC)

# ---- D. the reason is recorded next to the code ----------------------------
check("D1 the comment names the compaction mechanism",
      "compaction" in FUNC.lower() and "state_block" in FUNC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
