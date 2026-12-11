#!/usr/bin/env python3
"""ffcf6b321075 — git cherry_pick on a merge commit names parents and accepts mainline

WHY: image-1 defect — git.cherry_pick on a merge SHA returned raw git stderr
("is a merge but no -m option was given"), giving the LLM no re-call. The tool
now accepts mainline and names the parents + the exact re-call.
"""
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


def git(cwd, *argv):
    p = subprocess.run(["git", "-C", cwd] + list(argv), capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return p


from longrun.core import repogit
from longrun.tools import registry as reg

# G1: merge without mainline fails ACTIONABLY (names MERGE + parents + re-call).
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q"); git(d, "config", "user.email", "t@t.t"); git(d, "config", "user.name", "t")
    git(d, "checkout", "-qb", "master")
    open(os.path.join(d, "a.txt"), "w").write("a\n"); git(d, "add", "."); git(d, "commit", "-qm", "base")
    git(d, "checkout", "-qb", "side")
    open(os.path.join(d, "b.txt"), "w").write("b\n"); git(d, "add", "."); git(d, "commit", "-qm", "side")
    git(d, "checkout", "-q", "master")
    git(d, "merge", "--no-ff", "-m", "merge-side", "side", "-q")
    merge_sha = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-qb", "target", "HEAD~1")
    r = repogit.cherry_pick(d, merge_sha)
    check("G1 merge without mainline fails with actionable MERGE+parents+re-call",
          r.get("ok") is False and "MERGE" in (r.get("error") or "")
          and "mainline:1" in (r.get("error") or "")
          and "no -m option" not in (r.get("error") or ""),
          repr(r.get("error")))

# G2: same merge WITH mainline:1 succeeds.
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q"); git(d, "config", "user.email", "t@t.t"); git(d, "config", "user.name", "t")
    git(d, "checkout", "-qb", "master")
    open(os.path.join(d, "a.txt"), "w").write("a\n"); git(d, "add", "."); git(d, "commit", "-qm", "base")
    git(d, "checkout", "-qb", "side")
    open(os.path.join(d, "b.txt"), "w").write("b\n"); git(d, "add", "."); git(d, "commit", "-qm", "side")
    git(d, "checkout", "-q", "master")
    git(d, "merge", "--no-ff", "-m", "merge-side", "side", "-q")
    merge_sha = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-qb", "target2", "HEAD~1")
    r = repogit.cherry_pick(d, merge_sha, mainline=1)
    check("G2 merge WITH mainline:1 applies", r.get("ok") is True, repr(r))

# G3: normal (non-merge) commit still works with no mainline (no behaviour change).
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q"); git(d, "config", "user.email", "t@t.t"); git(d, "config", "user.name", "t")
    open(os.path.join(d, "a.txt"), "w").write("a\n"); git(d, "add", "."); git(d, "commit", "-qm", "base")
    open(os.path.join(d, "b.txt"), "w").write("b\n"); git(d, "add", "."); git(d, "commit", "-qm", "second")
    plain = git(d, "rev-parse", "HEAD").stdout.strip()
    git(d, "checkout", "-qb", "tgt", "HEAD~1")
    r = repogit.cherry_pick(d, plain)
    check("G3 plain commit without mainline still applies", r.get("ok") is True, repr(r))

# G4: bad mainline is a clean validation error, never a git passthrough.
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q"); git(d, "config", "user.email", "t@t.t"); git(d, "config", "user.name", "t")
    open(os.path.join(d, "a.txt"), "w").write("a\n"); git(d, "add", "."); git(d, "commit", "-qm", "base")
    sha = git(d, "rev-parse", "HEAD").stdout.strip()
    r = repogit.cherry_pick(d, sha, mainline="x")
    check("G4 bad mainline is a validation error",
          r.get("ok") is False and "mainline" in (r.get("error") or "").lower(), repr(r.get("error")))

# G5: schema advertises mainline as OPTIONAL (required stays [sha]).
sch, _, _, _ = reg.resolved_schema("git.cherry_pick", external=False)
check("G5 schema has mainline property, required stays [sha]",
      isinstance(sch, dict) and "mainline" in (sch.get("properties") or {})
      and list(sch.get("required") or []) == ["sha"],
      repr((sch.get("required") if isinstance(sch, dict) else None)))

# G6: description tells the model about merge+mainline.
desc = ""
try:
    desc = str(reg._SUBTOOL_GUIDANCE.get("git.cherry_pick", ""))
except Exception:
    desc = ""
check("G6 guidance names MERGE + mainline", "MERGE" in desc and "mainline" in desc, repr(desc[:120]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
