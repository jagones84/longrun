#!/usr/bin/env python3
"""b0dcffe69dbf — the failure-stop closure quotes THIS turn's LAST failure, never a stale one.

Measured on session `telegram` (2026-11-29, operator report): the harness ended a turn
with the closure check

    [harness] Closure check (harness — do not skip): your LAST tool call FAILED —
    [shell.exec] exit=124 ... ERROR: timeout

while the call just before it was a NEUTRAL policy block (a DISABLED tool, 10:15:18Z —
"BLOCKED by the harness policy ... It was NOT executed") and the turn's step-close had
succeeded. The quoted `shell.exec` timeout was ~5.6 minutes (~30 calls) old: the model
was told to re-report a failure it had already disclosed.

Root cause: `_last_failed_err` was armed on ANY failure and NEVER cleared by a later
success OR a neutral gate outcome — only its sibling `_last_failed_hash` was. A policy
block returns `status="blocked"` (a GATE outcome: the tool never ran) and its `ok=False`
keeps `_last_tool_ok` False WITHOUT arming a new error, so the stale text stayed live and
the conjunction `_last_failed_err and not _last_tool_ok` held. Fix: the non-failing
branch of the bookkeeping clears `_last_failed_err` exactly like `_last_failed_hash` (a
success and a neutral block both mean the turn did NOT end right after a failed call).
The durable FTA record (`_open_failures`) is untouched, so an earlier real failure still
surfaces at a done-claim.

Deterministic: scripted model, isolated state, no network, no server.
Run: python3 tests/acceptance/b0dcffe69dbf_failed_call_freshness.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1335-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
for _d in ("cfg", "sessions", "edits", "runs", "data", "graphs", "projects"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry             # noqa: E402

registry._external_tools = lambda: {}          # noqa: E731

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


CLOSURE_MARK = "your LAST tool call FAILED"


def _call(cmd):
    """A well-formed, REGISTERED tool call — an unregistered name is rejected by the
    action validator BEFORE the gate runs, so it never reaches the bookkeeping."""
    return json.dumps({"action": "tool", "tool": "shell.exec", "args": {"command": cmd}})


# A GENUINE failure (stderr present): `_benign_exit` is False, so `_last_failed_err`
# is armed with this text.
FAIL_OBS = ("[shell.exec] exit=124 ok=False backend=terminal sandboxed=False\n"
            "ERROR: timeout — hung child interrupted, shell preserved")


def _genuine():
    return {"status": "executed", "observation": FAIL_OBS,
            "result": {"ok": False, "exit_code": 124, "stdout": "",
                       "stderr": "timeout", "backend": "terminal"}}


def _success():
    return {"status": "executed", "observation": "ok",
            "result": {"ok": True, "exit_code": 0, "stdout": "ok", "backend": "stub"}}


def _blocked():
    # A GATE outcome: the tool never ran. `status="blocked"` => `_gate_only` True and
    # `ok=False` (so `_last_tool_ok` False), but NO new error is armed.
    return {"status": "blocked",
            "observation": ("Action 'shell.exec' BLOCKED by the harness policy: this "
                            "tool is disabled (allowlist). It was NOT executed."),
            "reason": "tool is disabled (allowlist)",
            "result": {"backend": "harness"}}


def _run_turn(sid, gate_results, script):
    """Drive one full turn: a scripted model + a per-CALL gate stub (in order)."""
    state = {"n": 0, "i": 0}

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        r = gate_results[min(state["i"], len(gate_results) - 1)]
        state["i"] += 1
        return r

    events = []
    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""}, "go", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: events.append((kind, d)))
    return [d.get("text") or "" for k, d in events if k == "harness.inject"]


def _closure_fired(sid, gate_results, script):
    inj = _run_turn(sid, gate_results, script)
    return any(CLOSURE_MARK in t for t in inj), inj


DONE = "Il report e' pronto."

# ---- M1: the telegram shape — a real failure, then a NEUTRAL policy block ----------
# OLD code: the block kept `_last_failed_err` armed and `_last_tool_ok` False => the
# closure check fired quoting the ~30-calls-old timeout. NEW: the block clears it.
_fired1, _inj1 = _closure_fired(
    "v1335-block", [_genuine(), _blocked()],
    lambda n: (_call("sleep 999"), _call("date"), DONE)[n] if n < 3 else DONE)
check("M1 a neutral policy block after a real failure does NOT quote the stale failure",
      not _fired1, [t for t in _inj1 if CLOSURE_MARK in t][:1])

# ---- M2: a SUCCESS also clears the remembered failure -----------------------------
# The operator's wording: the closure fired after a successful step-close. A success
# must clear the error exactly like it clears `_last_failed_hash`.
_fired2, _inj2 = _closure_fired(
    "v1335-ok", [_genuine(), _success(), _blocked()],
    lambda n: (_call("sleep 999"), _call("true"), _call("date"), DONE)[n]
    if n < 4 else DONE)
check("M2 a successful call clears the remembered failure (no stale closure later)",
      not _fired2, [t for t in _inj2 if CLOSURE_MARK in t][:1])

# ---- M3: no regression — a failure with NOTHING after it still faces the check -----
_fired3, _inj3 = _closure_fired(
    "v1335-still", [_genuine()],
    lambda n: (_call("sleep 999"), DONE)[n] if n < 2 else DONE)
check("M3 a turn that ends right after a real failure STILL gets the closure check",
      _fired3)
check("M3b the check quotes the REAL last failure (the timeout), not a blank",
      any(CLOSURE_MARK in t and "timeout" in t for t in _inj3),
      [t[:120] for t in _inj3 if CLOSURE_MARK in t][:1])

print("---")
okc = sum(results)
print("\nv1335: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
