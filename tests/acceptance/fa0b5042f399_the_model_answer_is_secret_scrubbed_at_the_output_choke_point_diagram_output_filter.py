#!/usr/bin/env python3
"""fa0b5042f399 — the model ANSWER is secret-scrubbed at the output choke point.

WHY (operator rule: "secrets ... never in logs or chat"; the diagram's
"Safety Controls › Output filter"): tool OBSERVATIONS were scrubbed
(`_scrub_result_secrets`, called from `execute()`), but the model's own OUTGOING
answer was not. A secret VALUE or a credential URL the model echoed into its
reply therefore reached BOTH the live chat (`chat.final`) and the persisted
transcript. `scrub_text` existed only inside the tool-result walker; `chat_once`
wrote `content` straight to `append_message` / `_emit_final_reply`.

This pin locks the fix: the answer is scrubbed through the SAME one home
(`tools.scrub_text`) BEFORE both writes, so the stored turn and the live echo
carry the redacted text.

Contract:
 A a known secret value in the answer becomes `[redacted-secret]` in the
   PERSISTED assistant message AND in the live `chat.final` echo (same var);
 B a URL userinfo credential in the answer is redacted by pattern (`[redacted]`);
 C a clean answer is untouched (no false positives);
 D `scrub_text` is fail-open (non-str/short pass through) and still drives
   `_scrub_result_secrets` (one home, no second rule).

Deterministic: scripted model + stubbed gate, temp dirs, no network, no model.
Run: python3 tests/acceptance/fa0b5042f399_the_model_answer_is_secret_scrubbed_at_the_output_choke_point_diagram_output_filter.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-fa0b-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
PROBE = "fa0b-super-secret-24680"
os.environ["LONGRUN_TOKEN_FA0B_PROBE"] = PROBE
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.tools import tools as TOOLS  # noqa: E402
from longrun.core import server  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


# ---- the shared primitive ------------------------------------------------
check("A0 the probe secret is collected (name carries TOKEN)",
      PROBE in TOOLS.secret_values())
check("D1 scrub_text is fail-open on non-str / empty",
      TOOLS.scrub_text(None) is None and TOOLS.scrub_text("") == ""
      and TOOLS.scrub_text(123) == 123)
check("D2 scrub_text redacts a secret VALUE",
      PROBE not in TOOLS.scrub_text("token is " + PROBE) and
      "[redacted-secret]" in TOOLS.scrub_text("token is " + PROBE))
check("D3 scrub_text redacts a URL userinfo credential by pattern",
      "[redacted]" in TOOLS.scrub_text("clone https://user:tok999secret@github.com/o/r")
      and "tok999secret" not in TOOLS.scrub_text("clone https://user:tok999secret@github.com/o/r"))
check("D4 the tool-result walker still redacts (one home, no regression)",
      "[redacted-secret]" in TOOLS._scrub_result_secrets(
          {"stdout": "x " + PROBE})["stdout"])


def run_turn(sid, answer_text):
    """Drive one chat turn with a scripted model that answers `answer_text`."""
    events = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        on_delta("answer", answer_text)
        return answer_text, "", model

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = lambda tool, args, **kw: {
        "status": "executed", "observation": "x",
        "result": {"ok": True, "exit_code": 0, "stdout": "x"}}
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "do the thing", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return events


def persisted(sid):
    sess = server.load_session(sid) or {}
    msgs = [m for m in (sess.get("messages") or []) if m.get("role") == "assistant"]
    return (msgs[-1].get("content") if msgs else "") or ""


def final_text(events):
    for k, d in events:
        if k == "chat.final":
            return d.get("text") or ""
    return ""


# ---- A: a secret VALUE echoed into the answer is redacted ------------------
SID_A = "fa0b-A"
evA = run_turn(SID_A, "Here you go: LONGRUN_TOKEN=" + PROBE + " (use it)")
msgA, liveA = persisted(SID_A), final_text(evA)
check("A1 the PERSISTED answer no longer carries the secret value",
      PROBE not in msgA and "[redacted-secret]" in msgA, msgA)
check("A2 the live chat.final echo is the SAME redacted text",
      PROBE not in liveA and "[redacted-secret]" in liveA, liveA)
check("A3 the rest of the sentence survives (no over-redaction)",
      msgA.startswith("Here you go:") and "LONGRUN_TOKEN=" in msgA, msgA)

# ---- B: a credential URL echoed into the answer is redacted by pattern -----
SID_B = "fa0b-B"
evB = run_turn(SID_B, "pull with git clone https://john:ghpDEADBEEF00@github.com/o/r.git")
msgB, liveB = persisted(SID_B), final_text(evB)
check("B1 the URL credential is gone from the persisted answer",
      "ghpDEADBEEF00" not in msgB and "john:ghp" not in msgB, msgB)
check("B2 the redaction keeps the URL readable",
      "https://[redacted]@" in msgB and msgB.endswith("github.com/o/r.git"), msgB)
check("B3 the live echo carries the same redaction", "ghpDEADBEEF00" not in liveB, liveB)

# ---- C: a clean answer is untouched ---------------------------------------
SID_C = "fa0b-C"
CLEAN = "All good - three files changed, nothing sensitive here."
run_turn(SID_C, CLEAN)
msgC = persisted(SID_C)
check("C1 a clean answer passes through unchanged",
      msgC == CLEAN and "[redacted" not in msgC, msgC)

npass = sum(1 for r in RESULTS if r)
print("\n%d/%d checks passed" % (npass, len(RESULTS)))
sys.exit(0 if npass == len(RESULTS) else 1)
