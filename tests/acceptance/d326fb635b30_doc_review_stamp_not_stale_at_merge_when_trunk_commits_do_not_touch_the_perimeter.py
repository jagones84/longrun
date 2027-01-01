#!/usr/bin/env python3
"""d326fb635b30 — a Doc Keeper round must not land already stale.

Autodebug 20270101-0450 (measured): three rounds landed and
`docs.review_overdue` returned within minutes each time, because
`commits_since` counted EVERY commit past the round's base — including
other sessions' merges that never touched the doc-review perimeter.
Right after the J108 merge: stamp=4bd03d4a commits_since=15 (threshold
10) for all 16 perimeter files, two minutes later 22.

Contract pinned here (option: count perimeter-touching commits):
  A a stamp N>threshold commits behind HEAD, where none of those commits
    touches the perimeter, still reads `current` right after the merge;
  B commits that DO touch the perimeter still count — enough of them
    makes the doc `stale` again (the check is not weakened);
  C an unmeasurable base still reads None (never a silent 0).

Deterministic: builds a throwaway git repo, no server/model/network.
Run: python3 tests/acceptance/d326fb635b30_doc_review_stamp_not_stale_at_merge_when_trunk_commits_do_not_touch_the_perimeter.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def git(cwd, *args):
    p = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True,
                       text=True, timeout=60)
    assert p.returncode == 0, (args, p.stdout, p.stderr)
    return p.stdout.strip()


def write(cwd, rel, text):
    path = os.path.join(cwd, rel)
    os.makedirs(os.path.dirname(path) or cwd, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def commit_all(cwd, msg):
    git(cwd, "add", "-A")
    git(cwd, "commit", "-q", "-m", msg)
    return git(cwd, "rev-parse", "--short", "HEAD")


def main():
    from longrun.core import docreview

    tmp = tempfile.mkdtemp(prefix="docreview-pin-")
    git(tmp, "init", "-q")
    git(tmp, "config", "user.email", "pin@example.invalid")
    git(tmp, "config", "user.name", "pin")
    git(tmp, "config", "commit.gpgsign", "false")

    # The review contract, in the temp repo's own config (its ONE home).
    write(tmp, "config/docs.yaml", (
        "arch_staleness:\n"
        "  threshold_commits: 20\n"
        "  files:\n"
        "    - docs/ARCHITECTURE.md\n"
        "    - docs/diagrams/longrun-architecture-inventory.html\n"
        "doc_review:\n"
        "  threshold_commits: 10\n"
        "  register: docs/reviews.jsonl\n"
        "  generated:\n            - docs/diagrams/longrun-architecture-inventory.html\n"
        "  files:\n"
        "    - docs/ARCHITECTURE.md\n"
        "    - docs/diagrams/longrun-architecture-inventory.html\n"
        "    - README.md\n"))
    write(tmp, "docs/ARCHITECTURE.md", "# Arch\n\n<!-- arch-stamp: commit=BASE date=2027-01-01 -->\n")
    write(tmp, "README.md", "# Readme\n")
    write(tmp, "docs/diagrams/longrun-architecture-inventory.html", "gen0\n")
    write(tmp, "src/code.py", "x = 1\n")
    base = commit_all(tmp, "base")

    # The round: covering entries + stamp at the base commit, landed in
    # one round commit (as a merged round does). That commit itself
    # touches the perimeter, so the counted distance after it is 1.
    write(tmp, "docs/ARCHITECTURE.md",
          "# Arch\n\n<!-- arch-stamp: commit=%s date=2027-01-01 -->\n" % base)
    entry = docreview.make_entry("docs/ARCHITECTURE.md", base, base,
                                 "verified", note="round at base", by="pin")
    docreview.append_entry(tmp, entry)
    entry2 = docreview.make_entry("README.md", base, base,
                                  "verified", note="round at base", by="pin")
    docreview.append_entry(tmp, entry2)
    commit_all(tmp, "round stamp")

    # 15 trunk commits that touch NOTHING in the perimeter (other sessions).
    for i in range(15):
        write(tmp, "src/code.py", "x = %d\n" % (i + 2))
        write(tmp, "docs/diagrams/longrun-architecture-inventory.html", "gen%d\n" % i)
        commit_all(tmp, "trunk %d" % i)

    st = docreview.status(tmp)
    verdicts = {f["path"]: f["verdict"] for f in st["files"]}
    since = {f["path"]: f["commits_since"] for f in st["files"]}
    check("A1 15 non-perimeter commits past the stamp do NOT stale the doc",
          verdicts.get("docs/ARCHITECTURE.md") == "current", (verdicts, since))
    check("A2 the perimeter-touching count is 1 (the round commit, not the raw 16)",
          since.get("docs/ARCHITECTURE.md") == 1, since)
    check("A3 a perimeter-only file with no perimeter commits is current too",
          verdicts.get("README.md") == "current", (verdicts, since))

    # B: commits that DO touch the perimeter still count toward staleness.
    for i in range(11):
        write(tmp, "README.md", "# Readme %d\n" % i)
        commit_all(tmp, "perimeter %d" % i)
    st2 = docreview.status(tmp)
    verdicts2 = {f["path"]: f["verdict"] for f in st2["files"]}
    since2 = {f["path"]: f["commits_since"] for f in st2["files"]}
    check("B1 11 perimeter-touching commits DO stale the doc (check not weakened)",
          verdicts2.get("README.md") == "stale", (verdicts2, since2))
    check("B2 the counted distance is the perimeter count (11 + the round commit)",
          since2.get("README.md") == 12, since2)

    # C: an unmeasurable base stays None, never a silent 0.
    check("C1 a base not on HEAD history maps to None",
          docreview.commits_map(tmp, {"docs/ARCHITECTURE.md": "deadbee0"})[
              "docs/ARCHITECTURE.md"] is None)

    print("---")
    print("doc-review-stamp-not-stale-at-merge: %d/%d PASS"
          % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
