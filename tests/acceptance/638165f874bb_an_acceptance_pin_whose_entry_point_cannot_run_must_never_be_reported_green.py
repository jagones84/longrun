#!/usr/bin/env python3
"""638165f874bb — a pin the battery can never FAIL must not be reported GREEN.

2027-01-01 (autodebug 20270101-1540, class `unrunnable_pin`). The battery runs
every acceptance module as `python3 <file>` (tests/battery.sh `_isolated_py`).
A pytest-style module — assertions inside `def test_*` — with NO `__main__` and
NO module-level call therefore exits 0 having asserted NOTHING.

Measured that day: a0703591b92c (the diagram 1:1 gate) reported GREEN for a whole
round while `scripts/arch_diagram_check.py` answered FAIL (19 gaps). The gate was
red and the suite said green: a pin the harness can never fail is worse than no
pin at all. 12580550314c, e32ebb071ceb and f0ab54774c16 had the same shape
(the first two already carried a module-level call, so they really ran).

Locked here:
  A. the predicate in `longrun.harness.pin_lib.unrunnable_pin` names a
     pytest-only module (no runner, no module-level call) and clears a module
     that carries `__main__`, one that calls its tests at module level, and the
     check()-style pin that runs at import;
  B. it is BEHAVIOURAL — each case is written to a temp file and the real
     predicate is executed over it (never a text freeze of pin_lib);
  C. the live suite is CLEAN: `unrunnable_pins(tests/acceptance)` is empty, so
     every shipped pin can really fail.

Deterministic, no server, no model. Run:
    python3 tests/acceptance/638165f874bb_an_acceptance_pin_whose_entry_point_cannot_run_must_never_be_reported_green.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import pin_lib  # noqa: E402

RESULTS = []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label,
                           (" — %s" % detail) if detail and not ok else ""))


def _write(tmpdir, name, text):
    p = os.path.join(tmpdir, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)
    return p


def main():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="pin-unrunnable-")

    # A — a pytest-only module cannot fail under `python3 <file>`
    p = _write(tmp, "pytest_only.py",
               "def test_something():\n    assert False, 'this would pass silently'\n")
    check("A1 pytest-only module (no runner, no call) is UNRUNNABLE",
          pin_lib.unrunnable_pin(p) is True)

    # a module that calls its tests at module level really runs
    p = _write(tmp, "called.py",
               "def test_a():\n    assert True\n\ntest_a()\n")
    check("A2 module-level call of the test → runnable",
          pin_lib.unrunnable_pin(p) is False)

    # a module with __main__ really runs
    p = _write(tmp, "with_main.py",
               "def test_a():\n    assert True\n\nif __name__ == '__main__':\n    test_a()\n")
    check("A3 __main__ runner → runnable",
          pin_lib.unrunnable_pin(p) is False)

    # the check()-style pin runs at import: no def test_, nothing to guard
    p = _write(tmp, "check_style.py",
               "print('results')\n")
    check("A4 check()-style pin (no def test_) → not flagged",
          pin_lib.unrunnable_pin(p) is False)

    # B — the directory scan surfaces the offender by name
    d = os.path.join(tmp, "acc")
    os.makedirs(d, exist_ok=True)
    _write(d, "bad_pin.py", "def test_x():\n    assert 1 == 2\n")
    _write(d, "good_pin.py", "def test_y():\n    assert 1 == 1\n\nif __name__ == '__main__':\n    test_y()\n")
    got = [n for n, _why in pin_lib.unrunnable_pins(d)]
    check("B1 the scan names the unrunnable pin and only that one",
          got == ["bad_pin.py"], "got=%s" % got)

    # C — the live suite is clean: every shipped pin can really fail
    live = pin_lib.unrunnable_pins(os.path.join(REPO, "tests", "acceptance"))
    check("C1 no shipped acceptance pin is unrunnable",
          live == [], "offenders=%s" % [n for n, _ in live[:5]])

    print("---")
    ok = sum(RESULTS)
    print("unrunnable-pin-guard: %d/%d PASS" % (ok, len(RESULTS)))
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
