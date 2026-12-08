#!/usr/bin/env python3
"""912dd4419afe — a batched (SJ) child gets the parent's EMITTER (JAG-662).

Operator (2026-12-08): *"maybe in subagents i cant see your input and their response
… maybe also i cant see whats their doing in chat session"*. A SINGLE subagent shows
its nested activity; a BATCHED one stayed a flat row. Measured cause: the chat loop
called `session_jobs.run(...)` with `hook`/`timeout` only, and `run()` called
`spawn_fn(aim, parent_run_id, max_steps, model, depth, role)` — no `on_event`. So the
child emitted `tool.call`/`agent.thought` on the GLOBAL publish with only
`run=<child>` and no session, and the live transcript DROPS every frame without a
session (`live()` paints only the on-screen session). The receiving end was already
complete: `subagent.spawn(on_event=…)` tags each frame via `_tagged` and the chat's
`_emit` (httpapi.py:710) stamps `session`/`turn_id`.

This locks the WIRE, mechanically: `run()` must hand `spawn_fn` the SAME emitter the
caller passed. Uses the injectable `hook`/`spawn_fn`/`collect_fn` seam the module
documents for testing without a model — no model, no network, fast.

Run: python3 tests/acceptance/912dd4419afe_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import session_jobs as SJ  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


SID = "v_jag662_sess"
SJ.delete(SID)
made = SJ.create(SID, "batched delegation", [{"label": "a", "aim": "do the thing"}])
check("A1 the SJ was created", made.get("ok") is True, str(made))

# The fake emitter the caller passes down — the identity is what matters, not its body.
def fake_emit(kind, **d):        # pragma: no cover - identity is asserted, not called
    return None


seen = []                        # (goal, on_event) per spawn


def _spawn(goal, **kw):
    seen.append((goal, kw.get("on_event")))
    return {"subagent_id": "sb_%d" % len(seen)}


def _collect(sub_id, timeout=None):
    return {"ok": True, "summary": "done:%s" % sub_id}


res = SJ.run(SID, made["job"], spawn_fn=_spawn, collect_fn=_collect,
             cap=1, on_event=fake_emit)

check("B1 the batch ran", res.get("status") == "done", str(res.get("status")))
check("B2 exactly one spawn happened", len(seen) == 1, str(seen))
check("B3 run() FORWARDS the caller's on_event to spawn_fn",
      bool(seen) and seen[0][1] is fake_emit,
      "got %r, expected the caller's emitter %r" % (seen[0][1] if seen else None,
                                                    fake_emit))

# A caller that passes no emitter must not have one invented for it: `spawn`'s own
# fallback (global publish) stays in charge, which is the pre-JAG-662 contract for a
# non-chat caller (a job, a CLI run).
SJ.delete(SID)
made2 = SJ.create(SID, "no emitter", [{"label": "a", "aim": "x"}])
seen2 = []


def _spawn2(goal, **kw):
    seen2.append(kw.get("on_event"))
    return {"subagent_id": "sb2"}


SJ.run(SID, made2["job"], spawn_fn=_spawn2, collect_fn=_collect, cap=1)
check("C1 no emitter passed -> None forwarded (spawn keeps its own fallback)",
      seen2 == [None], str(seen2))

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
