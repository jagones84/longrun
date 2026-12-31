#!/usr/bin/env python3
"""Pin autodebug repeat class: guard sets cover tools seen looping 2026-12-30."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from longrun.agent.agent import REPEAT_READONLY_TOOLS, REPEAT_RECEIPT_TOOLS
for t in ["sessions.read", "sessions.lifecycle", "self.tools"]:
    assert t in REPEAT_READONLY_TOOLS, t
assert "sessions.send" in REPEAT_RECEIPT_TOOLS
assert "evolve.commit" in REPEAT_RECEIPT_TOOLS
print("PASS repeat guard sets cover observed loop tools")
