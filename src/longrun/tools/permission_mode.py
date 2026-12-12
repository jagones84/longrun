#!/usr/bin/env python3
"""Permission mode — deny-instead-of-prompt + strict auto-mode. Pure.

Source: Dec-2026 CLI hardening (docs/RESEARCH-frontier-harnesses-2026-12-11.md
§4): Gemini CLI `permissions.denyInsteadOfPrompt`; Claude Code auto mode no
longer falls back to the built-in classifier behind an LLM gateway — it asks
or denies instead. Codex Dec 2026 trust-decision rework.

Longrun mapping: `config/tools.yaml` `approvals.kinds` already has
auto/required/denied per category, but no GLOBAL deny-instead-of-prompt and no
strict auto-mode. This helper resolves one gate decision WITHOUT touching the
durable approval store (`tools/approvals.py` owns that):

  resolve(kind_mode, deny_instead_of_prompt=False, classifier=None,
          gateway_strict=False)

  - kind_mode: "auto" | "required" | "denied" (anything else -> "required")
  - deny_instead_of_prompt: when True, a "required" decision becomes "deny"
    (the Gemini direction) — the run never blocks on a human that is not there.
  - classifier: None | "allow" | "deny" | "unsure". Only consulted when
    gateway_strict is False (legacy lenient path). In strict mode the
    classifier can NEVER approve: "allow" degrades to "ask".
  - gateway_strict: True when operating behind an LLM gateway / unattended
    (the Claude Code Nov-2026 direction).

Returns "allow" | "ask" | "deny". Pure. Never raises.
"""

from __future__ import annotations

FORMAT = "longrun-permission-mode/1"


def resolve(kind_mode=None, deny_instead_of_prompt=False,
            classifier=None, gateway_strict=False):
    """Resolve one permission decision. Pure; never raises."""
    try:
        mode = str(kind_mode or "required").strip().lower()
    except Exception:
        mode = "required"
    if mode not in ("auto", "required", "denied"):
        mode = "required"
    if mode == "denied":
        return "deny"
    if mode == "required":
        return "deny" if bool(deny_instead_of_prompt) else "ask"
    # mode == "auto": allowed in principle; strict mode checks the classifier.
    if not bool(gateway_strict):
        return "allow"
    try:
        verdict = str(classifier or "unsure").strip().lower() if classifier is not None else "unsure"
    except Exception:
        verdict = "unsure"
    if verdict == "deny":
        return "deny"
    if verdict == "allow":
        return "ask"  # strict: a classifier may never approve; escalate to human
    return "ask" if bool(deny_instead_of_prompt) else "allow"


def from_config(approvals_cfg, kind, classifier=None):
    """Resolve using a `config/tools.yaml`-shaped approvals mapping. Pure."""
    try:
        cfg = dict(approvals_cfg or {})
    except Exception:
        cfg = {}
    try:
        kinds = dict(cfg.get("kinds") or {})
    except Exception:
        kinds = {}
    mode = kinds.get(kind, "required")
    return resolve(mode,
                   deny_instead_of_prompt=bool(cfg.get("deny_instead_of_prompt", False)),
                   classifier=classifier,
                   gateway_strict=bool(cfg.get("gateway_strict", False)))
