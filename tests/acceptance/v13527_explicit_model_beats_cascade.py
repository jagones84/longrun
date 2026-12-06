"""Acceptance: an explicit chat model must win over the model cascade.

2026-12-06, operator report: the WebUI composer showed `strata-qwen4-35b-a3b`
(the model he picked), but every turn ran on the routing default and its
escalation tier — because ``chat_once`` unconditionally overwrote ``model``
with the cascade's tier when ``config/cascade.yaml`` was enabled.

The cascade still governs turns WITHOUT an explicit model (the paper's case);
it must only never OVERRIDE an operator pick.
"""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from longrun.agent import agent as agent_mod

GATE = '_cascade.get("enabled") and not model'


def test_explicit_model_gated():
    """The cascade overwrite is gated on `not model` (explicit pick wins)."""
    src = inspect.getsource(agent_mod.chat_once)
    assert GATE in src, (
        "chat_once must gate the cascade overwrite on `not model` so an "
        "explicit operator pick (composer &model= or session pin) wins")


def test_cascade_still_active_when_unpicked():
    """No blanket disable: without an explicit model the cascade still governs."""
    src = inspect.getsource(agent_mod.chat_once)
    assert 'if %s:' % GATE in src
    assert '_cascade.get("enabled")' in src


if __name__ == "__main__":
    test_explicit_model_gated()
    test_cascade_still_active_when_unpicked()
    print("OK: explicit chat model beats the cascade (2 checks)")
