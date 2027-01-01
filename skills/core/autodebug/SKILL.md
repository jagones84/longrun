---
name: autodebug
description: "Silently register STRUCTURAL problems hit while working (tool errors, retries, harness contradictions) in ~/.longrun/autodebug/: dedup, fix protocol, error->pin guard, prediction gate, janitor. Triggers: tool error, retry, timeout, contradiction, silent failure, workaround."
origin: longrun
always: true
---

# Autodebug — register structural problems, silently, while you work

Whatever your task, ALSO observe harness+self: an unrecorded structural problem is lost. Register silently in the ONE central register; registering ≠ fixing (fixing closes via protocol).

## Register — ONE place, outside every repo

`~/.longrun/autodebug/` (data home). NOT `<repo>/.longrun/` (in git tree): unique per session/worktree/agent, survives prunes, never committed. One file/problem.

## Triggers

Unexpected/misleading tool error; ≥2 retries same op; timeout; harness message/event wrong/missing/contradictory; output vs checkable facts inconsistent; grossly disproportionate time; harness-forced workaround; silent failure; permission/env surprise; OWN repeated mistake. NOT: task-code bug (that IS work), user error, expected failure, one-off typo.

## Write it — dedup first, ≤30 lines, at discovery or turn end

1. Scan register OPEN+CLOSED (`--FIXED`/`--OBSOLETE`=history) for SAME problem. Already open: do NOT create a duplicate; increment `occurrences`, set `last_seen`, add session. Closed before → REPEAT: new entry, `repeat_of: <id>`, body `REGRESSION of <id>`.
2. Else create `YYYYMMDD-HHMM-<session>-<slug>.md`:

```markdown
---
id: YYYYMMDD-HHMM-<session>-<slug>
found_at: <YYYY-MM-DD HH:MM>
last_seen: <YYYY-MM-DD HH:MM>
session: <id> (<title>)
task_context: <what you were doing, one line>
category: tool|harness|method|effectiveness|timing|retry|message|env|other
severity: low|medium|high
failure_mode: step_repetition|reasoning_action_mismatch|unaware_of_termination|premature_verification|incomplete_verification|incorrect_verification|tool_error|environment|other|unknown
status: open
occurrences: 1
repeat_of: <closed id — ONLY if closed before>
---
# <symptom>
## Symptom / ## Evidence (command + verbatim error, short) / ## Impact / ## Suspected cause (suspicion) / ## Fix direction
```

Hygiene: silent, brief, at discovery/turn end; NOT in the reply unless it changes the outcome; never interrupt; no approval. Write directly with `fs.write`/`fs.edit`.

## Fix protocol — whoever fixes, anywhere, closes

After fixing AND verifying (test/live proof, not just commit): `status: fixed`, add `fixed_at`, `fixed_by`, `fix_evidence`, RENAME appending `--FIXED-<YYYYMMDD>`. Not real/superseded → `status: obsolete`+reason, rename `--OBSOLETE-<YYYYMMDD>`. NEVER delete fixed/obsolete; NEVER leave `status: open` on resolved.

<!-- always-end -->

### Guard — a fix is incomplete without a permanent pin (error → pin)

`--FIXED-` rename requires ONE of `pin: <pin id or test/check path>` (RED without the fix, GREEN with) or `pin_exempt: <concrete reason>` (only where a pin cannot exist; "no time" is NOT concrete). When in doubt write the pin.

**The pin is BEHAVIOURAL (2027-01-01, pin-design mandate).** Error → pin means error → *behavioural* pin: it RUNS the code and asserts outcomes. A pin that freezes text — asserting exact source/prompt/label strings, or membership in a hand-maintained central enumeration — is a documented EXCEPTION only: it carries a `# PIN-LANE: quarantine (text-freeze|enumeration-ratchet) — <reason>` header and lives in the battery's non-blocking lane (it reports; it never gates). Rationale, measured: 15 of 21 reds in run 2027-01-01_030636Z were text/enumeration drift on deliberate merges, behaviour intact. And a pin that legitimately drifts is re-pinned ONLY through `python3 forge.py pins repin <id> --justification "<why>" --accept` (diff shown, justification recorded in the pin header as REPIN-LOG) — never by silently hand-editing its expectations; `forge.py pins audit` flags unrecorded re-pins.

### A fix is NOT admitted without a falsifiable prediction (AHE gate)

A fix closed on/after 2026-12-25 ALSO carries `prediction_fixes: <id>; ...` (expected to STAY gone) and/or `prediction_risks: <id>; ...`, or `prediction_exempt: <reason>`. `forge.py autodebug --strict` refuses a post-gate `--FIXED` with none. The next round judges from the register (repeat refutes, quiet round verifies) → `prediction_outcome: verified|refuted`; the fixer's own claim never counts.

## Triage — the janitor session

Unread register = dead register. DEDICATED recurring **janitor** (agent `Janitor (autofix)`, routine `autodebug-janitor`, daily 04:00):

1. Read via `python3 forge.py autodebug` — OPEN queue ordered, REPEATS, `--FIXED` without guard, per-turn `usd`.
2. Group duplicates/correlated (same root = one fix; others obsolete-by-dedup → survivor).
3. Prioritise severity×occurrences; a REPEAT before a same-score stranger.
4. Fix ONE at a time via `gitevolve` (worktree, test inside, merge, restart if SELF). Verifier ≠ author where possible.
5. Close via the fix protocol; set `failure_mode:` from the FIXED enum (the class key drives graduation). Round not closed until its OWN gate passes, in order: (a) `forge.py autodebug --reverify --run` re-runs the pins of `--FIXED` entries and REOPENS (in place, `reopened_at:`, occurrences bumped) any whose pin FAILED; then (b) `forge.py autodebug --strict` exits 1 while any `--FIXED` lacks `pin:`/`pin_exempt:`, pins a missing test, or records an unverified `prediction_outcome:`. Prose mention ≠ machine-readable `pin:` guard.
6. ONE concise report: fixed (with pins), still open+WHY, how many CAME BACK; FAILURES separated from INEFFICIENCIES. No open entries → no report. A `graduation required` line means a failure CLASS recurred past the threshold (same `failure_mode` + class slug): answer THAT class with a DETERMINISTIC guard/fix and record it in `<register>/graduated.json`.

Cap: NONE — a janitor round fixes EVERY open entry it can, in the same turn (operator, 2026-12-30). Work the queue to exhaustion; the janitor fixes ONLY register entries. A real blocker: say so with the reason and move on.

**The loop improves only what it MEASURES.** `forge.py autodebug` prints daily opened/closed/repeats. Same class third time ≠ fix: name the shared root, fix THAT class.

## Reading

Starting harness work? Run `python3 forge.py autodebug`; if an open entry concerns your surface, fix on the spot if possible, then close via protocol.
