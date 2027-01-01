#!/usr/bin/env python3
"""battery_reuse — find a completed battery run that measured THIS tree.

Churn diagnosis 2027-01-01: verification results were never reused per
tree — 31 battery launches that day produced 6 completed summaries;
agents re-ran the full gate on unchanged trees and adjudicated reds
from trees that had already moved. Tree provenance (tree=/tree_end=
in the summary) landed with the pin-design mandate; this helper is
the half that ACTS on it.

A stored run is reusable iff ALL of these hold:
  * its summary records tree == the requested tree (exact string);
  * it has NO tree_end field (the tree did not move while it ran);
  * its sel == the requested selection key (the env flags that decide
    what runs: full/fast, test selection, UI guard, worker phase);
  * the requested tree is a clean sha (no "+dirty", not "unknown").

Legacy runs (no sel field) are never reused: their selection cannot
be proven identical to the request.

Usage: battery_reuse.py <results_dir> <tree> <sel>
Prints "<run_dir>\t<fail>" for the newest reusable run; exit 1 if none.
"""
import os
import re
import sys

MAX_SCAN = 80
FIELD_RE = re.compile(r"(\w+)=([^\s]+)")


def parse_summary(text):
    fields = {}
    for line in (text or "").splitlines():
        if line.startswith("date="):
            fields.update(dict(FIELD_RE.findall(line)))
    return fields


def find_reusable(results_dir, tree, sel):
    if not tree or tree == "unknown" or "+dirty" in tree:
        return None
    try:
        names = sorted(os.listdir(results_dir), reverse=True)
    except OSError:
        return None
    scanned = 0
    for name in names:
        if scanned >= MAX_SCAN:
            break
        run_dir = os.path.join(results_dir, name)
        summary = os.path.join(run_dir, "summary.txt")
        if not os.path.isfile(summary):
            continue
        scanned += 1
        try:
            with open(summary, encoding="utf-8", errors="replace") as fh:
                fields = parse_summary(fh.read())
        except OSError:
            continue
        if fields.get("tree") != tree:
            continue
        if "tree_end" in fields:
            continue
        if fields.get("sel") != sel:
            continue
        try:
            fail = int(fields.get("fail", "0"))
        except ValueError:
            continue
        return run_dir, fail
    return None


def main(argv):
    if len(argv) != 4:
        return 2
    hit = find_reusable(argv[1], argv[2], argv[3])
    if hit is None:
        return 1
    print("%s\t%d" % hit)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
