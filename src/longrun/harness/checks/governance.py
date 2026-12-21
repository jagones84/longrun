#!/usr/bin/env python3
"""Compatibility shim — the live module is `longrun.harness.governance`.

`governance.decide` is runtime-reached (the after-stage guardrail in
`harness/after_stage.py` and the `route_step` policy gate in
`model/routing.py`), so per the ADR-0003 precedent that moved `recall_log`
and `skill_os_contract` out of this report-only zone, the module itself
moved up to the harness root on 2026-12-21. This shim keeps the historical
`longrun.harness.checks.governance` import path working for report-side
consumers and existing pins: every public name is re-exported from the
single owner, never copied.
"""
from __future__ import annotations

from longrun.harness.governance import *  # noqa: F401,F403
from longrun.harness.governance import (  # noqa: F401
    DECISIONS,
    DEFAULT_STAGE,
    FORMAT,
    STAGES,
    check_ontology,
    decide,
)
