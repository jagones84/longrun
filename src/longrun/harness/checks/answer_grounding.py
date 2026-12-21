#!/usr/bin/env python3
"""Compatibility shim — the live module is `longrun.harness.answer_grounding`.

`answer_grounding` is runtime-reached (the after-stage guardrail in
`harness/after_stage.py` judges final answers with it), so per the
ADR-0003 precedent that moved `recall_log` and `skill_os_contract` out of
this report-only zone, the module itself moved up to the harness root on
2026-12-21. This shim keeps the historical
`longrun.harness.checks.answer_grounding` import path working for
report-side consumers (the checks in this package and existing pins):
every public name is re-exported from the single owner, never copied.
"""
from __future__ import annotations

from longrun.harness.answer_grounding import *  # noqa: F401,F403
from longrun.harness.answer_grounding import (  # noqa: F401
    FORMAT,
    GROUNDED_THRESHOLD,
    SUPPORT_THRESHOLD,
    audit,
    claims,
)
