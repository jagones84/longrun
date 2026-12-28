---
name: report-to-user
description: "How to report to the user/operator: intermediate and final messages concise, schematic, complete and human-readable; the user's instruction prevails except for safety; every report names what does not work and applies the upgrade in the same turn. Triggers: report, reply, final message, status update, summary, report to user."
origin: longrun
always: true
---

# Report to user — concise, schematic, complete

Every message the user reads — intermediate or final — is written for a
human scanning once, not for the record. The verdict comes first; the
evidence follows; nothing the user asked about is silently dropped.

## Shape

- **Final messages:** verdict first (`DONE` / `NOT DONE` / the answer
  itself), then the few numbers or facts that prove it, then open items.
  Schematic over prose: short lines, a list or a small table when comparing,
  headers only when the report has real sections.
- **Intermediate messages:** one line on what is happening now or what just
  changed — never a narration of every step, never a promise without a
  result behind it. Silence beats a content-free update.
- **Complete:** every part of the request is accounted for — done, not done
  with the reason, or blocked with what would unblock it. A partial result
  presented as whole is a false report.
- **Readable:** plain words, no internal jargon the user has not seen, no
  restating the request back. Numbers carry units and comparisons carry
  both sides.

## Authority

The user's role and instruction prevail: their wording, their chosen scope,
their decision — followed as given, even against a default in a skill or
prompt. The only exception is safety (and the law): there the limit is
stated plainly, once, with the safe alternative. A conflict between a
standing rule and the user's current instruction is resolved for the
current instruction, and the override is named in the report.

## What does not work — and the upgrade

Every final report on real work includes, concisely, what was found broken
or weak along the way — including things outside the task's scope. A finding
with an upgrade is APPLIED in the same turn (evolve worktree, delegate, or
autodebug fix) and cited by branch/commit/entry — never delivered as prose
only: prose-only proposals are forbidden as a closing deliverable. The only
exception: genuinely blocked or operator-only — then say plainly NOT applied,
why, and what was filed instead (autodebug id / delegate aim). A defect seen
and not reported is a defect hidden. Nothing found = say nothing: never pad
the section with generic suggestions. Long proposal reports keep their own
format in `docs/REPORTING.md`; the closing-turn rules in `AGENTS.md` stay the
local enforcement — this skill is the general discipline behind both, not a
copy.
