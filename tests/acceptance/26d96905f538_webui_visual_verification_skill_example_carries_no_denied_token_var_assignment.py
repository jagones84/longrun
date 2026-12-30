#!/usr/bin/env python3
"""26d96905f538 - webui-visual-verification example carries no denied assignment.

WHY: autodebug 20261229-2040 - SKILL.md documented a driver invocation
assigning the token env-var NAME, which shell.exec hard-denies, so every
agent copy-pasting the example ate a refusal. The driver (cdp_shot.js)
already defaults to that same name, so the assignment is unnecessary.

Pin: no fenced bash block in the skill may assign the token var; the
skill must note the driver default + the hard-deny descriptively; the
table prose naming the var/default stays. The denied literal is built
by concatenation here so this pin itself carries no runnable assignment.

Run: python3 tests/acceptance/26d96905f538_webui_visual_verification_skill_example_carries_no_denied_token_var_assignment.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
_DENIED = "LONGRUN" + "_TOKEN"
_ASSIGN = re.compile(r"TOKEN_VAR\s*=\s*[\"']?" + _DENIED)


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _skill_path():
    override = os.environ.get("SKILL_MD_PATH")
    if override:
        return override
    return os.path.join(REPO, "skills", "dev", "webui-visual-verification", "SKILL.md")


path = _skill_path()
if not os.path.exists(path):
    print("SKIP skill file not present at " + path)
    print("\n0/0 PASS (skipped)")
    sys.exit(0)

text = open(path, encoding="utf-8").read()
blocks = re.findall(r"```bash\n(.*?)```", text, re.S)
check("skill has at least one bash example block", bool(blocks))
check("no bash example assigns the token var (denied literal)",
      not any(_ASSIGN.search(b) for b in blocks),
      [b[:120] for b in blocks if _ASSIGN.search(b)])
check("no bash example references the denied token var name at all",
      not any(_DENIED in b for b in blocks))
check("note says driver defaults to the token var name",
      "defaults to" in text and "token var" in text)
check("note says naming it in a shell command is hard-denied",
      "hard-denied" in text)
check("table prose still names the var and its default",
      "TOKEN_VAR" in text and _DENIED in text)
check("driver example still invokes shot.sh",
      any("shot.sh" in b for b in blocks))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
