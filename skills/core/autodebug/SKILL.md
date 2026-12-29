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

Unexpected/misleading tool error; ≥2 retries same op; timeout; harness message/event wrong/missing/contradictory; output vs checkable facts inconsistent; grossly disproportionate time; harness-forced workaround; silent failure; permission/env surprise; OWN repeated mistake.

NOT: task-code bug (that IS work), user error, expected failure, one-off typo.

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
status: open
occurrences: 1
repeat_of: <closed id — ONLY if closed before>
---
# <symptom, one line>
## Symptom
<what happened, 1-3 lines>
## Evidence
<command + verbatim error, short — never whole log>
## Impact
<time lost / wrong result / risk>
## Suspected cause
<one line, marked suspicion>
## Fix direction
<one line>
```

## Hygiene

Silent, brief, at discovery/turn end; NOT in reply unless it changes outcome; never interrupt; no approval. `fs.write`/`fs.edit` directly.

## Fix protocol — whoever fixes, anywhere, closes

After fixing AND verifying (test/live proof, not just commit): `status: fixed`, add `fixed_at`, `fixed_by`, `fix_evidence` (sha/pin/live proof), RENAME appending `--FIXED-<YYYYMMDD>`. Not real/superseded → `status: obsolete`+reason, rename `--OBSOLETE-<YYYYMMDD>`. NEVER delete fixed/obsolete; NEVER leave `status: open` on resolved.

<!-- always-end -->

### Fix incomplete without permanent guard (error → pin)

`--FIXED-` rename requires ONE of: `pin: <pin id or test/check path>` (RED without fix, GREEN with) or `pin_exempt: <concrete reason>` (only when pin genuinely cannot exist — pure prompt wording, one-off env fault; "no time" is NOT concrete). No guard = repair, not correction; when in doubt write pin.

### Fix not admitted without falsifiable prediction (AHE gate)

Every fix closed on/after 2026-12-25 ALSO carries: `prediction_fixes: <entry id>; ...` (expected to STAY gone) and/or `prediction_risks: <entry id>; ...` (expected NOT to open/cause), or `prediction_exempt: <reason>`. `forge.py autodebug --strict` refuses while post-gate `--FIXED` carries none (pre-gate grandfathered). Next round judges from register: repeat refutes, quiet round verifies → `prediction_outcome: verified|refuted`; fixer's claim never counts. `improve.decide` bound same: no approval without `experiment.prediction`.

## Triage — janitor session

Unread register = dead register. DEDICATED recurring **janitor** (agent `Janitor (autofix)`, routine `autodebug-janitor`, daily 04:00):

1. Read via `python3 forge.py autodebug` — OPEN queue ordered, REPEATS, `--FIXED` without guard, per-turn `usd`. No benchmark needed for cost.
2. Group duplicates/correlated (same root = one fix; others obsolete-by-dedup → survivor).
3. Prioritise severity×occurrences; REPEAT before same-score stranger.
4. Fix ONE at a time via `gitevolve` (worktree, test inside, merge, restart if SELF). Verifier ≠ author where possible (fresh session/pin).
5. Close via fix protocol (pin/pin_exempt REQUIRED) / obsolete. Round not closed until `python3 forge.py autodebug --strict` passes (exits 1 while any `--FIXED` lacks `pin:`/`pin_exempt:`; prose mention ≠ machine-readable `pin:` guard).
6. ONE concise report: fixed (with pins), still open+WHY, how many CAME BACK. FAILURES separated from INEFFICIENCIES (`open by category` counts `effectiveness`/`timing`). No open entries → no report (silence = healthy).

CAP/round: ≤3 entries or ~30 min. Janitor fixes ONLY register entries.

**Loop improves only what it MEASURES.** `forge.py autodebug` prints daily opened/closed/repeats, trend `not-enough-data` below `TREND_MIN_DAYS`. Same class third time ≠ fix: name shared root, fix THAT class.

## Reading

Starting harness work? Run `python3 forge.py autodebug` (or glance OPEN filenames); if one concerns your surface read it. Fix on spot if possible, close via protocol.
