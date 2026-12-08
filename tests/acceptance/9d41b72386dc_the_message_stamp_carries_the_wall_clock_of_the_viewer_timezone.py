#!/usr/bin/env python3
"""9d41b72386dc — the message stamp carries the wall clock of the viewer timezone

WHY: measured 2026-12-09 (operator: *"manca l'orario dei messaggi user ed agent, c'e
solo la data, non l'orario preciso nella timezone da cui si digita"*). `_dateSpan`
(`webui/assets/app/03-pwa.js`) rendered `YYYY-MM-DD` and nothing else, so two turns of
the same day were indistinguishable in the transcript. The fix adds the wall clock —
and it must be the VIEWER's zone, not the server's and not UTC: the operator reads the
transcript from wherever he happens to be typing.

Contract:
  A  the stamp carries a CLOCK: `_dateSpan` reads getHours/getMinutes, so the text is
     "YYYY-MM-DD HH:MM" and not a bare date
  B  EXECUTED in node under two different TZ values, the SAME epoch renders TWO
     different clocks — that is what "the viewer's timezone" means, and a hardcoded
     zone (or a UTC render) could not satisfy it
  C  it pins NO timezone option: no `timeZone:` anywhere in the function, because the
     absent option IS the local-zone behaviour
  D  the full localized instant stays reachable in `title` (seconds + zone name), so
     nothing the old stamp conveyed is lost

Deterministic, offline. Needs node (skipped, not failed, without it).
Run: python3 tests/acceptance/9d41b72386dc_the_message_stamp_carries_the_wall_clock_of_the_viewer_timezone.py
"""
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PWA = open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js"), encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _fn(src, name):
    """The source of one top-level `function <name>(…) { … }`, brace-matched."""
    i = src.find("function " + name + "(")
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return ""


SPAN = _fn(PWA, "_dateSpan")

# --- A. the stamp carries a clock -------------------------------------------
check("A1 `_dateSpan` exists", bool(SPAN), "function not found")
check("A2 it reads the hour and the minute of the Date",
      "getHours()" in SPAN and "getMinutes()" in SPAN)
check("A3 the rendered text is DATE + CLOCK, not a bare date",
      "'\"' + day + \" \" + clock + \"'\"" in SPAN or 'day + " " + clock' in SPAN,
      "day and clock are not joined with a space")

# --- C. no timezone is pinned (the absent option IS the local zone) ---------
check("C1 the function pins NO explicit timeZone",
      "timeZone" not in SPAN,
      "an explicit timeZone would make the stamp the SERVER's zone, not the viewer's")

# --- D. the exact instant stays in the tooltip ------------------------------
check("D1 `title` keeps the full localized instant",
      "title=" in SPAN and "d.toString()" in SPAN)

# --- B. EXECUTED: one epoch, two zones, two different clocks ----------------
if not shutil.which("node"):
    print("SKIP B1-B2: node is not installed")
elif not SPAN:
    print("SKIP B1-B2: `_dateSpan` not found to execute")
else:
    # One fixed epoch: 2026-12-09 12:34:56 UTC. Rome is +1, Tokyo is +9 that day.
    EPOCH = 1796817296
    probe = ("const esc = s => String(s);\n" + SPAN + "\n"
             "const s = _dateSpan(" + str(EPOCH) + ");\n"
             "console.log(s.replace(/<[^>]*>/g, ""));\n")
    out = {}
    for tz in ("Europe/Rome", "Asia/Tokyo"):
        env = dict(os.environ, TZ=tz)
        p = subprocess.run(["node", "-e", probe], capture_output=True, text=True,
                           env=env, timeout=30)
        out[tz] = (p.stdout or "").strip()
    def _stamp_text(s):
        """The date+HH:MM inside the rendered span — immune to tag/quote noise."""
        m = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", s or "")
        return m.group(0) if m else ""
    rome, tokyo = out.get("Europe/Rome", ""), out.get("Asia/Tokyo", "")
    rv, tv = _stamp_text(rome), _stamp_text(tokyo)
    check("B1 the SAME epoch renders TWO different clocks (viewer zone, not a fixed one)",
          bool(rv) and bool(tv) and rv != tv,
          "rome=%r tokyo=%r" % (rv, tv))
    check("B2 each render carries a full date + HH:MM stamp",
          bool(rv) and bool(tv),
          "rome=%r tokyo=%r" % (rv, tv))

print("\n---")
print("9d41b72386dc: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
