#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Pin the agency-agents default clone path (third-parties relok).""") — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""Pin the agency-agents default clone path (third-parties relok)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        fails.append(name)


def main():
    src = open(os.path.join(ROOT, "src", "longrun", "agent", "agency.py"), encoding="utf-8").read()
    seed = open(os.path.join(ROOT, "scripts", "seed_teams.py"), encoding="utf-8").read()

    check("A1 agency.py default clone path is third-parties",
          "third-parties/agency-agents" in src)
    check("A2 seed_teams.py default clone path is third-parties",
          "third-parties/agency-agents" in seed)
    check("A3 no bare default remains",
          "~/Repositories/agency-agents" not in src
          and "~/Repositories/agency-agents" not in seed)

    print()
    if fails:
        print("%s: %d FAILED - %s" % (os.path.basename(sys.argv[0]), len(fails), ", ".join(fails)))
        return 1
    print("%s: all checks PASS" % os.path.basename(sys.argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
