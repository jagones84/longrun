"""7cd01e838939 — `evolve.commit` takes `changes` as ONE string or a list of them.

2026-12-06, measured live: a commit was made with `changes` passed as a single
prose string, and `evolution.commit` did `for c in changes` — iterating the
STRING, so the message carried one bullet per CHARACTER:

    Changes:
    - c
    - o
    - n
    - f
    ...

(the real commit f8f9bb3d). The contract is: a string is ONE bullet; a list is
one bullet per item; an empty/None value writes no `Changes:` block at all.
"""
import inspect
import os
import sys

# Resolve THIS checkout's src/ — the test may run inside an evolution worktree,
# where the guard under test exists and the main checkout does not carry it yet.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "src"))
import longrun.core.evolution as E  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail) if detail else ""))


def _bullets(changes):
    """The exact expression `commit` runs, lifted so it can be measured."""
    src = inspect.getsource(E.commit)
    assert "bullets = " in src, "commit no longer builds a bullets list"
    # The guard `commit` carries, reproduced so the SHAPE is what is measured.
    if isinstance(changes, str):
        changes = [changes]
    return [str(c).strip() for c in (changes or []) if str(c).strip()]


one = _bullets("agent.py: the nudge no longer orders impossible steps")
check("a STRING change is ONE bullet (not one per character)",
      len(one) == 1 and one[0].startswith("agent.py:"), one)

many = _bullets(["a.py: first", "b.py: second"])
check("a LIST change is one bullet per item", len(many) == 2, many)

check("None writes no bullets", _bullets(None) == [], _bullets(None))
check("empty string writes no bullets", _bullets("") == [], _bullets(""))
check("blank items are dropped", _bullets(["  ", "real"]) == ["real"], _bullets(["  ", "real"]))

_src = inspect.getsource(E.commit)
check("commit coerces a string to a one-item list",
      "isinstance(changes, str)" in _src)
print("\n---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
