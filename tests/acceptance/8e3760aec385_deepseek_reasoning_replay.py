#!/usr/bin/env python3
"""8e3760aec385 — DeepSeek thinking mode: replay `reasoning_content` on assistant turns.

Live report 2026-12-04 (session `5033e643711a`):

    ⚠ Model fallback — deepseek:deepseek-flash did not answer (HTTPError 400 fatal —
      The `reasoning_content` in the thinking mode must be passed back to the API.)

Root cause, measured against the live endpoint (`.agent/trash/ds_reasoning_probe*.py`):
the SAME two-turn history is 200 with no `tools` in the body and 400 as soon as the
request carries the native `tools` schemas (shipped 2026-12-02). DeepSeek's thinking
mode then requires EVERY assistant turn in the replayed history to carry
`reasoning_content`; Longrun's `completion_body` rebuilt each message as
{role, content, name} and dropped it, so every tool-capable turn failed and the
harness paid a provider fallback. Replaying the stored chain of thought (`reasoning`),
or "" when the turn never kept one, answers 200 again.

  A  direct ref    — `deepseek:deepseek-flash` / bare `deepseek-flash` replay the field
  B  verbatim      — the stored `reasoning` is passed back UNMODIFIED, never summarised
  C  missing       — a turn with no stored reasoning gets "" (accepted; measured 200)
  D  scope         — OpenRouter-hosted deepseek and any other model gain NOTHING
  E  roles         — user/system turns never gain the field
  F  unchanged     — a model with no provider hit keeps the old body byte-for-byte

Deterministic, NO network. `LONGRUN_CONFIG_DIR` points at the TRACKED `config/`, so
provider resolution is the production one.
Run: python3 tests/acceptance/8e3760aec385_deepseek_reasoning_replay.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1520-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(REPO, "config")
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import rllm  # noqa: E402

TOOLS = [{"type": "function",
          "function": {"name": "fs__read", "description": "Read a file",
                       "parameters": {"type": "object",
                                      "properties": {"path": {"type": "string"}},
                                      "required": ["path"]}}}]

HIST = [
    {"role": "system", "content": "you are a harness"},
    {"role": "user", "content": "read it"},
    {"role": "assistant", "content": "thinking...", "reasoning": "the user wants the file"},
    {"role": "user", "content": "Observation for tool fs.read:\nhello"},
    {"role": "assistant", "content": "done"},
]

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def body(model, msgs=HIST, tools=TOOLS):
    return rllm.completion_body(model, msgs, False, tools=tools)


# ---- A. the direct provider replays the field --------------------------------
for ref in ("deepseek:deepseek-flash", "deepseek-flash", "deepseek-chat"):
    b = body(ref)
    asst = [m for m in b["messages"] if m["role"] == "assistant"]
    check("A1 %s: every assistant turn carries reasoning_content" % ref,
          len(asst) == 2 and all("reasoning_content" in m for m in asst), asst)
    check("A2 %s: the model call is still tool-capable" % ref,
          b.get("tools") and b.get("tool_choice") == "auto")

# ---- B. stored chain of thought is replayed VERBATIM -------------------------
_b = body("deepseek:deepseek-flash")
_asst = [m for m in _b["messages"] if m["role"] == "assistant"]
check("B1 the stored `reasoning` is passed back unmodified",
      _asst[0].get("reasoning_content") == "the user wants the file", _asst[0])

# ---- C. a turn with no stored reasoning gets an EMPTY string ----------------
check("C1 a reasonless assistant turn gets reasoning_content == ''",
      _asst[1].get("reasoning_content") == "", _asst[1])

# ---- D. the scope is the DIRECT provider, nothing else ----------------------
for ref in ("openrouter:deepseek/deepseek-v4.1-flash",
            "deepseek/deepseek-v4.1-flash",
            "openrouter:z-ai/glm-5.3-flash",
            "z-ai/glm-5.3-flash",
            "nex-n25-mini-uncensored-q8"):
    b = body(ref)
    leaked = [m for m in b["messages"] if "reasoning_content" in m]
    check("D1 %s: no reasoning_content injected" % ref, not leaked, leaked)

# ---- E. only assistant turns -------------------------------------------------
_b = body("deepseek:deepseek-flash")
bad = [m["role"] for m in _b["messages"]
       if m["role"] != "assistant" and "reasoning_content" in m]
check("E1 user/system turns never gain the field", not bad, bad)

# ---- F. an unknown model keeps the exact old body ---------------------------
_unknown = rllm.completion_body("no-such-model", HIST, False, tools=TOOLS)
check("F1 an unresolvable model id is untouched",
      json.dumps(_unknown["messages"], sort_keys=True)
      == json.dumps([{"role": m["role"], "content": m.get("content", "")}
                     for m in HIST], sort_keys=True), _unknown["messages"])
check("F2 the helper is false without a provider hit",
      rllm._replays_reasoning_content("no-such-model") is False)

# ---- G. the live failure shape: tools + a plain history ---------------------
_plain = [{"role": "user", "content": "Reply with the single word: pong"},
          {"role": "assistant", "content": "pong"}]
_b = body("deepseek:deepseek-flash", msgs=_plain)
check("G1 the exact 400 shape now carries the field on the assistant turn",
      all("reasoning_content" in m for m in _b["messages"] if m["role"] == "assistant"),
      _b["messages"])

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
