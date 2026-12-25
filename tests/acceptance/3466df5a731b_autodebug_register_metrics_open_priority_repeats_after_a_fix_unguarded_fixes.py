#!/usr/bin/env python3
"""3466df5a731b — autodebug register metrics: open priority, repeats after a fix, unguarded fixes

WHY: the register was WRITE-ONLY. `grep -rn autodebug src/longrun/` matched the prompt
text and nothing else (2026-12-17), so the janitor's round cleared the OPEN queue and no
code measured whether a fix HELD: registration dedup scans OPEN files only, therefore a
defect that came back after its `--FIXED` rename looked exactly like a brand-new one — the
same problem could be "fixed" every night unnoticed, and "each round gets better" was
asserted, never measured. This pin locks the missing read: `harness/checks/autodebug_register`
+ `forge.py autodebug`, and the three facts a round acts on — the severity x occurrences
order, a REPEAT seen after the fix closed the original, and a `--FIXED` entry with no
`pin:`/`pin_exempt:` (the protocol violation the close rule exists to prevent).

Deterministic: register text in a temp dir, no model, no server, no network. The CLI check
runs the real `forge.py` under an ISOLATED `LONGRUN_DATA_HOME`, so the operator's register
is never read by this test.

Run: python3 tests/acceptance/3466df5a731b_autodebug_register_metrics_open_priority_repeats_after_a_fix_unguarded_fixes.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-3466df-")
REG = os.path.join(TMP, "home", "autodebug")
os.makedirs(REG, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import autodebug_register as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entry(name, *, status="open", severity="low", occurrences=1, category="tool",
          found="2026-12-17 07:15", title="a tool lied about the argument it wants",
          cause="the wrapper never validates the argument it forwards",
          pin=None, exempt=None, repeat_of=None, fixed_at=None, body_sections=True):
    """One register file, shaped like the skill's template (pure text, no writer).

    The `id:` keeps the ORIGINAL name: the close protocol renames the FILE, never
    the id (measured on the janitor's own entry, 20261216-2350-…--FIXED-20261217).
    """
    base = os.path.splitext(name)[0]
    for suffix in ("--FIXED-", "--OBSOLETE-"):
        if suffix in base:
            base = base.split(suffix, 1)[0]
    fm = ["---", "id: " + base, "found_at: " + found,
          "last_seen: " + found, "session: s1 (test)", "task_context: test",
          "category: " + category, "severity: " + severity, "status: " + status,
          "occurrences: %d" % occurrences]
    if fixed_at:
        fm.append("fixed_at: " + fixed_at)
    if repeat_of:
        fm.append("repeat_of: " + repeat_of)
    if pin:
        fm.append("pin: " + pin)
    lines = fm + ["---", "# " + title]
    if body_sections:
        lines += ["## Symptom", title, "## Evidence", "cmd -> ERROR", "## Impact", "1 call",
                  "## Suspected cause", cause, "## Fix direction", "validate it"]
    if exempt:
        lines += ["pin_exempt: " + exempt]
    path = os.path.join(REG, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# ---------------------------------------------------------------- A: parse ----
entry("20261210-1000-s1-closed-with-pin--FIXED-20261211.md", status="fixed", severity="high",
      found="2026-12-10 10:00", fixed_at="2026-12-11 09:00",
      pin="tests/acceptance/da8ae7ef743f_agentcall.py")
entry("20261211-1100-s1-obsolete--OBSOLETE-20261212.md", status="obsolete", found="2026-12-11 11:00")
entry("20261212-1200-s1-unguarded--FIXED-20261213.md", status="fixed", found="2026-12-12 12:00",
      fixed_at="2026-12-13 12:00", title="a second tool lied the same way",
      cause="the same wrapper never validates the argument it forwards again")
entry("20261217-0715-s2-cron-dropped.md", severity="medium", occurrences=3,
      title="routine.create cannot set a cron", cause="the schema dropped the field")
entry("20261217-0900-s2-high-open.md", severity="high", title="the shell guard denies a read",
      cause="the pattern tests the command string", exempt="a pure prompt-wording fix")
entry("20261218-0800-s3-repeat-of-declared.md", severity="low", found="2026-12-18 08:00",
      repeat_of="20261210-1000-s1-closed-with-pin", title="the tool lied again",
      cause="the wrapper never validates the argument it forwards")
entry("20261218-0900-s4-repeat-suspected.md", severity="low", found="2026-12-18 09:00",
      title="agentcall.read answers no such agent for a job id",
      cause="the lookup cannot tell a job id from an agent id")
with open(os.path.join(REG, "notes.txt"), "w", encoding="utf-8") as f:
    f.write("not an entry\n")

scanned = R.scan(REG)
ents = scanned["entries"]
check("A1 scan reads the .md entries and ignores every other file",
      len(ents) == 7 and not scanned["unreadable"], "%d entries" % len(ents))
by_name = {e["name"]: e for e in ents}
closed_pin = by_name["20261210-1000-s1-closed-with-pin--FIXED-20261211.md"]
check("A2 the STATE comes from the filename suffix (fixed)",
      closed_pin["state"] == "fixed" and closed_pin["closed_day"] == "20261211",
      closed_pin["state"] + "/" + closed_pin["closed_day"])
check("A3 the obsolete suffix is its own state",
      by_name["20261211-1100-s1-obsolete--OBSOLETE-20261212.md"]["state"] == "obsolete")
check("A4 the frontmatter fields are read (severity, category, occurrences)",
      closed_pin["severity"] == "high" and closed_pin["category"] == "tool"
      and closed_pin["occurrences"] == 1)
check("A5 the rise of occurrences is a number, not a string",
      by_name["20261217-0715-s2-cron-dropped.md"]["occurrences"] == 3)
check("A6 a pin written in the FRONTMATTER counts (the janitor's own fixed entry)",
      closed_pin["pin"].endswith("da8ae7ef743f_agentcall.py"), closed_pin["pin"])
check("A7 a pin_exempt in the body counts",
      by_name["20261217-0900-s2-high-open.md"]["pin_exempt"].startswith("a pure prompt"))
check("A8 the title is the symptom and the suspected cause feeds the class key",
      "lied" in closed_pin["symptom"] and "wrapper" in closed_pin["words"])
check("A9 a missing directory is a finding, never a crash",
      R.scan(os.path.join(TMP, "nope"))["unreadable"][0]["error"] != ""
      and R.scan(os.path.join(TMP, "nope"))["entries"] == [])

# ------------------------------------------------------------- B: priority ----
rep = R.report(ents)
order = [r["name"] for r in rep["open"]]
check("B1 open entries are ordered by severity x occurrences (medium 3x over high 1x)",
      order[0] == "20261217-0715-s2-cron-dropped.md" and order[1] == "20261217-0900-s2-high-open.md",
      order)
check("B2 an unknown severity still ranks as low (never zero)",
      R.weight({"severity": ""}) == 1 and R.weight({"severity": "HIGH"}) == 3)
check("B3 the counts separate open / fixed / obsolete",
      rep["counts"] == {"total": 7, "open": 4, "fixed": 2, "obsolete": 1, "unguarded": 1,
                        "unpredicted": 0},
      rep["counts"])

# ------------------------------------------------------- C: the repeats ------
declared = [r["id"] for r in rep["repeats"]["declared"]]
check("C1 a declared repeat_of names the closed original",
      declared == ["20261218-0800-s3-repeat-of-declared"]
      and rep["repeats"]["declared"][0]["repeat_of"] == "20261210-1000-s1-closed-with-pin", declared)
check("C2 a sighting AFTER a close is a repeat, and one BEFORE it is not",
      all(r["seen_on"] > r["closed_on"] for r in rep["repeats"]["declared"]))
check("C3 a later entry is suspected as a repeat of an earlier FIXED one",
      [r["repeat_of"] for r in rep["repeats"]["suspected"]] == ["20261210-1000-s1-closed-with-pin"],
      rep["repeats"]["suspected"])
check("C4 a suspected repeat carries its similarity and stays a pointer",
      bool(rep["repeats"]["suspected"]) and 0.5 <= rep["repeats"]["suspected"][0]["similarity"] <= 1.0,
      rep["repeats"]["suspected"])
check("C5 similarity is Jaccard on the class key (empty key scores 0)",
      R.similarity({"words": {"a1", "b2"}}, {"words": {"a1", "b2"}}) == 1.0
      and R.similarity({"words": set()}, {"words": {"a1"}}) == 0.0)
check("C6 every SUSPECTED repeat saw the problem AFTER the close (the heuristic's own gate)",
      all(r["seen_on"] > r["closed_on"] for r in rep["repeats"]["suspected"]),
      rep["repeats"]["suspected"])
check("C7 a declared repeat is never also suspected (one row per entry)",
      not ({r["id"] for r in rep["repeats"]["declared"]} & {r["id"] for r in rep["repeats"]["suspected"]}))
check("C8 an --OBSOLETE close never yields a repeat (nothing was fixed there)",
      R.report([e for e in ents if "20261211-1100" in e["name"]
                or "20261218-0800" in e["name"]])["repeats"] == {"declared": [], "suspected": []},
      R.report([e for e in ents if "20261211-1100" in e["name"]
                or "20261218-0800" in e["name"]])["repeats"])

# ------------------------------------------------------ D: the violations ---
check("D1 a --FIXED entry with no pin/pin_exempt is flagged",
      any(f["kind"] == "unguarded-fix" and f["n"] == 1 for f in rep["findings"]),
      rep["findings"])
check("D2 an --OBSOLETE entry needs its reason, not a pin",
      R.report([e for e in ents if "OBSOLETE" in e["name"]])["counts"]["unguarded"] == 0)
check("D3 a fixed entry carrying a pin is not flagged",
      R.report([e for e in ents if "closed-with-pin" in e["name"]])["counts"]["unguarded"] == 0)

# --------------------------------------------------------- E: the trend ----
two_days = R.report([e for e in ents if "20261217" in e["name"] or "20261218" in e["name"]])
check("E1 two active days are not enough for a verdict",
      two_days["trend"] == {"verdict": "not-enough-data", "days": 2, "need": R.TREND_MIN_DAYS},
      two_days["trend"])
check("E2 the trend compares the repeats of the first half against the second",
      rep["trend"] == {"verdict": "flat", "days": 6, "repeats_first_half": 1,
                       "repeats_second_half": 1},
      rep["trend"])
check("E3 the per-day series counts opened / closed / repeats, close-only days included",
      [r["day"] for r in rep["rounds"]] == ["2026-12-10", "2026-12-11", "2026-12-12",
                                            "2026-12-13", "2026-12-17", "2026-12-18"]
      and rep["rounds"][0]["opened"] == 1 and rep["rounds"][-1]["repeats"] == 1
      and rep["rounds"][-1]["opened"] == 2
      and rep["rounds"][3] == {"day": "2026-12-13", "opened": 0, "closed": 1, "repeats": 0},
      rep["rounds"])

# -------------------------------------------------------- F: the render ----
card = R.render(rep)
check("F1 the card names the open queue with severity and occurrences",
      "[medium 3x]" in card and "routine.create cannot set a cron" in card)
check("F2 the card names the repeat and keeps the pin of a closed fix",
      "declared" in card and "da8ae7ef743f" in card)
check("F3 no --FIXED entry is silently unguarded in the card",
      "NO PIN — protocol violated" in card)

# ------------------------------------------------------------ G: the CLI ---
env = dict(os.environ)
env["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")     # never the operator's register
proc = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), "autodebug"],
                      cwd=TMP, env=env, capture_output=True, text=True, timeout=180)
out = (proc.stdout or "") + (proc.stderr or "")
check("G1 `forge.py autodebug` runs and exits 0", proc.returncode == 0, out[-400:])
check("G2 its card is the same model (the isolated register path is named)",
      os.path.join(TMP, "home", "autodebug") in out and "priority" in out, out[-400:])
check("G3 it finds the repeat and the unguarded fix",
      "declared" in out and "unguarded 1" in out, out[-400:])
check("G4 --json carries the counts and the trend",
      '"counts"' in subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                                    "autodebug", "--json"], cwd=TMP, env=env,
                                   capture_output=True, text=True, timeout=180).stdout)
check("G5 the register dir under a data home is <home>/autodebug",
      R.register_dir("/x") == os.path.join("/x", R.SUBDIR))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
