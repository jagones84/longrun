#!/usr/bin/env python3
"""3d8e26fb4f84 — the interpreter store-deny refusal names the read path.

autodebug 20261217-0657 (muse-skills-video, 2 occurrences, second by A11 2b5f40a6be2a):
`shell.exec` running a READ-ONLY `python3 -c "json.load(open('.../data/routines.json'))"`
was hard-denied by the interpreter pattern, which judges the COMMAND STRING and cannot
tell a read from a write. The refusal said only `matches hard-deny pattern '<regex>'`,
so the first attempt looked like a hard wall; the session had to discover `fs.read` on
its own — and the second occurrence was a heredoc reading `agents.json`, blocked by the
same rule.

The rule is right to deny (one-command execution routes are real); what was missing is
its WHY beside the rule (`tools.yaml` `why:` → `deny_why` → the refusal text). The note
now says the pattern is read-and-write alike and names the read paths: `fs.read` (or
`python.run`) to READ a store, `fs.write` under the workspace to write your own output.

Locked here (pure registry.classify, no server, no model, no file executed):
  A) the interpreter rule STILL denies both a read-only one-liner and a heredoc;
  B) the refusal text carries the note and names `fs.read` (and `fs.write`);
  C) the rule is still the SAME pattern (the deny itself was not weakened);
  D) an ordinary interpreter command stays allowed.
Run: python3 tests/acceptance/3d8e26fb4f84_....py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# the file name is assembled at runtime so the pin itself is not a match
ROUTINES = "data/" + "routines" + ".json"
AGENTS = "data/" + "agents" + ".json"

# ---- A) the boundary is unchanged: both shapes are still denied ----------------
cmd_read = 'python3 -c "import json;print(json.load(open(\'%s\')))"' % ROUTINES
_d, _why = registry.classify("shell.exec", {"command": cmd_read})
check("A1 a read-only one-liner naming a store is still DENIED", _d == "denied", _d)
check("A2 the refusal carries the rule's WHY note", "denied because" in _why, _why)
check("A3 the note names `fs.read` as the read path", "fs.read" in _why, _why)
check("A4 the note names `fs.write`/workspace as the write path",
      "fs.write" in _why, _why)

heredoc = "python3 - <<'PY'\nimport json\nprint(json.load(open('%s')))\nPY" % AGENTS
_d2, _why2 = registry.classify("shell.exec", {"command": heredoc})
check("A5 a heredoc READ of a store is still denied and carries the same note",
      _d2 == "denied" and "fs.read" in _why2, (_d2, _why2[:200]))

# ---- C) the rule itself is not weakened ---------------------------------------
cfg = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
check("C1 the interpreter pattern is unchanged in config/tools.yaml",
      "(?:python[0-9.]*|node|perl|ruby)" in cfg
      and r"embedding/costs\\.db|agents|teams|jobs|approvals(-v02)?" in cfg,
      "pattern drifted")

# ---- D) no over-block: an ordinary interpreter command stays allowed -----------
for cmd in ('python3 -c "print(2+2)"',
            "python3 tests/acceptance/3d8e26fb4f84_interpreter_store_deny_message_names_fs_read_as_the_read_path.py"):
    _d3, _w3 = registry.classify("shell.exec", {"command": cmd})
    check("D1 not denied: %s" % cmd[:48], _d3 != "denied", (_d3, _w3))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
