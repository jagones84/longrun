#!/usr/bin/env python3
"""aaa3d4e2d948 (RED) — argument filters accept a glob, not only an exact string.

`registry.argument_filter_hit` (P1/N3, 959c3b20911c) compared every `match` pair with
`str(args) == str(expected)`. That makes a shell rule almost useless: `shell.exec`
takes a whole `command` string, so an operator could gate only ONE literal
command, never a class of them. OpenCode's "glob bash rules" express exactly
that, so the pair comparison is generalised here:

  * a pattern with NO glob metacharacter (`*`, `?`, `[`) keeps the original
    EXACT comparison — every filter already in a policy behaves identically;
  * a pattern that carries one is matched with `fnmatch.fnmatchcase`
    (case-sensitive, like the exact compare it generalises).

Backward-compatibility is pinned (A1/A7): the 959c3b20911c contract — a literal never
matches a longer string — must survive. Deterministic: no model, no network,
no server. Run: python3 tests/acceptance/aaa3d4e2d948_arg_filter_glob.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _repo(start):
    p = start
    while True:
        if os.path.isdir(os.path.join(p, "src", "longrun")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            raise SystemExit("repository root not found from %s" % start)
        p = parent


REPO = _repo(HERE)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


af = getattr(registry, "argument_filter_hit", None)
am = getattr(registry, "_arg_matches", None)

# ---- A: the pair comparator ------------------------------------------------
if callable(af) and callable(am):
    # A1 — a literal with no metacharacter stays EXACT (959c3b20911c contract).
    check("A1 literal pattern is not a glob",
          am("/etc/passwdx", "/etc/passwd") is False
          and am("/etc/passwd", "/etc/passwd") is True)
    # A2 — a trailing `*` matches any suffix (`git *` names every git call).
    check("A2 trailing star matches a shape",
          am("git status", "git *") is True
          and am("gitx status", "git *") is False)
    # A3 — a leading `*` matches any prefix (`* --force` catches the flag).
    check("A3 leading star matches a suffix flag",
          am("rm -rf --force", "* --force") is True
          and am("rm -rf", "* --force") is False)
    # A4 — `?` matches exactly one character.
    check("A4 question mark matches one char",
          am("git status", "git ?tatus") is True
          and am("git sstatus", "git ?tatus") is False)
    # A5 — a character class is honoured.
    check("A5 character class is honoured",
          am("git status", "git [sx]tatus") is True
          and am("git ytatus", "git [sx]tatus") is False)
    # A6 — a bare `*` matches anything (including the empty string).
    check("A6 bare star matches anything",
          am("rm -rf /", "*") is True and am("", "*") is True)
    # A7 — fnmatch is CASE-SENSITIVE (like the exact compare it generalises).
    check("A7 glob is case-sensitive",
          am("git status", "GIT *") is False and am("GIT status", "GIT *") is True)
else:
    for n in ("A1", "A2", "A3", "A4", "A5", "A6", "A7"):
        check(n, False, "argument_filter_hit/_arg_matches missing")

# ---- B: the filter over the pair comparator --------------------------------
if callable(af):
    # B1 — a glob decision fires; a non-shape is silent.
    filt = [{"match": {"command": "rm -rf *"}, "decision": "denied"}]
    check("B1 glob decision fires",
          af(filt, {"command": "rm -rf /"}) == "denied")
    check("B2 non-shape is silent",
          af(filt, {"command": "ls -la"}) is None)
    # B3 — ALL pairs must match (two keys, one a glob).
    filt2 = [{"match": {"command": "git *", "cwd": "/repo/*"}, "decision": "required"}]
    check("B3 all pairs must match",
          af(filt2, {"command": "git push", "cwd": "/repo/x"}) == "required"
          and af(filt2, {"command": "git push", "cwd": "/tmp/x"}) is None)
    # B4 — first matching filter wins; a literal still works beside a glob.
    filt3 = [{"match": {"action": "evolve"}, "decision": "required"},
             {"match": {"action": "*"}, "decision": "denied"}]
    check("B4 first matching filter wins",
          af(filt3, {"action": "evolve"}) == "required"
          and af(filt3, {"action": "other"}) == "denied")
else:
    for n in ("B1", "B2", "B3", "B4"):
        check(n, False, "argument_filter_hit missing")

# ---- C: end-to-end through classify() with a glob rule ---------------------
try:
    real_spec = registry.tool_spec
    real_cfg = registry.load_config

    def _fake_spec(name, ext_snapshot=None, mtx_snapshot=None):
        s = real_spec(name, ext_snapshot, mtx_snapshot)
        if name == "shell.exec" and isinstance(s, dict):
            s = dict(s, enabled=True, approval="auto", auto_approve=[], deny=[],
                     rate_limit=None,
                     argument_filters=[{"match": {"command": "rm -rf *"},
                                        "decision": "denied"},
                                       {"match": {"command": "git *"},
                                        "decision": "required"}])
        return s

    registry.tool_spec = _fake_spec
    registry.load_config = lambda reload=False: {"approvals": {"mode": "normal"},
                                                 "tools": {}}
    try:
        d1, r1 = registry.classify("shell.exec", {"command": "rm -rf /"})
        d2, r2 = registry.classify("shell.exec", {"command": "git push"})
        d3, r3 = registry.classify("shell.exec", {"command": "ls -la"})
        check("C1 glob forces a deny through classify()",
              d1 == "denied" and "argument_filter" in r1, "%r %r" % (d1, r1))
        check("C2 glob forces an approval through classify()",
              d2 == "required" and "argument_filter" in r2, "%r %r" % (d2, r2))
        check("C3 a call matching no glob is untouched",
              d3 == "auto", "%r %r" % (d3, r3))
    finally:
        registry.tool_spec = real_spec
        registry.load_config = real_cfg
except Exception as e:  # noqa: BLE001
    for n in ("C1", "C2", "C3"):
        check(n, False, "harness error: %s" % e)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
