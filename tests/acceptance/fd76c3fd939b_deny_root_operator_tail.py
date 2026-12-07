#!/usr/bin/env python3
"""fd76c3fd939b (RED) — the root-delete hard-deny survives a shell operator after the path.

The shipped `shell.exec` `rm` rule ended with a POSITIVE tail `(?=\\s|$)` — the
root had to be followed by whitespace or end-of-string. So a root glued to any
shell operator reached the filesystem root and executed: `rm -rf /;echo`,
`rm -rf /|cat`, `rm -rf /&&ls`, and the substitution forms `$(rm -rf /*) x` /
backtick (the root followed by `)` / backtick). A hard deny is the ONLY gate that
survives `approvals.mode=full`.

A NEGATIVE tail `(?![\\w./-])` (the root is not followed by a path character)
catches every operator while still ignoring a real path (`rm -rf /tmp/x`).

Contract:
  A) every operator/`..`/substitution spelling of a recursive+force root delete is
     denied;
  B) ordinary work is untouched (`/tmp/scratch`, `./build`, a plain file, a real
     absolute path);
  C) the classic spellings (27012381a7ad) still denied.

Deterministic: temp data dir, no shell executed, no model, no server, no network.
Run: python3 tests/acceptance/fd76c3fd939b_deny_root_operator_tail.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1369-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def denied(cmd):
    d, r = REG.classify("shell", {"command": cmd})
    return d == "denied" and "hard-deny" in r


def open_(cmd):
    d, r = REG.classify("shell", {"command": cmd})
    return not (d == "denied" and "hard-deny" in r)


# ---- A: operator / substitution spellings of a root delete ------------------
for label, cmd in [
    ("semicolon", "rm -rf /;echo"),
    ("pipe", "rm -rf /|cat"),
    ("and", "rm -rf /&&ls"),
    ("subshell paren", "rm -rf /)x"),
    ("or", "rm -rf /||echo hi"),
    ("redirect", "rm -rf />/dev/null"),
    ("in substitution", "A=$(rm -rf /*) x"),
    ("in backticks", "A=`rm -rf /` x"),
    ("parent", "rm -rf /.."),
]:
    check("A %s is hard-denied" % label, denied(cmd), cmd)

# ---- B: ordinary work is not denied ----------------------------------------
for label, cmd in [
    ("scratch", "rm -rf /tmp/scratch"),
    ("relative", "rm -rf ./build"),
    ("plain file", "rm file.txt"),
    ("recursive only", "rm -r ./old"),
    ("real absolute path", "rm -rf /var/log/old"),
    ("subdir", "rm -rf /tmp/a/b/c"),
]:
    check("B %s is not hard-denied" % label, open_(cmd), cmd)

# ---- C: the classic spellings still denied (27012381a7ad guard) --------------------
for label, cmd in [
    ("literal", "rm -rf /"),
    ("glob", "rm -rf /*"),
    ("reversed", "rm -fr /"),
    ("no-preserve-root", "rm -rf --no-preserve-root /"),
]:
    check("C %s still denied" % label, denied(cmd), cmd)

ok = sum(RESULTS)
print("\nv1369: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
