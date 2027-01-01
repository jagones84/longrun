#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=58e2f92f2243e48e5eee630af751084a46b40c226d5fded606d6516d29ad43f6 checks=15 justification: fixture wording renamed label->caption in the pin-lanes proof; the parsed reason must follow the fixture text
"""ee43ec1c2b41 — pin lanes classify from header metadata.

WHY: the pin-design mandate (2027-01-01) split the battery into a GATE
lane (behavioural pins, blocking) and a QUARANTINE lane (text-freeze /
enumeration-ratchet pins: reported, never blocking), because 15 of 21
reds in run 2027-01-01_030636Z were text drift on deliberate changes.
The classification is an explicit `# PIN-LANE:` header ON the pin,
read by longrun.harness.pin_lib — the battery, check.sh and forge.py
share that one reader. This pin proves the reader's behaviour on
fixture pins: default gate, header parsing, and the re-pin record
hashing that must cover ONLY expectation lines (never the bookkeeping
lines themselves, or a record could never match its own diff).

Run: python3 tests/acceptance/ee43ec1c2b41_pin_lanes_classify_from_header_metadata.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-pinlanes-")


def _pin(name, head):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(head + "\nprint('x')\n")
    return path


p_gate = _pin("aaaa00000001_plain.py",
              "#!/usr/bin/env python3\n\"\"\"a plain pin.\"\"\"")
p_quar = _pin("bbbb00000002_freeze.py",
              "#!/usr/bin/env python3\n"
              "# PIN-LANE: quarantine (text-freeze) — asserts a caption\n"
              "\"\"\"a freeze pin.\"\"\"")
p_gate2 = _pin("cccc00000003_explicit_gate.py",
               "#!/usr/bin/env python3\n"
               "# PIN-LANE: gate — deliberately blocking\n"
               "\"\"\"an explicit gate pin.\"\"\"")
p_bad = _pin("dddd00000004_bad_lane.py",
             "#!/usr/bin/env python3\n"
             "# PIN-LANE: someday (text-freeze) — not a real lane\n"
             "\"\"\"a pin with a bogus lane word.\"\"\"")

check("A1 a pin with no header is GATE (the blocking default)",
      pin_lib.lane_of(p_gate) == ("gate", "", ""), pin_lib.lane_of(p_gate))
lane, kind, reason = pin_lib.lane_of(p_quar)
check("A2 a quarantine header parses (lane, kind, reason)",
      (lane, kind) == ("quarantine", "text-freeze")
      and "asserts a caption" in reason, (lane, kind, reason))
check("A3 an explicit gate header parses as gate",
      pin_lib.lane_of(p_gate2)[0] == "gate", pin_lib.lane_of(p_gate2))
check("A4 a bogus lane word falls back to gate, never to quarantine",
      pin_lib.lane_of(p_bad)[0] == "gate", pin_lib.lane_of(p_bad))

table = pin_lib.classify_dir(TMP)
check("A5 classify_dir maps every fixture pin",
      len(table) == 4, sorted(table))
check("A6 quarantine_stems names only the quarantined pin",
      pin_lib.quarantine_stems(TMP) == ["bbbb00000002_freeze"],
      pin_lib.quarantine_stems(TMP))

# --- re-pin records: the hash covers expectation lines only ----------------
DIFF_PLAIN = ("--- a/tests/acceptance/x.py\n+++ b/tests/acceptance/x.py\n"
              "@@ -1,2 +1,2 @@\n"
              "-    check(\"A\", label == \"old\")\n"
              "+    check(\"A\", label == \"new\")\n")
DIFF_WITH_LOG = ("--- a/tests/acceptance/x.py\n+++ b/tests/acceptance/x.py\n"
                 "@@ -1,3 +1,4 @@\n"
                 "+# REPIN-LOG 2027-01-01 sha256=abc checks=3 "
                 "justification: drift\n"
                 "-    check(\"A\", label == \"old\")\n"
                 "+    check(\"A\", label == \"new\")\n")
check("B1 a REPIN-LOG line never changes the recorded diff hash",
      pin_lib.diff_hash(DIFF_PLAIN) == pin_lib.diff_hash(DIFF_WITH_LOG))
check("B2 a header-only diff is bookkeeping, not a re-pin",
      pin_lib.diff_is_bookkeeping_only(
          "+# PIN-LANE: quarantine (text-freeze) — reason\n"))
check("B3 an expectation-line diff is NOT bookkeeping",
      not pin_lib.diff_is_bookkeeping_only(DIFF_PLAIN))

p_rec = _pin("eeee00000005_recorded.py",
             "#!/usr/bin/env python3\n"
             "# REPIN-LOG 2027-01-01 sha256=" + "a" * 64
             + " checks=7 justification: label renamed in the UI pass\n"
             "\"\"\"a recorded pin.\"\"\"")
entries = pin_lib.repin_entries(p_rec)
check("B4 REPIN-LOG entries parse (date, hash, checks, justification)",
      len(entries) == 1 and entries[0]["checks"] == 7
      and entries[0]["justification"].startswith("label renamed"),
      entries)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
