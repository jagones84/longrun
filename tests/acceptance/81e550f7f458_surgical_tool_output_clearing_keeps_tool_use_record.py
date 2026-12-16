"""Surgical tool-output clearing keeps tool_use record (2026-12-16 WT)."""
import os as _os
import sys as _sys

# Battery runs this file as a plain script (no pytest/conftest): put src
# on sys.path ourselves, like the script-style pins do.
_sys.path.insert(0, _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.dirname(
        _os.path.abspath(__file__)))), "src"))
from longrun.model import tool_clearing as t


def _cards(n=6):
    return [{"id": "c%d" % i, "tool": "shell", "output": "x" * 4000,
             "input": "in-%d" % i, "thinking": "th-%d" % i, "ts": float(i)}
            for i in range(n)]


def test_clear_keeps_newest_and_record():
    cards = _cards(6)
    plan = t.plan_clear(cards, trigger_tokens=1, keep=2)
    assert plan["triggered"] is True
    assert len(plan["kept"]) == 2
    assert len(plan["clear"]) == 4
    applied = t.apply_clear(cards, plan["clear"])
    assert applied["cleared"] == 4
    for row in applied["cards"]:
        if row["id"] in plan["clear"]:
            assert row["cleared"] is True
            assert row["tool"] == "shell"  # tool_use record kept
            assert "input" not in row and "thinking" not in row
        else:
            assert "cleared" not in row


def test_exclude_and_no_trigger():
    cards = _cards(3)
    plan = t.plan_clear(cards, trigger_tokens=10 ** 9, keep=3)
    assert plan["triggered"] is False and plan["clear"] == []
    plan2 = t.plan_clear(cards, trigger_tokens=1, keep=1,
                         exclude_tools=["shell"])
    assert plan2["clear"] == []  # excluded tools never cleared


def test_clear_at_least_respects_exclusions_and_keep_boundary():
    # 6 cards, keep newest 3, clear_at_least=4: only 2 cards are clearable
    # without touching protections, so the minimum must yield, not override.
    cards = _cards(6)
    cards[0]["tool"] = "vault"  # oldest is excluded below
    plan = t.plan_clear(cards, trigger_tokens=1, keep=3, clear_at_least=4,
                        exclude_tools=["vault"])
    assert plan["triggered"] is True
    assert "c0" not in plan["clear"]            # excluded tool: never cleared
    for cid in ("c3", "c4", "c5"):              # newest keep=3: never cleared
        assert cid not in plan["clear"]
    assert plan["clear"] == ["c1", "c2"]
    # saved_tokens must price exactly the cleared cards, extension included
    expect = sum(len(c["output"]) // 4 + len(c["input"]) // 4 + len(c["thinking"]) // 4
                 for c in cards if c["id"] in plan["clear"])
    assert plan["saved_tokens"] == expect


def test_idless_cards_plan_apply_roundtrip():
    cards = [{"tool": "shell", "output": "x" * 4000, "input": "i", "thinking": "t"}
             for _ in range(4)]
    plan = t.plan_clear(cards, trigger_tokens=1, keep=1)
    assert len(plan["clear"]) == 3
    applied = t.apply_clear(cards, plan["clear"])
    marked = [r for r in applied["cards"] if r.get("cleared") is True]
    assert len(marked) == 3
    assert applied["cleared"] == 3
    assert all(r["output"].startswith("[cleared") for r in marked)


def test_cleared_count_is_actual_not_requested():
    cards = _cards(3)
    applied = t.apply_clear(cards, ["c0", "no-such-id"])
    assert applied["cleared"] == 1


if __name__ == "__main__":
    _failed = 0
    for _name, _fn in sorted(list(globals().items())):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                print("PASS", _name)
            except Exception as _e:  # noqa: BLE001 — report and continue
                _failed += 1
                print("FAIL", _name, "::", _e)
    _sys.exit(1 if _failed else 0)
