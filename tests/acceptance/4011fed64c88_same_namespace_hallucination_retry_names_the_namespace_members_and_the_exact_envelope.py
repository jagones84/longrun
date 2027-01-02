#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (same-namespace hallucination retry names the namespace members and the exact envelope) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""4011fed64c88 — same-namespace hallucination retry names the namespace members and the exact envelope

WHY: measured 2026-12-09 (session `architect`, operator screenshot): the model sent
`{"action":"tool","tool":"shell.acceptance","args":{"path":"tests/acceptance/….py"}}`
right after running the same file via `shell.exec`. The retry answered only
"Did you mean: shell.exec ?" plus the generic registry tutorial — it never said
`shell.exec` needs `{"command": …}`, not `{"path": …}`, so the model burned a second
round (often a `self.tools` lookup) to learn what one line could have taught.

Run: python3 tests/acceptance/4011fed64c88_same_namespace_hallucination_retry_names_the_namespace_members_and_the_exact_envelope.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="retry-ns-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SHOT = {"action": "tool", "tool": "shell.acceptance",
        "args": {"path": "tests/acceptance/447f3313e17f_appearance_theme.py"}}
_note = A._invalid_action_note(SHOT)
check("G1 the screenshot case names the real member, not a bare guess",
      "`shell.exec`" in _note and "does not exist" in _note, _note[:300])
check("G2 it gives the exact envelope with the REQUIRED arg",
      '{"action":"tool","tool":"shell.exec","args":{"command"' in _note, _note[:500])
check("G3 it calls out the arg mismatch ({path} is not shell.exec input)",
      "NOT `shell.exec`" in _note and "{path}" in _note, _note[-500:])
check("G4 it gives the concrete rerun for a .py path",
      "python3 tests/acceptance/447f3313e17f_appearance_theme.py" in _note, _note[-300:])
check("G5 the generic tutorial is skipped when the tool IS identified (context saved)",
      "Do not guess a name or an argument" not in _note, _note[-300:])
check("G6 the old bare guess is gone for this case",
      "Did you mean" not in _note, _note[:500])

# ---- regressions: every other retry shape keeps its contract ----
_web = A._invalid_action_note({"action": "tool", "tool": "web"})
check("R1 a cross-namespace unknown keeps near-misses AND the tutorial",
      "Did you mean" in _web and "Do not guess a name or an argument" in _web,
      _web[:300])
_bare = A._invalid_action_note({"path": "/tmp/x.py",
                                "edits": [{"search": "a", "replace": "b"}]})
check("R2 a bare argument object still names its tool with no tutorial",
      "ARGUMENTS of `fs.edit`" in _bare
      and "Do not guess a name or an argument" not in _bare, _bare[:300])
_env = A._invalid_action_note({"action": "tool", "tool": "tool__write",
                               "args": {"path": "x.py", "content": "hi"}})
check("R3 the envelope-key hallucination keeps its own correction",
      "ENVELOPE KEY" in _env and "`fs.write`" in _env, _env[:300])
_none = A._invalid_action_note({"action": "tool", "tool": "flurble",
                                "args": {"zzz": 1}})
check("R4 total miss still offers the discovery route",
      "Do not guess a name or an argument" in _none, _none[:300])
check("R5 _tool_near_misses keeps the prefix rule (no always-true clause)",
      "n.split(\".\")[0] == n.split(\".\")[0]" not in
      open(os.path.join(REPO, "src", "longrun", "agent", "agent.py")).read(),
      "dead clause still present")

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
