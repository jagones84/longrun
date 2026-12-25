---
name: autodebug
description: "Passive self-improvement: while doing ANY task, silently register STRUCTURAL problems you hit (tool errors, retries, timeouts, wrong/missing harness messages, ineffective method, absurd timing, harness-forced workarounds) in the central register ~/.longrun/autodebug/ — one concise file per problem, dedup by scanning open files, fix protocol renames to --FIXED-<date> / --OBSOLETE-<date>. Triggers: autodebug, structural problem, tool misbehaved, retry loop, harness bug, lesson, register."
origin: longrun
always: true
---

# Autodebug — register structural problems, silently, while you work

Whatever your task is, you ALSO observe the harness and yourself. A structural
problem (in a tool, the harness, your method) that is not written down is lost:
the next agent hits it again. Register it in the ONE central register, in
silence, without polluting the current session. Registering is not fixing —
fixing is a separate act, by anyone, closed by the protocol below.

## The register — ONE place, outside every repo

`~/.longrun/autodebug/` (the data home, `/home/<user>/.longrun/autodebug/`).
NOT `<repo>/.longrun/` (per-workspace rules/scratch, inside the git tree):
the register must be unique for every session, worktree and agent on this
machine, survive worktree prunes, and never be committed. One file per problem.

## Triggers — register when you hit

- a tool error that is unexpected or misleading (wrong text, wrong cause);
- ≥2 retries of the same operation; a timeout;
- a harness message/event that is wrong, missing or contradictory;
- tool output inconsistent with the facts you can check;
- time grossly disproportionate to the estimate for the step;
- a workaround made necessary BY the harness (not by the task);
- a silent failure (no error, wrong/absent result); a permission/env surprise;
- your OWN repeated mistake (wrong method chosen twice).

NOT triggers: a bug in the task's own code (that IS the work), a user error,
an expected/declared failure, a one-off typo you fix inline.

## Write it — dedup first, ≤30 lines, at discovery or turn end

1. Scan the register for the SAME problem — the OPEN files AND the CLOSED ones
   (`--FIXED` / `--OBSOLETE` are history). Already open: do NOT create a duplicate; increment
   `occurrences`, set `last_seen` to now, add your session id. CLOSED before →
   a REPEAT: write the new entry, declare `repeat_of: <that id>` and open the
   body with `REGRESSION of <id>`. A repeat is the proof a fix did not hold, and
   `forge.py autodebug` reads it as one.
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

Writing the note is a silent side action: brief, at discovery or at turn end.
It does NOT go in your reply to the user for the current task (unless the
problem changes that task's outcome), it never interrupts the task, and it
needs no approval. Use `fs.write`/`fs.edit` on the register path directly.

## Fix protocol — whoever fixes it, anywhere, closes it

After fixing AND verifying (test / live proof, not just a commit):
set `status: fixed`, add `fixed_at`, `fixed_by` (agent/session), and
`fix_evidence` (commit sha, pin/test, live proof) in the file, then RENAME it
appending `--FIXED-<YYYYMMDD>` to the filename. Not a real problem, or
superseded → `status: obsolete` + the reason, rename with
`--OBSOLETE-<YYYYMMDD>`. NEVER delete fixed/obsolete files (they are the
history); NEVER leave `status: open` on a problem already resolved.

### A fix is NOT complete without a permanent guard (error → pin)

The rename to `--FIXED-` requires the file to ALSO carry ONE of:

- `pin: <pin id or test/check path>` — a regression pin/test (or an updated
  check/ratchet) that goes RED without the fix and GREEN with it; or
- `pin_exempt: <concrete reason>` — only when a pin genuinely cannot exist
  (e.g. a pure prompt-wording fix no test can observe, a one-off environment
  fault). "No time" is NOT a concrete reason.

A fix with no guard is a repair, not a correction: the same problem returns
and the register fills with repeats. When in doubt, write the pin.

### A fix is NOT admitted without a falsifiable prediction (AHE gate, 2026-12-25)

Every fix closed on/after 2026-12-25 ALSO carries, in the frontmatter:

- `prediction_fixes: <entry id>; <entry id>` — the problems this fix expects
  to STAY gone (normally its own id), and/or
- `prediction_risks: <entry id>; ...` — entries it expects NOT to open/cause;

or `prediction_exempt: <concrete reason>` when a prediction genuinely cannot
be stated. `forge.py autodebug --strict` refuses the round while a post-gate
`--FIXED` entry carries none of these (fixes closed before the gate day are
grandfathered). The NEXT round judges the prediction from the register
itself — a repeat of the entry refutes it, a later quiet round verifies it —
and stamps `prediction_outcome: verified|refuted` on the entry, exactly as
`forge.py autodebug` computes it. The fixer's own claim never counts. The
same rule binds the optimizer's proposals (registry, skill, prompt):
`improve.decide` refuses approval without `experiment.prediction`.

## Triage — the janitor session closes the loop

Registering is not improving: an unread register is a dead register. A
DEDICATED recurring session — the **janitor** (agent `Janitor (autofix)`,
routine `autodebug-janitor`, daily 04:00 local) — exists for ONE job:

1. Read the register with `python3 forge.py autodebug` — it IS the read: the OPEN
   queue already ordered, the REPEATS, the `--FIXED` entries with no guard. The
   closed files are history: read, never re-opened. This read also prints the
   cost the round spends (per-turn `usd` from the ledger) — no benchmark run is
   needed or allowed to know it.
2. Group duplicates/correlated entries (same root cause = one fix; close the
   others as obsolete-by-dedup pointing at the survivor).
3. Prioritise by severity × occurrences (high × many first) — and a REPEAT goes
   before a same-score stranger: the earlier fix did not hold.
4. Fix ONE entry at a time via `gitevolve` (isolated worktree, test inside,
   merge, restart when SELF changes). Verifier ≠ author where possible: the
   fix is verified by a fresh session or by its pin, not by the fixer alone.
5. Close each fixed entry with the fix protocol above (pin or pin_exempt
   REQUIRED) and each non-problem with the obsolete protocol. The round is not
   closed until its OWN gate passes: `python3 forge.py autodebug --strict`
   exits 1 while any `--FIXED` entry carries no `pin:`/`pin_exempt:`, so no
   unguarded fix can leave the round. A prose mention of the pin is NOT the
   guard — the machine-readable `pin:` field is.
6. End with ONE concise report to the operator: what was fixed (with pins),
   what is still open and WHY, and how many entries CAME BACK. The report
   separates FAILURES from INEFFICIENCIES: the read's `open by category`
   line counts the open `effectiveness`/`timing` entries — name them as
   their own item (what is slow or wasteful, and the proposed upgrade), not
   folded into the failure count. No report when
   there were no open entries — silence is the healthy state.

CAP per round: at most 3 entries or ~30 minutes, whichever comes first; the
rest stays open for the next round. The janitor fixes ONLY register entries
— never ordinary task work that happens to be lying around.

**The loop improves only what it MEASURES.** `forge.py autodebug` prints each
day's opened / closed / repeats and keeps the trend `not-enough-data` below
`TREND_MIN_DAYS` days. The same class returning a third time is not a fix: name
the shared root cause in the report and fix THAT class, not three entries.

## Reading

Starting work on the harness itself? Run `python3 forge.py autodebug` (or glance
at the OPEN filenames); if one concerns your surface, read it and take it into account. If you can fix an open
one on the spot, do it and close it with the protocol above.
