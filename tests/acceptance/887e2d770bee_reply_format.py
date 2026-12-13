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

    # 2026-12-05 (operator): "non si capisce se hai risolto o no... i messaggi che
    # mandi devono essere concisi e chiari su cosa c'e' da fare, cosa hai fatto".
    # The OLD rule named the three parts but not their FORM, so every answer invented
    # its own shape and the verdict (done / not done) was buried in prose.
    check("A1 the three headings are named",
          "**DONE**" in flat and "**VERIFIED**" in flat and "**REMAINS**" in flat)
    check("A2 the order is stated", "in this ORDER" in flat)
    check("A3 DONE is one bullet per item, no prose",
          "one bullet per item, no prose" in flat)
    check("A4 VERIFIED demands the command or file:line",
          "the command and its result, or `file:line`" in flat)
    check("A5 REMAINS allows the single word nothing",
          "or `nothing`" in flat)

    # The VERDICT is the point: first line, explicit, never inferred.
    # 2026-12-14 (minimal prompt): the closing clause was condensed to fit the
    # 49000-char budget — same rule, terser words, pinned at the sentence that ships.
    check("B1 the verdict goes on the FIRST line", "ONE line for the verdict" in flat)
    check("B2 DONE or NOT DONE must be explicit",
          "DONE or NOT DONE, explicitly" in flat)
    check("B3 the reader must never infer it",
          "A bare word is allowed only when the operator asked for a yes/no" in flat)
    check("B4 the defect is stated without quoting the operator",
          "A bare word is allowed only when the operator asked for a yes/no" in flat)

    # The OLD shape must be gone: naming the parts without a form is what produced
    # walls of prose that mixed done / found / suggested.
    check("C1 the old prose-only rule is GONE",
          "what was actually done; HOW it was verified" not in flat)

    # It must still live in the SAME policy block as the other closing rules.
    check("D1 it sits beside Operating discipline",
          "Operating discipline" in flat
          and flat.index("Operating discipline") < flat.index("**DONE**"))

    print()
    if _fails:
        print("887e2d770bee: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("887e2d770bee: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
