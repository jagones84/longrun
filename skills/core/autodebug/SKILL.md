---
name: autodebug
description: "Passive self-improvement: while doing ANY task, silently register STRUCTURAL problems you hit (tool errors, retries, harness contradictions) in the ONE central register outside every repo (~/.longrun/autodebug/): dedup, fix protocol, error->pin guard, AHE prediction gate, the janitor triage session. Triggers: tool error, retry, timeout, harness contradiction, silent failure, workaround, register a problem."
origin: longrun
always: true
---

# Autodebug — register structural problems, silently, while you work

Whatever your task is, you ALSO observe the harness and yourself. A structural problem (in a tool, the harness, your method) that is not written down is lost: the next agent hits it again. Register it in the ONE central register, in silence, without polluting the current session. Registering is not fixing — fixing is a separate act, closed by the protocol below.

## The register — ONE place, outside every repo

`~/.longrun/autodebug/` (the data home). NOT `<repo>/.longrun/` (per-workspace rules/scratch, inside the git tree): the register must be unique for every session, worktree and agent on this machine, survive worktree prunes, and never be committed. One file per problem.

## Triggers — register when you hit

- a tool error that is unexpected or misleading (wrong text, wrong cause);
- ≥2 retries of the same operation; a timeout;
- a harness message/event that is wrong, missing or contradictory;
- tool output inconsistent with the facts you can check;
- time grossly disproportionate to the estimate for the step;
- a workaround made necessary BY the harness (not by the task);
- a silent failure (no error, wrong/absent result); a permission/env surprise;
- your OWN repeated mistake (wrong method chosen twice).

NOT triggers: a bug in the task's own code (that IS the work), a user error, an expected/declared failure, a one-off typo you fix inline.

## Write it — dedup first, ≤30 lines, at discovery or turn end

1. Scan the register for the SAME problem — the OPEN files AND the CLOSED ones (`--FIXED` / `--OBSOLETE` are history). Already open: do NOT create a duplicate; increment `occurrences`, set `last_seen`, add your session id. CLOSED before → a REPEAT: write the new entry, declare `repeat_of: <that id>` and open the body with `REGRESSION of <id>`. A repeat is the proof a fix did not hold.
2. Else create `YYYYMMDD-HHMM-<session>-<short-slug>.md`:

```markdown
---
id: YYYYMMDD-HHMM-<session>-<short-slug>
found_at: <YYYY-MM-DD HH:MM>
last_seen: <YYYY-MM-DD HH:MM>
session: <id> (<title>)
task_context: <what you were doing, one line>
category: tool|harness|method|effectiveness|timing|retry|message|env|other
severity: low|medium|high
failure_mode: step_repetition|reasoning_action_mismatch|unaware_of_termination|premature_verification|incomplete_verification|incorrect_verification|tool_error|environment|other|unknown
status: open
occurrences: 1
repeat_of: <the closed entry's id — ONLY when this problem was closed before>
---
# <symptom, one line>
## Symptom
<what happened, 1-3 lines>
## Evidence
<command + verbatim error, short — never a whole log>
## Impact
<time lost / wrong result / risk>
## Suspected cause
<one line, marked as suspicion>
## Fix direction
<one line>
```

## Session hygiene

Writing the note is a silent side action: brief, at discovery or at turn end. It does NOT go in your reply to the user for the current task (unless the problem changes that task's outcome), it never interrupts the task, and it needs no approval. Use `fs.write`/`fs.edit` on the register path directly.

## Fix protocol — whoever fixes it, anywhere, closes it

After fixing AND verifying (test / live proof, not just a commit): set `status: fixed`, add `fixed_at`, `fixed_by`, and `fix_evidence` (commit sha, pin, live proof), then RENAME the file appending `--FIXED-<YYYYMMDD>`. Not a real problem / superseded → `status: obsolete` + the reason, rename with `--OBSOLETE-<YYYYMMDD>`. NEVER delete fixed/obsolete files; NEVER leave `status: open` on a resolved problem.

<!-- always-end -->

### A fix is NOT complete without a permanent guard (error → pin)

The rename to `--FIXED-` requires the file to ALSO carry ONE of:
- `pin: <pin id or test/check path>` — a regression pin/test that goes RED without the fix and GREEN with it; or
- `pin_exempt: <concrete reason>` — only when a pin genuinely cannot exist (a pure prompt-wording fix, a one-off environment fault). "No time" is NOT a concrete reason.

A fix with no guard is a repair, not a correction: the same problem returns. When in doubt, write the pin.

### A fix is NOT admitted without a falsifiable prediction (AHE gate, 2026-12-25)

Every fix closed on/after 2026-12-25 ALSO carries, in the frontmatter:
- `prediction_fixes: <entry id>; <entry id>` — the problems this fix expects to STAY gone, and/or
- `prediction_risks: <entry id>; ...` — entries it expects NOT to open/cause;
or `prediction_exempt: <concrete reason>`. `forge.py autodebug --strict` refuses the round while a post-gate `--FIXED` entry carries none (fixes closed before the gate day are grandfathered). The NEXT round judges the prediction from the register itself — a repeat refutes it, a later quiet round verifies it — and stamps `prediction_outcome: verified|refuted`. The fixer's own claim never counts. The optimizer's proposals (`improve.decide`) are bound the same: no approval without `experiment.prediction`.

## Triage — the janitor session closes the loop

Registering is not improving: an unread register is a dead register. A DEDICATED recurring session — the **janitor** (agent `Janitor (autofix)`, routine `autodebug-janitor`, daily 04:00 local) — exists for ONE job:

1. Read the register with `python3 forge.py autodebug` — it IS the read: the OPEN queue ordered, the REPEATS, the `--FIXED` entries with no guard, plus the per-turn `usd` the round spends. A benchmark run is never needed to know the cost.
2. Group duplicates/correlated entries (same root cause = one fix; close the others as obsolete-by-dedup pointing at the survivor).
3. Prioritise by severity × occurrences — and a REPEAT goes before a same-score stranger.
4. Fix ONE entry at a time via `gitevolve` (isolated worktree, test inside, merge, restart when SELF changes). Verifier ≠ author where possible: verified by a fresh session or by its pin, not by the fixer alone.
5. Close each fixed entry with the fix protocol above (pin or pin_exempt REQUIRED) and each non-problem with the obsolete protocol. Set `failure_mode:` to one of the FIXED enum (MAST-inspired; the class key drives graduation). The round is not closed until its OWN gate passes, in order: (a) `python3 forge.py autodebug --reverify --run` re-runs the pins of the `--FIXED` entries and REOPENS (in place, `reopened_at:`/`reopen_reason:`, occurrences bumped) any whose pin FAILED — a fix that stopped holding comes back to the open queue; then (b) `python3 forge.py autodebug --strict` exits 1 while any `--FIXED` entry carries no `pin:`/`pin_exempt:`, pins a test that does not exist, or records an unverified (`pending`/`refuted`) `prediction_outcome:`. A prose mention of the pin is NOT the guard — the machine-readable `pin:` field is.
6. End with ONE concise report: what was fixed (with pins), what is still open and WHY, and how many entries CAME BACK. FAILURES are separated from INEFFICIENCIES (the `open by category` line counts `effectiveness`/`timing`). No report when there were no open entries — silence is the healthy state. A `graduation required` line means a failure CLASS recurred past the threshold (same `failure_mode` + class slug): answer THAT class with a DETERMINISTIC guard/fix, not another instance fix, and record the graduation in `<register>/graduated.json`.

Cap: NONE — a janitor round fixes EVERY open entry it can, in the same turn
(operator, 2026-12-30: "I don't want caps; all problems shall be fixed, each janitor
session"). Work the queue to exhaustion: keep taking the next open entry until
the register has no fixable open entry left, then close the round. The janitor
fixes ONLY register entries — never ordinary task work. If an entry genuinely
cannot be fixed (a real blocker), say so in the report with the reason and move
on to the next one — never stop early and leave entries unattempted.

**The loop improves only what it MEASURES.** `forge.py autodebug` prints each day's opened / closed / repeats and keeps the trend `not-enough-data` below `TREND_MIN_DAYS` days. The same class returning a third time is not a fix: name the shared root cause and fix THAT class.

## Reading

Starting work on the harness itself? Run `python3 forge.py autodebug` (or glance at the OPEN filenames); if one concerns your surface, read it and take it into account. If you can fix an open one on the spot, do it and close it with the protocol above.
