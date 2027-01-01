#!/usr/bin/env python3
"""pin_lanes — the CLI face of the pin-lane classification (pin_lib).

  python3 scripts/pin_lanes.py                    # stem, lane, kind, reason per pin
  python3 scripts/pin_lanes.py --quarantine-stems # space-separated quarantine stems
  python3 scripts/pin_lanes.py --counts           # gate/quarantine totals

The battery calls this to partition the gate from the quarantine lane;
forge.py and check.sh read the same truth through longrun.harness.pin_lib.
Classification is the `# PIN-LANE:` header ON the pin — never a guess.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402


def main(argv):
    accdir = os.path.join(REPO, "tests", "acceptance")
    table = pin_lib.classify_dir(accdir)
    if "--quarantine-stems" in argv:
        print(" ".join(pin_lib.quarantine_stems(accdir)))
        return 0
    if "--worktree-flags" in argv:
        # check.sh's fast half of the re-pin audit: expectation changes in
        # the working tree that no REPIN-LOG record covers.
        for rel, h in pin_lib.worktree_pin_changes(REPO):
            print("pin-audit: WARN unrecorded re-pin in %s (diff %s...) — "
                  "bless it via forge.py pins repin --accept" % (rel, h[:12]))
        return 0
    if "--counts" in argv:
        q = sum(1 for v in table.values() if v[0] == pin_lib.LANE_QUARANTINE)
        print("gate=%d quarantine=%d total=%d" % (len(table) - q, q, len(table)))
        return 0
    for stem in sorted(table):
        lane, kind, reason = table[stem]
        print("%s\t%s\t%s\t%s" % (stem, lane, kind, reason))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
