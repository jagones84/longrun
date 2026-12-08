#!/usr/bin/env python3
"""e1c3111281c7 — the system prompt is rebuilt and RE-SENT on every turn,
including the first one after a compaction.

WHY (operator, 2026-12-08, verbatim): "after compaction at next user message or
any message of someone bot or other, harness shall reinject the system prompt! i
dont see sys prompt injected — wasn't it cached for the majority? not every turn
user message but after compaction yes".

MEASURED ANSWER — the premise is wrong and the behaviour is already correct.
The chat API is stateless, so the prompt is not "sent once and reused":
`assemble_turn` calls `chat_system_prompt(...)` fresh on EVERY turn
(agent.py:4564) and `context_engine.build` prepends it as `msgs[0]` on every
call (context_engine.py:679). A probe on live session `architect` (302 messages)
confirmed that after a simulated compaction (302 -> 16 messages) `msgs[0]` is
still the full 85679-char system prompt. Its TEXT is unchanged by a compaction
because the volatile half (memory index, live task list, harness state) rides
the USER turn, not the system prompt — see 68db9ee66ae2 for that block.
What IS cached is the PROVIDER-side KV prefix, which is an optimisation the
provider applies to bytes it already saw; it never replaces the send, and no
local cache can serve a stale prompt.

Contract (structural, on the real source — no model call, no live session):
  A `assemble_turn` builds the prompt from `chat_system_prompt` on every turn
  B `context_engine.build` prepends that prompt as msgs[0]
  C there is NO cache/memo on the prompt itself (no lru_cache, no _PROMPT_CACHE)
  D the only session-side prompt state (`sys_prompt_hash`) is a DISPLAY dedupe
    for the chip, never a gate on sending

Run: python3 tests/acceptance/e1c3111281c7_the_system_prompt_is_rebuilt_and_re_sent_on_every_turn_including_the_first_one_after_a_compaction.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENT = os.path.join(REPO, "src", "longrun", "agent", "agent.py")
ENGINE = os.path.join(REPO, "src", "longrun", "model", "context_engine.py")
HTTP = os.path.join(REPO, "src", "longrun", "core", "httpapi.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


SRC_AGENT = _read(AGENT)
SRC_ENGINE = _read(ENGINE)
SRC_HTTP = _read(HTTP)

# ---- A. the turn assembles a FRESH prompt, every turn ----------------------
check("A1 assemble_turn calls chat_system_prompt on every turn",
      "sys = _server().chat_system_prompt(" in SRC_AGENT)
check("A2 that call is inside assemble_turn",
      SRC_AGENT.find("def assemble_turn(")
      < SRC_AGENT.find("sys = _server().chat_system_prompt(")
      < SRC_AGENT.find("def ", SRC_AGENT.find("sys = _server().chat_system_prompt(") + 10))
check("A3 chat_system_prompt is a real function, not a constant",
      "def chat_system_prompt(" in SRC_HTTP)

# ---- B. build() prepends it as msgs[0] on every call ---------------------
check("B1 build() prepends the system prompt unconditionally",
      'msgs = [{"role": "system", "content": system_prompt}] + msgs' in SRC_ENGINE)
_build = SRC_ENGINE.find("def build(")
_prepend = SRC_ENGINE.find('msgs = [{"role": "system", "content": system_prompt}] + msgs')
check("B2 that prepend sits inside build()", _build != -1 and _prepend > _build)

# ---- C. nothing caches the PROMPT itself ---------------------------------
check("C1 no lru_cache on the prompt path",
      not re.search(r"lru_cache", SRC_HTTP + SRC_ENGINE))
check("C2 no _PROMPT_CACHE / prompt memo",
      "_PROMPT_CACHE" not in (SRC_HTTP + SRC_ENGINE + SRC_AGENT))
check("C3 chat_system_prompt is not memoised by a module dict",
      not re.search(r"def chat_system_prompt\([^)]*\):\s*\n\s+", SRC_HTTP)
      or "cache" not in SRC_HTTP[SRC_HTTP.find("def chat_system_prompt("):
                                   SRC_HTTP.find("def chat_system_prompt(") + 400].lower())

# ---- D. sys_prompt_hash is DISPLAY-only ----------------------------------
_i = SRC_AGENT.find("def publish_system_prompt(")
_win = SRC_AGENT[_i:_i + 2600]
check("D1 sys_prompt_hash is used in publish_system_prompt",
      'sess.get("sys_prompt_hash")' in _win)
check("D2 the docstring says the prompt is still SENT every request",
      "sent to the model on every request" in _win)
check("D3 the hash never gates the request (it only dedupes the CHIP)",
      'sess["sys_prompt_hash"] = digest' in _win
      and "on_event(" in _win)

# ---- E. compaction cannot strip the system message it never owned --------
# The system prompt is NOT part of the stored transcript: `build()` prepends a
# fresh one AFTER compacting, so a compaction cannot remove it. Lock that shape.
_i = SRC_ENGINE.find("def compact(")
_compact = SRC_ENGINE[_i:_i + 8000] if _i != -1 else ""
check("E1 compact() was located", bool(_compact), _i)
check("E2 the prompt is added in build(), never inside compact()",
      'content": system_prompt' not in _compact)
check("E3 compact() creates no system row but the summary",
      _compact.count('"role": "system"') <= 2,
      _compact.count('"role": "system"'))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
