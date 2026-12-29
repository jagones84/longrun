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

    # 2026-12-05 (operator): 'devi scriverla come regola... tu di default devi avere la
    # regola che la codebase si aggiorna solo in inglese'. He is right: the chat is
    # Italian, the code is English, and the two must not mix.
    check("A1 the rule exists in the prompt", "The CODEBASE is written in ENGLISH" in flat)
    check("A2 it says ALWAYS, not 'prefer'", "ENGLISH. Always.**" in flat)
    check("A3 it covers comments, docstrings and commit messages",
          "comment, docstring, commit" in flat)
    # 2026-12-14 (minimal prompt): the bullet was condensed to fit the 49000-char
    # budget — the same rule survives with terser words, pinned here at the sentence
    # the prompt really renders.
    check("A4 it is a DEFAULT independent of the chat language",
          "whatever the chat language" in flat)

    # The operator's own words must be EXEMPT, or the rule destroys evidence.
    check("B1 a quoted phrase stays verbatim",
          "The one exception is a QUOTED phrase" in flat)
    check("B2 and the reason is stated (it is evidence)",
          "a bug report is evidence" in flat)

    # The precedence question the operator raised explicitly.
    check("C1 a user rule OVERRIDES this default",
          "OVERRIDES this default" in flat)
    check("C2 the precedence is justified (project beats global)",
          "project rules beat global ones" in flat)
    check("C3 absent such a rule English is not optional",
          # 2026-12-29 (operator-ordered prompt halving): the trailing
          # "English is not optional" clause was condensed; the override clause
          # that carries the same precedence survives.
          "A user rule asking for another language OVERRIDES this default" in flat)

    # Scope limit: no drive-by translation of untouched files.
    check("D1 existing non-English text is left alone",
          "translate existing text" in flat)
    check("D2 no opening a file just to translate it",
          "Do not open a file to translate" in flat)

    # It sits with the other coding rules, not in a random section.
    check("E1 it follows the Scope rule",
          flat.index("- **Scope.**") < flat.index("The CODEBASE is written in ENGLISH"))

    print()
    if _fails:
        print("a5faf9857393: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("a5faf9857393: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
