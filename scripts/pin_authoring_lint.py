#!/usr/bin/env python3
"""pin_authoring_lint — warn on NEW pins that freeze source text.

  python3 scripts/pin_authoring_lint.py            # WARN lines, exit 0
  python3 scripts/pin_authoring_lint.py --strict   # exit 1 when flagged

The doctrine (CODING_STANDARDS §Acceptance pins, 2027-01-01): a new pin
is BEHAVIOURAL — it runs the code and asserts outcomes. A pin that reads
a file under src/ or webui/ and asserts string membership against what
it read is the text-freeze shape that produced 15 of 21 reds in run
2027-01-01_030636Z. This lint is a HEURISTIC tripwire over pins that are
new relative to HEAD (untracked or staged-added): it cannot see freezes
built from constants, imported helpers or rendered output, and it never
blocks (check.sh prints its warnings in the pin section). The full
heuristic lives in longrun.harness.pin_lib.authoring_lint — one home.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402


def main(argv):
    strict = "--strict" in argv
    flagged = 0
    for rel in pin_lib.new_pin_files(REPO):
        for reason in pin_lib.authoring_lint(os.path.join(REPO, rel)):
            print("pin-lint: WARN %s: %s" % (rel, reason))
            flagged += 1
    if flagged:
        print("pin-lint: %d warning(s) — a new pin must be behavioural; "
              "a text-freeze needs a PIN-LANE: quarantine header and a "
              "recorded exception (CODING_STANDARDS §Acceptance pins)"
              % flagged)
    return 1 if (strict and flagged) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
