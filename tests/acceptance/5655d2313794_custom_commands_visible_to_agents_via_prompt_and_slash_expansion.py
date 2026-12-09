#!/usr/bin/env python3
"""5655d2313794 — custom commands visible to agents via prompt and slash expansion

WHY: /commands were a composer-only macro — expanded client-side, never in the
system prompt and never resolved by apply_skill_slash, so agents could not
enumerate or invoke them.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-panel-fixes-cmd-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "data", "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import commands  # noqa: E402

res = commands.upsert({"name": "deploy-check", "description": "run the deploy checklist",
                       "prompt": "Run the deploy checklist and report risks.", "aliases": ["dc"], "mode": "send"})
check("CMD1 command saves", bool(res.get("ok")), res.get("error"))

from longrun.model import prompt as P  # noqa: E402
check("CMD2 prompt has a commands section", any(s.get("id") == "commands" for s in P.SECTIONS))
txt = P._provider_commands(None, None, None)
check("CMD3 prompt index lists the command", "/deploy-check" in txt and "deploy checklist" in txt, txt[:200])
check("CMD4 prompt index lists the alias", "/dc" in txt, txt[:200])

from longrun.agent import agent as A  # noqa: E402
out = A.apply_skill_slash("/deploy-check please")
check("CMD5 /name expands server-side into a COMMAND block",
      "COMMAND ACTIVATION" in out and "deploy checklist" in out.lower(), out[:300])
out2 = A.apply_skill_slash("run /dc now")
check("CMD6 /alias expands too", "COMMAND ACTIVATION" in out2, out2[:300])
check("CMD7 history keeps the token (transient injection)",
      "COMMAND ACTIVATION" in out and "USER:" in out, out[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
