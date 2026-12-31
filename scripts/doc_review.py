#!/usr/bin/env python3
"""doc_review — the ONE CLI for the documentation revision mechanism.

The stale-freshness defect it answers (operator, 2026-12-31): the architecture
generator rewrote the `arch-stamp` date of every document to today while the
content was neither regenerated nor re-read. A stamp is a CLAIM ("this document
was revised against the code at this commit"), so it may advance only with the
review entry that backs it (`docs/reviews.jsonl`).

Commands (all read/write the checkout given by --repo, default: this clone):

  status [--json]      the drift verdict per file: how far the code moved past
                       the last REAL review, and who is overdue. Exit 0 fresh,
                       1 attention/overdue, 2 a stamp with no review behind it.
  plan [--json]        what a review round must READ: for each due file, the
                       commit range to examine plus the changed paths in it.
  record --file F --outcome updated|verified|deferred [--from C] [--to C]
         [--note TEXT] [--by WHO]
                       append the review entry: the range examined, the
                       outcome, the date. `--to` defaults to HEAD.
  stamp [--commit C] [--dry-run]
                       advance the stamps HONESTLY — generated files freely,
                       every other file only against its entry. Files without
                       one are refused BY NAME; nothing else is touched.

Usage: python3 scripts/doc_review.py status
Reference: skill `architecture-docs` §Review, docs/ARCHITECTURE.md §Doc review.
"""
import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import docreview  # noqa: E402  (after the sys.path seam)

#: Prefixes a reviewer must read for a document about the running system. Kept
#: here (not in config) because it describes the CODE layout, which the docs
#: describe; the per-file commit range itself comes from the register.
AREAS = ("src/", "webui/", "config/", "scripts/", "tests/", "docs/")


def _git(repo, args):
    p = subprocess.run(["git"] + list(args), cwd=repo, capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def _range_for(cfg, repo, rel, rec):
    """(base, head) a review of `rel` must read: the last REAL review to HEAD."""
    base = (rec or {}).get("to_commit") or ""
    if rel in set(cfg["stamped"]):
        stamp, _d = docreview.stamp_of(docreview.read_text(os.path.join(repo, rel)) or "")
        base = stamp or base
    return base, docreview.head_commit(repo)


def _changed(repo, base, head, limit=8):
    if not base:
        return []
    out = _git(repo, ["diff", "--name-only", "%s..%s" % (base, head), "--"] + list(AREAS))
    rows = [r for r in out.splitlines() if r.strip()]
    return rows[:limit] + (["(+%d more)" % (len(rows) - limit)] if len(rows) > limit else [])


def cmd_status(args, out):
    st = docreview.status(args.repo)
    if args.json:
        print(json.dumps(st, indent=2))
    else:
        print("doc_review: HEAD=%s threshold=%d commits  register=%s"
              % (st["head"], st["threshold"], st["register"]))
        for f in st["files"]:
            rv = f["last_review"] or {}
            seen = ("%s/%s" % (rv.get("date"), rv.get("outcome"))) if rv else "never"
            if not rv and f.get("deferred"):
                seen = "deferred %s" % (f["deferred"].get("date") or "?")
            print("  %-16s %-34s stamp=%s (%s)  last_review=%-22s commits_since=%s"
                  % (f["verdict"], f["path"], f["stamp_commit"] or "-",
                     f["stamp_date"] or "-", seen,
                     f["commits_since"] if f["commits_since"] is not None else "?"))
        if st["excluded"]:
            print("  excluded by config (not in the perimeter):")
            for e in st["excluded"]:
                print("    %s — %s" % (e["path"], e["why"] or "no reason given"))
        print("verdict: %s%s" % (st["verdict"], " — a stamp has no review behind it"
                                 if st["verdict"] == "defect" else ""))
    out["st"] = st


def cmd_plan(args, out):
    st = docreview.status(args.repo)
    cfg = docreview.load_config(args.repo)
    recs, _bad = docreview.read_register(args.repo)
    due = [f for f in st["files"]
           if f["verdict"] in ("stale", "never-reviewed", "unreviewed-stamp",
                               "missing-stamp", "unknown-distance")]
    rows = []
    for f in due:
        rec = next((r for r in reversed(recs) if r.get("file") == f["path"]), None)
        base, head = _range_for(cfg, args.repo, f["path"], rec)
        rows.append({"path": f["path"], "verdict": f["verdict"], "base": base,
                     "head": head,
                     "commits_since": f["commits_since"],
                     "read_these": _changed(args.repo, base, head)})
    if args.json:
        print(json.dumps({"head": st["head"], "due": rows}, indent=2))
    else:
        print("doc_review plan: %d file(s) to review at HEAD=%s" % (len(rows), st["head"]))
        for r in rows:
            print("  %s  [%s]  read %s..%s (%s commits)"
                  % (r["path"], r["verdict"], r["base"] or "root", r["head"],
                     r["commits_since"] if r["commits_since"] is not None else "?"))
            for p in r["read_these"]:
                print("      %s" % p)
        if not rows:
            print("  nothing due — every file has a review covering its stamp")
    out["plan"] = rows


def cmd_record(args, out):
    cfg = docreview.load_config(args.repo)
    recs, _bad = docreview.read_register(args.repo)
    prev = next((r for r in reversed(recs) if r.get("file") == args.file), None)
    base, head = _range_for(cfg, args.repo, args.file, prev)
    entry = docreview.make_entry(args.file, args.from_commit or base,
                                 args.to_commit or head, args.outcome,
                                 note=args.note or "", by=args.by)
    if args.dry_run:
        print(json.dumps(entry, indent=2))
        return
    docreview.append_entry(args.repo, entry)
    print("doc_review: recorded %s %s %s..%s" % (entry["file"], entry["outcome"],
                                                 entry["from_commit"] or "root",
                                                 entry["to_commit"]))
    out["entry"] = entry


def cmd_stamp(args, out):
    head = args.commit or docreview.head_commit(args.repo)
    import datetime
    res = docreview.stamp_set(args.repo, head, datetime.date.today().isoformat())
    if args.dry_run:
        cfg = docreview.load_config(args.repo)
        recs, _bad = docreview.read_register(args.repo)
        from longrun.harness import doc_review as _c
        res = {"stamped": [], "refused": []}
        for rel in cfg["files"]:
            if rel not in set(cfg["stamped"]) | set(cfg["generated"]):
                continue
            ok, why = _c.stamp_allowed(rel, head, recs,
                                       generated=rel in cfg["generated"])
            res["stamped" if ok else "refused"].append(rel if ok else
                                                       {"path": rel, "reason": why})
    print("doc_review: stamp %s — advanced %d, refused %d"
          % (head, len(res["stamped"]), len(res["refused"])))
    for rel in res["stamped"]:
        print("  stamped %s" % rel)
    for r in res["refused"]:
        print("  REFUSED %s — %s" % (r["path"], r["reason"]))
    out["stamp"] = res


def main(argv):
    p = argparse.ArgumentParser(prog="doc_review", description=__doc__.split("\n")[0])
    p.add_argument("--repo", default=REPO)
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    # `--json` is accepted BOTH ways (`status --json`, `--json status`): the
    # subcommand spelling is what a reader types, so it must work; SUPPRESS keeps
    # the top-level value when the subcommand did not set it.
    _st = sub.add_parser("status")
    _st.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    _pl = sub.add_parser("plan")
    _pl.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    r = sub.add_parser("record")
    r.add_argument("--file", required=True)
    r.add_argument("--outcome", required=True, choices=list(docreview.OUTCOMES))
    r.add_argument("--from", dest="from_commit", default="")
    r.add_argument("--to", dest="to_commit", default="")
    r.add_argument("--note", default="")
    r.add_argument("--by", default="doc-keeper")
    r.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("stamp")
    s.add_argument("--commit", default="")
    s.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    out = {}
    try:
        {"status": cmd_status, "plan": cmd_plan, "record": cmd_record,
         "stamp": cmd_stamp}[args.cmd](args, out)
    except ValueError as exc:
        print("doc_review: %s" % exc, file=sys.stderr)
        return 2
    if args.cmd == "status":
        v = out["st"].get("verdict")
        return {"fresh": 0, "attention": 1, "stale": 1}.get(v, 2)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
