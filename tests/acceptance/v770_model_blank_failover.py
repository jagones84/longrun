#!/usr/bin/env python3
"""v770 — a COMPLETELY blank provider reply fails OVER, it does not kill the turn.

Found by monitoring (operator request 2026-11-02): `chat.error` "the model returned
an empty message three times" fired 6× in one day — three turns lost — because
`stream_with_fallback` only walked the model chain on an EXCEPTION. A provider that
answers with nothing at all (no text AND no reasoning) is a defect, not an answer.
The chain is walked for it; the last candidate still returns the blank so the
agent loop keeps its own nudge-then-error path, and a REASONING-ONLY reply is left
alone (it has its own recovery rule).

Deterministic: the router is replaced by a stub (no model, no network).
Run: python3 tests/acceptance/v770_model_blank_failover.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v770-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "ROLES_DIR", "DB",
           "COSTS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    val = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE") and _k != "DB":
        os.makedirs(val, exist_ok=True)
    os.environ["LONGRUN_" + _k] = val
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S               # noqa: E402

results = []


def check(name, cond, detail=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- stub the router: one model per alias, answers from `REPLIES` ----------------
REPLIES = {}
CALLS = []


def stub_stream(messages, alias, on_delta, timeout, usage, guard, cancel,
                no_reasoning=False, max_tokens=None,
                temperature=None, seed=None, tools=None):
    # `temperature`/`seed`/`tools` mirror the real `_router_stream` signature
    # (B-5/v817, native tool calling v1501); without them the stub raised TypeError.
    CALLS.append(alias)
    r = REPLIES.get(alias, ("ok:%s" % alias, ""))
    if isinstance(r, Exception):
        raise r
    return r


S._router_stream = stub_stream
S.routing.model_chain = lambda role: ["m2", "m3"]      # chain: primary, m2, m3
S.routing.order_candidates = lambda c: c


def run(primary):
    CALLS.clear()
    return S.stream_with_fallback([{"role": "user", "content": "hi"}],
                                  primary, "chat", lambda *a: None)


# 1. A blank primary fails over to the next candidate.
REPLIES = {"m1": ("", ""), "m2": ("ANSWER-2", "")}
ans, think, used = run("m1")
check("A1 a blank reply falls over to the next model", used == "m2" and ans == "ANSWER-2",
      "%s/%s" % (used, ans))
check("A2 the primary was tried first", CALLS == ["m1", "m2"], CALLS)

# 2. Blank on EVERY candidate: the last one's blank is returned, no raise.
REPLIES = {"m1": ("", ""), "m2": ("", ""), "m3": ("", "")}
ans, think, used = run("m1")
check("A3 an all-blank chain returns the blank (upstream nudges/errors) ",
      used == "m3" and ans == "" and CALLS == ["m1", "m2", "m3"], "%s/%s" % (used, CALLS))

# 3. A REASONING-ONLY reply is NOT blank: it keeps its own recovery path.
REPLIES = {"m1": ("", "thinking about it"), "m2": ("SHOULD-NOT-RUN", "")}
ans, think, used = run("m1")
check("A4 a reasoning-only reply is NOT failed over",
      used == "m1" and think == "thinking about it" and CALLS == ["m1"], "%s/%s" % (used, CALLS))

# 4. A normal answer is returned untouched.
REPLIES = {"m1": ("hello", "")}
ans, think, used = run("m1")
check("A5 a normal answer is returned as-is", used == "m1" and ans == "hello")

# 5. An exception still fails over (behaviour that existed before).
REPLIES = {"m1": RuntimeError("provider 503"), "m2": ("RECOVERED", "")}
ans, think, used = run("m1")
check("A6 an exception still falls over", used == "m2" and ans == "RECOVERED")

# 6. Whitespace-only is blank.
REPLIES = {"m1": ("   \n ", ""), "m2": ("REAL", "")}
ans, think, used = run("m1")
check("A7 a whitespace-only reply counts as blank", used == "m2" and ans == "REAL")

# --- 2026-12-03: a failover records WHY (the operator's GLM 403 was invisible) ----
EVENTS = []
_orig_publish = S.publish


def _cap_publish(kind, **d):
    EVENTS.append((kind, d))


S.publish = _cap_publish


def _fails():
    return [d for k, d in EVENTS if k == "model.failover"]


def _fallback():
    return [d for k, d in EVENTS if k == "model.fallback"]


# An exception's CLASS lands on `model.failover`, and is carried on the success
# event so a reader of `model.fallback` also learns WHY the primary was skipped.
EVENTS.clear()
REPLIES = {"m1": RuntimeError("boom"), "m2": ("ANSWER-2", "")}
run("m1")
check("A8 model.failover names the failure class",
      _fails() and "RuntimeError" in str(_fails()[0].get("error") or ""), _fails())
check("A9 model.fallback carries the reason it fell over",
      _fallback() and "RuntimeError" in str(_fallback()[0].get("reason") or ""), _fallback())


# An HTTP status is named, so a dead key (the live 403) is diagnosable from the log.
class _HTTPErr(Exception):
    code = 403


EVENTS.clear()
REPLIES = {"m1": _HTTPErr("forbidden"), "m2": ("OK2", "")}
run("m1")
check("A10 an HTTP status + disposition are named (403 fatal)",
      _fails() and "403" in str(_fails()[0].get("error") or "")
      and "fatal" in str(_fails()[0].get("error") or ""), _fails())

# A blank reply names ITSELF as the reason.
EVENTS.clear()
REPLIES = {"m1": ("", ""), "m2": ("OK3", "")}
run("m1")
check("A11 a blank reply records 'empty reply'",
      _fails() and "empty reply" in str(_fails()[0].get("error") or ""), _fails())

# The hook the chat loop uses to fill the in-chat notice gets role/failed/reason.
SEEN = []
REPLIES = {"m1": _HTTPErr("x"), "m2": ("OK4", "")}
ans, think, used = S.stream_with_fallback(
    [{"role": "user", "content": "hi"}], "m1", "chat", lambda *a: None,
    on_failover=lambda role, failed, reason: SEEN.append((role, failed, reason)))
check("A12 the on_failover hook hands over role/failed/reason",
      used == "m2" and SEEN and SEEN[0][0] == "chat" and SEEN[0][1] == "m1"
      and "403" in SEEN[0][2], SEEN)

# A provider BODY carries the actionable message (live: OpenRouter's "Key limit
# exceeded") — it must be named, and a secret echoed in it must be scrubbed.
_SECRET = "sk-or-v1-ZZZZdeadbeefZZZZ0123456789secretvalue"
os.environ["OPENROUTER_API_KEY"] = _SECRET


class _BodyErr(Exception):
    code = 403

    def read(self):
        return ('{"error":{"message":"Key limit exceeded (total limit); key '
                + _SECRET + '"}}').encode()


EVENTS.clear()
REPLIES = {"m1": _BodyErr(), "m2": ("OK5", "")}
run("m1")
check("A13 the provider's own message is named",
      _fails() and "Key limit exceeded" in str(_fails()[0].get("error") or ""), _fails())
check("A14 a secret echoed in the body is scrubbed, the message kept",
      _fails() and _SECRET not in str(_fails()[0].get("error") or "")
      and "[redacted-secret]" in str(_fails()[0].get("error") or "")
      and "Key limit exceeded" in str(_fails()[0].get("error") or ""), _fails())

S.publish = _orig_publish

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
