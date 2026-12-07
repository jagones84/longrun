import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENT = os.path.join(ROOT, "src", "longrun", "agent", "agent.py")

_fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + detail) if detail else ""))
    if not ok:
        _fails.append(name)


def main():
    src = open(AGENT, encoding="utf-8").read()

    # 2026-12-05 (operator, phone screenshot): the turn closed as
    # "Ora il delta WebUI: ctx-ring e righe mobile. - work complete - 14 rounds".
    # The announcement nudge was a ONE-SHOT flag for the whole turn, so after the
    # first nudge every later announcement passed and the turn closed on prose
    # that only promised work.
    check("A1 the one-shot flag is GONE",
          "if _looks_like_promise(answer) and not announce_nudged:" not in src)

    # The counter and its bound.
    check("A2 a counter exists", "_announce_nudges = 0" in src)
    check("A3 the bound is TWO", "_announce_nudges < 2" in src)
    check("A4 the counter increments on each announcement",
          re.search(r"_announce_nudges \+= 1", src) is not None)

    # A tool call RESETS the counter: the bound applies to announcements WITHOUT
    # intervening work, so 'announce -> work -> announce again' is caught again.
    m = re.search(r"tc = _chat_tool_call\(act, api_v02\) if tool_ctx else None\n"
                  r"        if tc:\n(.*?)\n            # JAG-127b", src, re.S)
    check("B1 the tool branch exists", m is not None)
    check("B2 the tool branch resets the counter",
          m is not None and "_announce_nudges = 0" in m.group(1))

    # The reset must be the FIRST thing the branch does (before anything else
    # in that branch), so a tool call always re-arms the nudge.
    check("B3 the reset is the first statement of the tool branch",
          m is not None and m.group(1).strip().startswith(
              "# 2026-12-05: a REAL tool call resets"))

    print()
    if _fails:
        print("7677db19abe9: %d FAILED - %s" % (len(_fails), ", ".join(_fails)))
        return 1
    print("7677db19abe9: all checks PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
