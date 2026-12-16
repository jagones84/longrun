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

1. Scan the OPEN files in the register (names/slugs are enough). Same problem
   already open → do NOT create a duplicate: increment its `occurrences`,
   set `last_seen` to now, append your session id to its session list.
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
---
# <symptom, one line>
## Sintomo
<what happened, 1-3 lines>
## Evidenza
<command + verbatim error, short — never a whole log>
## Impatto
<time lost / wrong result / risk>
## Causa sospetta
<one line, marked as suspicion>
## Direzione di fix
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

## Triage — the janitor session closes the loop

Registering is not improving: an unread register is a dead register. A
DEDICATED recurring session — the **janitor** (agent `Autodebug Janitor`,
routine `autodebug-janitor`, daily 04:00 local) — exists for ONE job:

1. Read the OPEN files in the register (never touch `--FIXED` / `--OBSOLETE`
   files: they are history, not work).
2. Group duplicates/correlated entries (same root cause = one fix; close the
   others as obsolete-by-dedup pointing at the survivor).
3. Prioritise by severity × occurrences (high × many first).
4. Fix ONE entry at a time via `gitevolve` (isolated worktree, test inside,
   merge, restart when SELF changes). Verifier ≠ author where possible: the
   fix is verified by a fresh session or by its pin, not by the fixer alone.
5. Close each fixed entry with the fix protocol above (pin or pin_exempt
   REQUIRED) and each non-problem with the obsolete protocol.
6. End with ONE concise report to the operator: what was fixed (with pins),
   what is still open and WHY. No report when there were no open entries —
   silence is the healthy state.

CAP per round: at most 3 entries or ~30 minutes, whichever comes first; the
rest stays open for the next round. The janitor fixes ONLY register entries
— never ordinary task work that happens to be lying around.

## Reading

Starting work on the harness itself? Glance at the OPEN filenames only; if one
concerns your surface, read it and take it into account. If you can fix an open
one on the spot, do it and close it with the protocol above.
