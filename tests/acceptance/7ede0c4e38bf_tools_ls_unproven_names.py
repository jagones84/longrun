#!/usr/bin/env python3
"""7ede0c4e38bf — `forge.py tools ls` NAMES the never-fired rules no test proves.

b272b765ec64/b271fab5edef gave `tools ls` the policy-health block: it prints the counts and
names the `invalid`/`shadowed`/`dangling` rules. The fourth list — the residue the
operator must actually AUDIT, `never_fired_unproven` — was printed as a COUNT
(`unproven=N`) but never named, so the operator saw there WAS something to audit and
not WHAT. This names it like the other three (and a never-fired rule that IS proven
lives in `never_fired_proof`, so it must NOT appear here).

Contract:
  A) every `never_fired_unproven` rule is named in the output;
  B) the count line still prints `unproven=N`;
  C) a PROVEN never-fired rule (`never_fired_proof`) is NOT named as unproven;
  D) an empty `never_fired_unproven` -> the count line only, no name lines;
  E) no `rule_firings` -> the block is skipped, no crash.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/7ede0c4e38bf_tools_ls_unproven_names.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1429-")
os.environ["LONGRUN_DATA_DIR"] = TMP
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge as F  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def run_ls(tools_out):
    F.req = lambda *a, **k: tools_out
    args = types.SimpleNamespace(action="ls", value=None, value2=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        F.cmd_tools(args)
    return buf.getvalue()


def payload(rf):
    return {"tools": [{"name": "shell.exec", "enabled": True, "approval": "auto",
                       "auto_approve": [], "description": "run a command"}],
            "sandbox": {"backend": "none", "isolated": False}, "rule_firings": rf}


# ---- A/B/C: two unproven rules are named, the proven one is not ---------------
out = run_ls(payload({
    "configured_rules": 20, "fired_rules": 17,
    "never_fired": ["shell.exec:deny:^zzz", "fs.write:deny:^yyy", "git.run:always_ask:^push"],
    "never_fired_unproven": ["shell.exec:deny:^zzz", "fs.write:deny:^yyy"],
    "never_fired_proof": {"git.run:always_ask:^push": "640cd0e59c63_git_push_allowed"},
    "retired_rules": [], "invalid_rules": [], "shadowed_rules": [],
    "proof_unresolved": [],
}))
check("A1 the first unproven rule is NAMED", "shell.exec:deny:^zzz" in out,
      out.replace("\n", " | ")[:220])
check("A2 the second unproven rule is NAMED", "fs.write:deny:^yyy" in out)
check("B1 the count line still prints unproven=2", "unproven=2" in out)
check("C1 the PROVEN never-fired rule is NOT named as unproven",
      "> unproven : git.run:always_ask:^push" not in out)

# ---- D: empty unproven -> count only -----------------------------------------
out2 = run_ls(payload({
    "configured_rules": 12, "fired_rules": 12, "never_fired": [],
    "never_fired_unproven": [], "never_fired_proof": {},
    "retired_rules": [], "invalid_rules": [], "shadowed_rules": [], "proof_unresolved": [],
}))
check("D1 unproven=0 prints and NO name line appears",
      "unproven=0" in out2 and "> unproven :" not in out2, out2.replace("\n", " | ")[:200])

# ---- E: no rule_firings -> no policy block, no crash -------------------------
out3 = run_ls({"tools": [], "sandbox": {"backend": "none"}})
check("E1 no rule_firings -> no policy block, no crash",
      "policy rules:" not in out3 and "sandbox:" in out3 and "> unproven :" not in out3,
      out3.replace("\n", " | ")[:160])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
