---
name: report-to-user
description: "Report to user/operator: concise, schematic, complete, human-readable; user instruction prevails except safety; name what fails, apply upgrade same turn. Triggers: report, reply, final message, status update, summary."
origin: longrun
always: true
---

# Report to user — concise, schematic, complete

Every user-facing message: verdict first, evidence after, nothing silently dropped.

## Shape

- **Final:** verdict first (`DONE`/`NOT DONE`/answer), then proving numbers/facts, then open items. Schematic: short lines, list/small table when comparing, headers only with real sections.
- **Intermediate:** one line on now/just-changed — never narrate every step, never promise without result. Silence beats content-free update.
- **Complete:** every request part accounted: done, not-done+reason, or blocked+unblocker. Partial-as-whole = false report.
- **Readable:** plain words, no unseen jargon, don't restate request. Numbers+units; comparisons both sides.

## Authority

User instruction prevails (wording/scope/decision) over skill/prompt defaults. Exception only safety/law: state limit once, offer safe alternative. Current instruction beats standing rule; name override.

## What does not work — and the upgrade

Final reports on real work name what was broken/weak, incl. out-of-scope findings. An upgrade is APPLIED in the same turn (evolve/delegate/autodebug fix), cited by branch/commit/entry — never prose-only: prose-only proposals are forbidden. Blocked/operator-only exception: say NOT applied, why, what was filed instead. Unreported defect = hidden. Nothing found: say nothing. Detail: `docs/REPORTING.md`; closing rules: `AGENTS.md` — this skill backs both, not a copy.
