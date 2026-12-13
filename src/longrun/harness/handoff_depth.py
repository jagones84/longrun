#!/usr/bin/env python3
"""Handoff-depth guard — more than four agent-to-agent handoffs fails. Pure.

Source: Dec-2026 frontier (researched 2026-12-11/13):

- Zaninotto "State of AI Harness Engineering 2026" (Sep 2026, audit of 246
  open-source harness repos + 57 publications): more than four
  agent-to-agent handoffs almost always fails (Microsoft); 60% of harnesses
  ship without tests or evals; machine-generated context files reduce success
  while raising cost (ETH Zurich); reviewer agents can degrade performance.
- Longrun already governs handoff CONTENT (`checks/handoff_governance.py`,
  Maat-style deterministic validator) — but no deterministic DEPTH bound, so
  a coordinator chain can delegate 6-8 deep and burn the budget proving the
  Microsoft failure again.

This module is the depth half: `check(chain)` allows <= 3, warns at exactly
4, blocks above 4. Pure: ints/lists in, a verdict dict out. Never raises.
"""
from __future__ import annotations

FORMAT = "longrun-handoff-depth/1"

MAX_HANDOFFS = 4


def _depth_of(chain):
    try:
        if chain is None:
            return 0
        if isinstance(chain, (int, float)):
            return int(chain)
        return len(list(chain))
    except Exception:
        return 0


def check(chain, limit=MAX_HANDOFFS):
    """Judge one delegation chain by its depth. Pure."""
    try:
        cap = int(limit)
    except (TypeError, ValueError):
        cap = MAX_HANDOFFS
    if cap < 1:
        cap = MAX_HANDOFFS
    depth = _depth_of(chain)
    if depth < 0:
        depth = 0
    if depth < cap:
        verdict = "allow"
        reason = "depth %d is below the %d-handoff bound" % (depth, cap)
    elif depth == cap:
        verdict = "warn"
        reason = ("depth %d reaches the bound: beyond this point handoffs "
                  "almost always fail — consolidate instead of delegating"
                  % depth)
    else:
        verdict = "block"
        reason = ("depth %d exceeds the %d-handoff bound: refuse the next "
                  "delegation and return the work to the coordinator" % (depth, cap))
    return {"format": FORMAT, "verdict": verdict, "depth": depth,
            "max": cap, "reason": reason}


def advise():
    """Static operator guidance for the depth bound. Pure."""
    return {"format": FORMAT, "max_handoffs": MAX_HANDOFFS,
            "rules": ["plan first, then fan OUT (parallel) not DOWN (deeper)",
                      "a chain stays serial only to depth 4, then it returns",
                      "a synthesis step waits for its deps, it never delegates them"]}
