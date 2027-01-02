#!/usr/bin/env python3
"""pin_authoring_lint — the GATE: a NEW or MODIFIED gate-lane pin must not freeze source text.

  python3 scripts/pin_authoring_lint.py   # exit 1 when a gate-lane pin in the
                                          # working tree has the text-freeze shape

The doctrine (CODING_STANDARDS §Acceptance pins, 2027-01-01; gate 2027-01-02):
a pin is BEHAVIOURAL — it runs the code and asserts outcomes. A pin that reads
a file under src/ or webui/ and asserts string membership against what it read
is the text-freeze shape that produced 15 of 21 reds in run 2027-01-01_030636Z.
This script scans the pins NEW or MODIFIED relative to HEAD
(`pin_lib.changed_pin_files`) and FAILS (exit 1) when one of them sits in the
gate lane with that shape — the gate `scripts/check.sh` (and so the preship
gate) enforces. A genuine text contract is declared
`# PIN-LANE: quarantine (text-freeze) — <reason>` and is exempt; every
lint-flagged pin is triaged in `docs/pin-triage.jsonl`.

The full heuristic lives in longrun.harness.pin_lib (authoring_lint /
gate_lint_violations — one home); it cannot see freezes built from constants,
imported helpers or rendered output.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402


def main(argv):
    violations = pin_lib.gate_lint_violations(REPO)
    for rel, reason in violations:
        print("pin-lint: FAIL %s: %s" % (rel, reason))
    # 2027-01-01 (autodebug 20270101-1540): a pin that CANNOT FAIL is not a pin.
    # The battery runs every pin as `python3 <file>`; a pytest-style module with no
    # __main__ and no module-level call exits 0 having asserted nothing. The
    # predicate lives in pin_lib (ONE home, shared with the guard pin) and is
    # checked over the WHOLE suite.
    unrunnable = pin_lib.unrunnable_pins(os.path.join(REPO, "tests", "acceptance"))
    for fn, why in unrunnable:
        print("pin-lint: UNRUNNABLE tests/acceptance/%s: %s" % (fn, why))
    flagged = len(violations) + len(unrunnable)
    if flagged:
        print("pin-lint: %d violation(s) — a new/modified gate-lane pin must assert "
              "behaviour; a text contract is declared '# PIN-LANE: quarantine "
              "(text-freeze) — <reason>' and recorded in docs/pin-triage.jsonl"
              % flagged)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
