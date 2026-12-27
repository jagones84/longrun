---
name: preship
description: "Auto-verify before ship: the deterministic pre-ship gate for ANY codebase — diff scope, guardrail, targeted tests, secret scan on the diff, post-restart health, independent review, structured evidence, retry cap. An LLM review alone is NOT a ship gate. Triggers: ship, merge, land, pre-ship, auto-verify, release gate."
origin: longrun
always: false
---

# Preship — auto-verify before ship (general gate, longrun adapter below)

A ship is allowed by EVIDENCE, not by confidence. The gate is deterministic
code the author cannot skip, talk past, or edit away in the same diff; an
LLM review is one input, never the gate itself.

## The sequence (all on the DIFF vs the integration base, not only the build)

1. **Scope** — working tree + diff vs base enumerated; only files the change
   needs. A dirty/unrelated file in the scope blocks until explained.
2. **Guardrail** — the repo's own static gate, CALLED not re-implemented
   (longrun: `bash scripts/check.sh`).
3. **Targeted tests** — pins for the files the diff touches PLUS the repo's
   contract suite. No mapped test = `no oracle`, recorded, never a silent pass.
4. **Secret scan on the diff** — added lines and untracked files, patterns
   from config; allowlists are exact paths and appear in the evidence.
5. **Health after restart** — if runtime code changed, the service must be
   restarted FIRST and its health/diagnostic tool run AFTER, clean
   (longrun: `restart_verify.py` 4/4). A skip while runtime changed blocks.
6. **Independent review** — reviewer ≠ author, of the EXACT shipping head,
   verdict recorded as evidence. Same-session self-review does not count.
7. **Evidence** — one structured record: every step's command, exit code and
   outcome, the review, the attempt count, and `not_exercised` — what was
   NOT proven, stated in the same breath as the green headline.

**Block rule:** any required step red, missing, or skipped = NO ship
(exit 2). Missing is not passed. **Retry cap** (config, default 3): past it
the gate escalates to a human instead of retrying — thrash is not progress.

## General rules this gate encodes (apply to any change, any repo)

- Deterministic gates beat prompts and LLM reviews: if a rule must hold,
  encode it where the agent cannot modify it in the same change.
- Check the diff, not only the build: secrets, scope creep and dropped
  files live in the diff; a green suite on the wrong diff ships the wrong thing.
- Reviewer ≠ author, and the review binds to a head SHA — a review of
  yesterday's diff proves nothing about today's.
- Harmonisation: a dependent (code, pin, spec, consumer) moves in the same
  change or the change is incomplete; declare coverage honestly — a rule
  applied to PART of a surface is partial, and the evidence says which part.
- Abstraction: when a fix teaches a general lesson, the lesson lands in
  this skill / the gate config, not only in the one file that broke.
- Health after ANY modification, not only runtime: step 5 runs the health tool
  when runtime changed; the rule is broader — run the repo's health/diagnostic
  tool after any change + restart, refuse the land while it reports diagnostic
  errors, and prove the change on the REAL surface (a live turn, a rendered
  page), never by tests alone — tests prove code, not the shipped behavior.
- Smart tests: few pins, each locking a measured failure mode
  (RED before the fix, GREEN after), never a pin that restates the code.
- Failures are data with a shape: kind, phase, error type — a bare string
  cannot be isolated, retried, or escalated (see the tool-failure pin).

## Longrun adapter

- Verdict (pure): `src/longrun/harness/checks/preship_gate.py:evaluate`
- Runner: `python3 scripts/preship_gate.py --base <base> --review <review.json> [--evidence-out PATH]`
  (config: `config/preship.yaml`; exit 0 ship, 2 blocked)
- Ship flow: worktree branch → gate on the branch → `evolve.merge` →
  `harness restart` (when runtime changed) → gate AGAIN on the merged tree
  with the health step live → report verdict + `not_exercised` verbatim.
