#!/usr/bin/env python3
"""arch_staleness — is the architecture documentation stale?

Reads the file set + threshold from config/docs.yaml
(config leaves: arch_staleness.threshold_commits, arch_staleness.files),
extracts each file's
`arch-stamp: commit=<sha> date=<YYYY-MM-DD>` line, measures how many commits
HEAD is ahead of that stamp (`git rev-list --count <stamp>..HEAD`), and asks
the pure checker `longrun.harness.checks.arch_staleness` for the verdict.

The same config file carries the `doc_review` section — the review threshold,
the perimeter, the register path and the Doc Keeper cadence — read by
`scripts/doc_review.py` / `longrun.core.docreview`, which decide whether a stamp
may ADVANCE (a date needs the review entry behind it; this tool only measures
distance). One file, two freshness questions.

Usage: python3 scripts/arch_staleness.py [--json]
Exit: 0 fresh · 1 stale (update due) · 2 attention (missing/unknown stamp).
Report-only: never edits a file. Refresh procedure: skill `architecture-docs`.
"""
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

STAMP_RE = re.compile(r"arch-stamp:\s*commit=([0-9a-fA-F]+)\s+date=(\d{4}-\d{2}-\d{2})")


def load_config():
    try:
        import yaml
        with open(os.path.join(REPO, "config", "docs.yaml"), encoding="utf-8") as f:
            cfg = (yaml.safe_load(f) or {}).get("arch_staleness") or {}
    except Exception:
        cfg = {}
    # 2026-12-19 (evolve.review finding, verified): the int() sat OUTSIDE the
    # guard — a malformed threshold crashed with a traceback instead of
    # degrading to the default the checker promises.
    try:
        thr = int(cfg.get("threshold_commits", 20))
    except (TypeError, ValueError):
        thr = 20
    return thr, list(cfg.get("files") or [])


def read_stamp(rel):
    try:
        with open(os.path.join(REPO, rel), encoding="utf-8", errors="replace") as f:
            head = f.read(20000)
    except OSError:
        return "", ""
    m = STAMP_RE.search(head)
    return (m.group(1), m.group(2)) if m else ("", "")


def commits_since(stamp):
    if not stamp:
        return None
    r = subprocess.run(["git", "rev-list", "--count", f"{stamp}..HEAD"],
                       cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        return int(r.stdout.strip())
    except ValueError:
        return None


def main():
    threshold, files = load_config()
    entries, counts = [], {}
    for rel in files:
        stamp, date = read_stamp(rel)
        entries.append({"path": rel, "stamp_commit": stamp, "stamp_date": date})
        counts[rel] = commits_since(stamp)
    from longrun.harness.checks import arch_staleness
    out = arch_staleness.audit({"files": entries, "commits_since": counts,
                                "threshold": threshold})
    if "--json" in sys.argv:
        print(json.dumps(out, indent=2))
    else:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                              capture_output=True, text=True).stdout.strip()
        print(f"arch_staleness: HEAD={head} threshold={out['threshold']} commits")
        for f in out["files"]:
            print(f"  {f['verdict']:<16} {f['path']}  stamp={f['stamp_commit'] or '-'}"
                  f" ({f['stamp_date'] or '-'})  commits_since={f['commits_since']}")
        print(f"verdict: {out['verdict']}"
              + (" — docs stale, update due" if out["verdict"] == "stale" else ""))
    return {"fresh": 0, "stale": 1}.get(out["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
