---
name: livettest
description: "Live-session verification for ANY codebase change: one fresh dedicated session on the real served build, driven from outside, scenarios derived from the diff, visible effect as proof. Pins/battery alone never close a behaviour change. Triggers: live test, verify live, fresh session proof, end-to-end check, behaviour change verification."
origin: longrun
always: false
---

# Livetest — live-session verification (the ONE method, any change)

Pins and the battery prove the code runs. They never prove the BEHAVIOUR
changed as intended on the surface the user actually uses. This skill is the
one home for that proof; other docs and skills point here, never copy it.

## When (mandatory closing gate)

Any behaviour change — code, prompt, tool, UI, model routing, config that
alters runtime behaviour — is NOT closed until a live test passes on the
merged, restarted build. Pure docs/comments changes with no behaviour claim
are exempt; say so in the report instead of running one.

## Shape

- ONE fresh dedicated session named `livetest-<YYYYMMDD-HHMM>`, created for
  this test, never an operator session. Keep it afterwards (never clear it);
  the report names it.
- Driven and graded from OUTSIDE: the session under test never grades
  itself. The driver observes via the real surfaces (API, session peek,
  WebUI) — not the tested session's own claims.
- Scenarios come from the DIFF: one scenario per changed behaviour, plus
  one regression scenario on an untouched neighbour behaviour.
- Deterministic tasks with known markers where the surface allows it, so a
  pass is checkable, not vibes.

## Surface and proof

- Exercise the surface the user actually uses: the real API / WebUI / tool
  call, on the served build, with the exact provider, model and config of
  the live system. A proof on a different provider, model or container
  does not count.
- Proof is a VISIBLE effect: the reply, the state change, the rendered
  result — seen by the driver. Logs alone are not proof; a green pin is
  not proof; the tested session saying "done" is not proof.
- Restart on the merged tree first; diagnostics must read clean before the
  first scenario runs.

## Bounds

- ≤15 min wall-clock for the whole run. If a scenario cannot be driven
  (surface down, credential missing, tool absent), STOP that scenario and
  report the exact blocker — never retry blindly, never mark it passed.
- A stall is a FAIL for that scenario, not a retry: capture the partial
  state and move on.

## Output (mandatory shape)

A table, one row per scenario, never a global "done":

| Scenario | Result | Evidence |
|---|---|---|
| <changed behaviour> | DONE / VERIFIED / REMAINS | <run/session id, marker, timestamp, what was seen> |
| <untouched neighbour, regression> | DONE / VERIFIED / REMAINS | <same> |

DONE = worked and was seen in this run. VERIFIED = live evidence backs it.
REMAINS = skipped, blocked or ambiguous — stated as such, with the blocker.
Open an autodebug entry for every FAIL.

## Specialised protocol

Session/orchestrator changes (session messaging, steering, jobs, scheduler,
`agentcall`) use the specialised S1–S7 protocol in
`docs/TESTING-PLAYBOOK.md` §9 instead of inventing scenarios — this skill
still owns the gate, the bounds and the output table above.
