#!/usr/bin/env python3
"""0702f206f5a7 — the read-back names a file the request asked to PRODUCE but the turn never wrote (R-1).

Source: arXiv:2610.33245 (AdaPRA) — audit the workspace against a TASK-ADAPTED rubric;
its artifact criterion is the plainest one. The read-back already lists what WAS
written (`review`), already flags a workbook's missing visual/formatting
(`_request_gaps`) and the wrong destination (`_location_gaps`), but nothing stated
"the request named `out/report.md` and no file of that name exists". `_named_gaps`
adds that ONE criterion to the EXISTING read-back — no second status surface, and it
reuses `_TARGET_PATH` / `_PRODUCE_VERBS` (no second regex).

Contract:
  A a produce request + a missing name is reported, by name
  B a name that WAS written (same basename, any folder) is not reported
  C a name written at a different path is matched by basename
  D a QUESTION about a file (no produce verb) demands nothing
  E a name the turn was GIVEN as an input is never demanded back
  F two distinct missing names are two lines
  G the match is case-insensitive
  H an empty request says nothing
  I a deliverable word with NO extension is not a target (the regex needs one)
  J the whole read-back (`review`) carries the line, and only when it is missing
  K the seam is wired (the helper exists and `review` calls it)

Deterministic: pure module + a temp workspace, no model, no network, no server.
Run: python3 tests/acceptance/0702f206f5a7_named_deliverable.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.plan import artifacts as art  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def entries(*paths):
    return [{"path": p} for p in paths]


# ── A · the missing name is reported ────────────────────────────────────────
g = art._named_gaps("produce out/report.md with the summary", entries("other.csv"))
check("A1 one gap for the missing name", len(g) == 1, g)
check("A2 it names the file", g and "out/report.md" in g[0], g)
check("A3 it says the file was not written",
      g and "no file of that name was written" in g[0], g)

# ── B/C · a written name is not reported (basename, any folder) ─────────────
check("B1 the exact path counts as written",
      art._named_gaps("produce out/report.md", entries("out/report.md")) == [])
check("B2 the same basename in another folder counts",
      art._named_gaps("produce out/report.md", entries("report.md")) == [])
check("B3 a nested basename counts",
      art._named_gaps("produce report.md", entries("deep/out/report.md")) == [])

# ── D · a question demands nothing ──────────────────────────────────────────
check("D1 no produce verb -> no gap",
      art._named_gaps("read out/report.md and explain it", entries("x.csv")) == [])
check("D2 nothing written at all, pure question",
      art._named_gaps("how many lines does src/a.py have?", entries("x.csv")) == [])

# ── E · an INPUT is never demanded back ─────────────────────────────────────
check("E1 a given input is not a deliverable",
      art._named_gaps("produce report.csv from data.csv", entries("report.csv"),
                      given=["data.csv"]) == [])
_g = art._named_gaps("produce report.csv using data.csv", entries("other.md"),
                     given=["data.csv"])
check("E2 the input is suppressed, the deliverable is not",
      len(_g) == 1 and "report.csv" in _g[0], _g)
_g2 = art._named_gaps("produce report.csv using data.csv", entries("other.md"))
check("E3 without the given list both names are demanded",
      len(_g2) == 2, _g2)

# ── F · two distinct missing names ──────────────────────────────────────────
g2 = art._named_gaps("produce out/a.md and out/b.csv", entries("other.txt"))
check("F1 two distinct missing names -> two lines", len(g2) == 2, g2)
check("F2 both names are present", g2 and "out/a.md" in g2[0] and "out/b.csv" in g2[1], g2)

# ── G · case-insensitive ────────────────────────────────────────────────────
check("G1 the name is matched case-insensitively",
      art._named_gaps("Produce OUT/Report.MD", entries("out/report.md")) == [])

# ── H/I · no false positives ────────────────────────────────────────────────
check("H1 an empty request says nothing", art._named_gaps("", entries("x.csv")) == [])
check("I1 a deliverable word without an extension is not a target",
      art._named_gaps("produce the report", entries("x.csv")) == [])

# ── J · the whole read-back carries it ──────────────────────────────────────
with tempfile.TemporaryDirectory(prefix="v1351_") as ws:
    with open(os.path.join(ws, "other.csv"), "w", encoding="utf-8") as f:
        f.write("a,b\n1,2\n")
    txt_missing = art.review(ws, "produce out/report.md with the summary", since=0.0)
    check("J1 review returns a read-back", bool(txt_missing))
    check("J2 the read-back names the missing file",
          bool(txt_missing) and "out/report.md" in txt_missing
          and "no file of that name was written" in txt_missing,
          (txt_missing or "")[:200])
    with open(os.path.join(ws, "report.md"), "w", encoding="utf-8") as f:
        f.write("# report\nbody\n")
    txt_present = art.review(ws, "produce out/report.md with the summary", since=0.0)
    check("J3 once written, the line is gone",
          bool(txt_present) and "no file of that name was written" not in txt_present)

# ── K · the seam is wired ───────────────────────────────────────────────────
with open(os.path.join(SRC, "longrun", "plan", "artifacts.py"), encoding="utf-8") as f:
    src = f.read()
check("K1 the helper is defined", "def _named_gaps(" in src)
check("K2 review calls it with the given inputs",
      "_named_gaps(request, entries, given)" in src)
check("K3 it reuses the ONE target regex", src.count("_TARGET_PATH.finditer") >= 1
      and "def _named_gaps" in src)

print("---")
ok = sum(RESULTS)
print("0702f206f5a7: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
