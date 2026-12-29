import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    src = AGENT
    # The policy is a chain of adjacent string literals; join them before matching
    # prose, or the pin measures Python's line wrapping instead of the rule.
    flat = re.sub(r'"\s*\n\s*"', "", src)

    # 2026-12-05 (operator): 'perche mi proponi cose che non hanno vantaggio... quando
    # mandi messaggi mi devi dire perche'. A bare instruction cannot be judged by the
    # reader; the reason is what makes it contestable.
    check("A1 the SAY-WHY rule exists", "**Say WHY, not only WHAT**" in flat)
    # 2026-12-29 (operator-ordered prompt halving): the rationale sentences were
    # condensed away; the SAY-WHY rule survives with its content, so each check
    # pins the clause the prompt really renders now.
    check("A2 it demands the reason in the SAME message",
          "not only WHAT" in flat)
    check("A3 it names what the reason must contain",
          "which measurement shows the problem" in flat
          and "which line causes it" in flat)
    check("A4 it says a bare instruction is not an answer",
          "is not an answer" in flat)
    check("A5 it states WHY the why matters (it lets the operator disagree)",
          "what breaks if it stays" in flat)
    check("A6 it carries the operator's required rationale",
          "which measurement shows the problem, which line causes it, "
          "what breaks if it stays" in flat)

    # The second half: an announcement is not work.
    check("B1 the NO-ANNOUNCE rule exists",
          "**Never announce an action you have not taken.**" in flat)
    check("B2 it names the failure mode",
          "Never announce an action you have not taken" in flat)
    check("B3 it gives the two legal options",
          "Either DO it in that same turn" in flat)
    check("B4 it links to the promise guard as the same defect",
          "A lit indicator is a promise" in flat)
    check("B5 it carries the operator's own words",
          "say it is NOT done and why" in flat)

    # Both live in the same policy block, after the closing-answer rule.
    check("C1 they follow the three-part closing rule",
          flat.index("A closing answer has three parts")
          < flat.index("**Say WHY, not only WHAT**"))

    print()
    if _fails:
        print("06634f2d6954: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("06634f2d6954: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
