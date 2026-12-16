"""Surgical tool-output clearing keeps tool_use record (2026-12-16 WT)."""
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
