#!/usr/bin/env python3
"""4bec2cdbcc8a — the doc-review checker crosses a stamp with its register entry.

The freshness defect (operator, 2026-12-31): a stamp line can be rewritten by a
generator on a run where the document's content was neither regenerated nor
re-read, so its date claims a revision nobody made. The ONLY way a checker can
tell an honest date from a fake one is the REVIEW REGISTER
(`docs/reviews.jsonl`), so the contract pinned here is:

  A  `parse_records` — one JSON object per line, and an unreadable line is
     REPORTED (the evidence must never degrade into a silent pass);
  B  `latest_review` — the NEWEST entry for a file wins (append-only register);
  C  `stamp_allowed` — fail-closed: no entry refuses; an entry for ANOTHER
     commit refuses; a covering entry (short OR long sha) allows; a generated
     file needs no entry at all;
  D  `audit` — `unreviewed-stamp` (a date with no evidence) outranks every
     other verdict, so a summary reader can never mistake it for fresh;
  E  a document nobody ever reviewed is `never-reviewed`, never `fresh`.

Deterministic and pure: no git, no files, no server, no model, no network.
Run: python3 tests/acceptance/4bec2cdbcc8a_the_doc_review_checker_crosses_stamp_and_register.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import doc_review as D   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not ok) else ""))


check("0 FORMAT is declared (the harness/checks contract)", bool(D.FORMAT))

# ---- A) the register is read line by line, a bad row is reported ------------
recs, bad = D.parse_records(
    '{"file": "docs/A.md", "to_commit": "aaa", "outcome": "updated"}\n'
    '\n'
    'not json\n'
    '[1, 2]\n'
    '{"file": "docs/B.md", "to_commit": "bbb", "outcome": "verified"}\n')
check("A1 valid rows parse, blank lines are ignored",
      [r.get("file") for r in recs] == ["docs/A.md", "docs/B.md"], recs)
check("A2 an unreadable or non-object line is REPORTED with its line number",
      bad == [3, 4], bad)

# ---- B) the newest entry for a file wins -----------------------------------
recs = [{"file": "docs/A.md", "to_commit": "aaa", "date": "2026-01-01"},
        {"file": "docs/A.md", "to_commit": "ccc", "date": "2026-02-02"},
        {"file": "docs/B.md", "to_commit": "bbb", "date": "2026-01-01"}]
check("B1 latest_review returns the LAST entry of that file",
      D.latest_review(recs, "docs/A.md").get("to_commit") == "ccc")
check("B2 an unknown file has no entry", D.latest_review(recs, "docs/Z.md") is None)

# ---- C) fail-closed stamp decision -----------------------------------------
check("C1 no entry at all => refused",
      D.stamp_allowed("docs/Z.md", "ccc", recs)[0] is False)
check("C2 an entry for ANOTHER commit => refused",
      D.stamp_allowed("docs/A.md", "zzz", recs)[0] is False)
check("C3 a covering entry => allowed",
      D.stamp_allowed("docs/A.md", "ccc", recs)[0] is True)
check("C4 short vs full sha still counts as the same commit",
      D.stamp_allowed("docs/A.md", "cccccccccccccccc", recs)[0] is True)
check("C5 a generated file needs no entry",
      D.stamp_allowed("docs/diagrams/inventory.html", "ccc", [], generated=True)[0] is True)
check("C6 the refusal NAMES the reason (never a silent skip)",
      "no review entry" in D.stamp_allowed("docs/Z.md", "ccc", recs)[1])

# ---- D/E) the audit: the honest verdict for each state ---------------------
DOC = {
    "threshold": 10,
    "files": [
        {"path": "docs/lie.md", "stamped": True, "stamp_commit": "deadbee",
         "stamp_date": "2026-12-31"},
        {"path": "docs/ok.md", "stamped": True, "stamp_commit": "ccc",
         "stamp_date": "2026-12-01"},
        {"path": "docs/moved.md", "stamped": True, "stamp_commit": "ccc",
         "stamp_date": "2026-12-01"},
        {"path": "README.md", "stamped": False},
        {"path": "docs/diagrams/inventory.html", "stamped": True, "generated": True,
         "stamp_commit": "ccc"},
    ],
    "commits_since": {"docs/lie.md": 1, "docs/ok.md": 2, "docs/moved.md": 40,
                      "README.md": None, "docs/diagrams/inventory.html": None},
    "reviews": {"docs/lie.md": {"to_commit": "bbb", "date": "2026-11-01"},
                "docs/ok.md": {"to_commit": "ccc", "date": "2026-12-01"},
                "docs/moved.md": {"to_commit": "ccc", "date": "2026-12-01"}},
}
out = D.audit(DOC)
_v = {f["path"]: f["verdict"] for f in out["files"]}
check("D1 a stamp ahead of its newest entry is `unreviewed-stamp`",
      _v.get("docs/lie.md") == "unreviewed-stamp", _v)
check("D2 the overall verdict is `defect` — it outranks stale/fresh",
      out["verdict"] == "defect" and out["defects"] == ["docs/lie.md"], out["verdict"])
check("D3 a covering entry with the code moved on past the threshold is `stale`",
      _v.get("docs/moved.md") == "stale" and out["overdue"] == ["docs/moved.md"], _v)
check("D4 a covering entry inside the threshold is `current`",
      _v.get("docs/ok.md") == "current", _v)
check("D5 a generated file is exempt (`generated`)",
      _v.get("docs/diagrams/inventory.html") == "generated", _v)

# ---- D) a DEFERRAL is visible, never covers, never fakes a date ------------
_DR = [{"file": "docs/d.md", "to_commit": "ccc", "date": "2026-12-01",
        "outcome": "updated"},
       {"file": "docs/d.md", "to_commit": "ddd", "date": "2026-12-31",
        "outcome": "deferred", "note": "diagram round, separate pass"}]
check("D6 covering_review skips a deferral, returning the last REAL review",
      (D.covering_review(_DR, "docs/d.md") or {}).get("to_commit") == "ccc")
check("D7 latest_review still sees the deferral (it is the newest row)",
      (D.latest_review(_DR, "docs/d.md") or {}).get("outcome") == "deferred")
_DEF = {"threshold": 10,
        "files": [{"path": "docs/d.md", "stamped": True, "stamp_commit": "ccc"}],
        "commits_since": {"docs/d.md": 3},
        "reviews": {"docs/d.md": _DR[-1]}}
check("D8 a deferral can NEVER advance a stamp (a date covers work done)",
      D.stamp_allowed("docs/d.md", "ddd", _DR)[0] is False
      and "deferral" in D.stamp_allowed("docs/d.md", "ddd", _DR)[1])
check("D9 a file whose newest entry is a deferral reads `deferred`",
      D.audit(_DEF)["files"][0]["verdict"] == "deferred", D.audit(_DEF)["files"][0])
check("D10 a deferral keeps the set DUE (overall `stale`, and it is listed)",
      D.audit(_DEF)["verdict"] == "stale"
      and D.audit(_DEF)["deferred"] == ["docs/d.md"], D.audit(_DEF)["verdict"])
check("D11 a deferral is NOT a defect — the date it kept is still honest",
      D.audit(_DEF)["defects"] == [] and not D.audit(_DEF)["overdue"])
check("E1 a document nobody reviewed is `never-reviewed`, never fresh",
      _v.get("README.md") == "never-reviewed" and "README.md" in out["attention"], _v)
check("E2 each verdict carries what it was read from (the evidence)",
      (out["files"][0].get("last_review") or {}).get("date") == "2026-11-01"
      and out["files"][0].get("commits_since") == 1, out["files"][0])
_OK = {"threshold": 10,
       "files": [{"path": "docs/ok.md", "stamped": True, "stamp_commit": "ccc"}],
       "commits_since": {"docs/ok.md": 1},
       "reviews": {"docs/ok.md": {"to_commit": "ccc", "date": "2026-12-01"}}}
check("E3 no files at all is `no-files`, not a silent fresh", D.audit({})["verdict"] == "no-files")
check("E4 a clean set is `fresh`", D.audit(_OK)["verdict"] == "fresh")
check("E5 a malformed register is `attention`, never green",
      D.audit({**_OK, "register_bad": 2})["verdict"] == "attention")

print("---")
ok = sum(results)
print("doc-review-checker-pin: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
