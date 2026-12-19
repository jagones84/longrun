---
name: debug
description: "Debug ANY bug, test failure or unexpected behaviour: isolate the EXACT low-level cause, generalise it to the CLASS of failure, and fix the whole class — never the single case. The full investigation method (reproduce, trace, pattern, hypothesis) is the local `systematic-debugging` skill; this core skill owns only the class-fix discipline on top of it. Triggers: bug, failure, broken, regression, debug, root cause."
origin: longrun
---

# Debug — fix the class, not the case

A fix that closes the reported case and leaves its siblings alive is not a
fix: the same defect returns wearing a different input. Three steps, in order.

## 1. Isolate the exact cause

No fix before the exact low-level cause is named — the precise line,
condition, value or contract that produces the symptom, proven by a
reproduction or a trace, not suspected from the symptom's shape. The method
(reproduce consistently → read the error → trace the data flow → one
hypothesis, one test) is `systematic-debugging` in the local skill library
(`skills/dev/systematic-debugging/`, with `root-cause-tracing.md` and
`defense-in-depth.md`): follow it, do not restate it here. If you cannot
reproduce it, gather evidence — never guess a cause to save time.

## 2. Generalise to the failure class

With the exact cause in hand, name the CLASS it belongs to: every place the
same wrong assumption, missing check, stale copy or broken contract can
produce the same failure. State the class in one line — *"every caller that
trusts X without Y"*, *"every pin that slices a fixed window of a growing
list"* — then sweep for its members: grep the pattern, the symbol, the
assumption. The sweep's result (how many siblings, where) is part of the
diagnosis, not an optional extra.

## 3. Fix the class, guard it, prove it

- Fix at the level the class lives at: the shared helper, the one contract,
  the single source — not a patch at each symptom site, unless each site is
  genuinely its own cause (say why).
- Every sibling found in the sweep is fixed in the same change, or named as
  an explicit open item with a reason — never silently left.
- Guard with a pin: a test/check that goes RED on the class (at least the
  original case plus one sibling) and GREEN with the fix. A class fix with
  no guard is a repair, not a correction (same rule as `autodebug`'s fix
  protocol — a structural problem you hit on the way gets registered there,
  not in your reply).
- Verify the original reproduction AND one sibling now behave; report the
  cause, the class, the siblings found/fixed, and the pin — in that order.
