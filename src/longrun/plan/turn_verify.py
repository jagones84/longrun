"""Post-turn completeness verifier — the operator's "generic verifier".

Operator, 2026-11-20: *"non doveva esserci dopo ogni fine messaggio (che non
prosegue naturalmente con continuing involvement) una LLM call in versione
verificatore che il suo stesso ultimo messaggio non abbia lasciato lavoro
incompiuto? … non basterebbe vedere todo aperti perché potrebbe non esserci."*

After a turn that DID work and closes WITHOUT an explicit `finish`, an
INDEPENDENT model reads ONLY the operator's request, the agent's own final
message and the still-open plan steps — never the tool transcript, so the cost is
bounded and the judgement is not the worker marking its own homework. It returns
`{"complete": bool, "missing": [...]}`; on `complete=false` the harness gives the
agent at most `max_rounds` more round(s) to finish (no infinite loop).

This is a SEPARATE model call from the cheap SAME-model closure check
(`agent._closure_check_prompt`), which stays. It reuses the shared judge call
(`plan.judge.ask_json`) that the L3 goal judge also uses, so there is ONE
mechanism. Config: `turn_verify` in `config/tools.yaml` (Settings-editable).

The verifier FIRST classifies the operator's request:

* **ACTIONABLE** — the operator asked to PERFORM work or produce a result. Here
  the strict rule holds: a promise ("I will…") is NOT a completion.
* **ADVISORY** — the operator asked a question, for advice, an opinion, a plan
  or an analysis. Here a substantive answer IS the deliverable, and an offer to
  do more later is a COMPLETE answer; demanding artefacts the operator never
  asked for is the bug it fixes (2026-12-04: a marketing-advice question was
  bounced as "incomplete" and derailed into an unbounded work loop).
"""

import json
import os
import re
import time

from longrun.plan import judge

# 2026-12-06 (operator: "i have credit idiot"): the DEFAULT model was still the
# dead pin while `config/tools.yaml` had already moved to `""`. A default is the
# LAST line of defence - `section_config` merges the YAML OVER it and ignores
# `None`, so any config file that is missing, unreadable or carries `model: null`
# resurrects this value. Pinning a CREDENTIAL in a default makes an exhausted key
# part of the contract: the judge answers 403, the verifier never returns a
# verdict and every turn looks incomplete. `""` = resolve through the role chain,
# which is what the operator's YAML means and the only value that cannot expire.
TURN_VERIFY_DEFAULTS = {
    "enabled": True,
    "model": "",
    "max_rounds": 2,
    "remains_loop": False,
    "remains_max_rounds": 3,
}


def config():
    """Effective `turn_verify` config (YAML section over the defaults)."""
    try:
        from longrun.tools.registry import section_config
        return section_config("turn_verify", dict(TURN_VERIFY_DEFAULTS))
    except Exception:  # noqa: BLE001 — a config hiccup must not break a turn
        return dict(TURN_VERIFY_DEFAULTS)


def _prompt(request_text, last_message, open_steps, gaps):
    return (
        "You are an INDEPENDENT verifier of ONE finished agent turn. You did NOT do "
        "the work and you see ONLY what follows — not the tool logs, not the agent's "
        "reasoning.\n\n"
        "STEP 1 — classify THE USER'S REQUEST:\n"
        "* ACTIONABLE: the user asked to PERFORM work or produce a result (build, "
        "fix, run, change, deliver a file or artefact).\n"
        "* ADVISORY: the user asked a QUESTION, for advice, an opinion, a plan, "
        "options, an explanation or an analysis (\"what do you suggest\", \"is it "
        "ok?\", \"how does X become Y?\").\n\n"
        "THE USER'S REQUEST (the goal of the turn):\n%s\n\n"
        "THE AGENT'S FINAL MESSAGE (its own claim of what it did):\n%s\n\n"
        "PLAN STEPS STILL OPEN when it closed (verify it completed EVERY step it "
        "created; 'done' must be real, not a promise):\n%s\n\n"
        "MECHANICAL GAPS THE HARNESS ALREADY FOUND:\n%s\n\n"
        "STEP 2 — judge the turn against the class from STEP 1. "
        "Return STRICT JSON only: {\"complete\": true|false, \"missing\": [\"...\"]}.\n"
        "* ADVISORY request: `complete` is true when the final message ACTUALLY "
        "ANSWERS the question with substance. An advice, a suggestion or an offer to "
        "do more later (\"I can do that if you want\") IS a complete answer — do NOT "
        "answer false to demand artefacts the user never asked for; answer false only "
        "if the question itself is left unanswered.\n"
        "* ACTIONABLE request: `complete` is true ONLY if the request is satisfied "
        "AND no step of the agent's own list was left unfinished (an open step that is "
        "not declared superseded is unfinished). Be strict: a promise (\"I will…\") is "
        "NOT a completion, and a claim with no evidence in the message is not a "
        "completion — answer false and name what is missing.\n"
        "When you answer false, list concretely what is still missing."
        % (str(request_text or "")[:6000],
           str(last_message or "")[:4000],
           "\n".join("- %s" % s for s in (open_steps or []))[:2000] or "(none)",
           "\n".join(gaps or [])[:2000] or "(none)")
    )


def verify_turn(request_text, last_message, open_steps=None, gaps=None, cfg=None):
    """`{"ok": bool, "missing": [...]}`, or None when the verifier cannot answer.

    None means "no verdict" (disabled, no model, malformed reply) — the caller
    must then close on the model's own word, exactly as before.
    """
    cfg = cfg or config()
    if not cfg.get("enabled", True):
        return None
    prompt = _prompt(request_text, last_message, open_steps, gaps)
    # 2026-12-07 (operator: "can you continue work? realize the aim of all of that"):
    # `model: ""` claimed to mean "the subagent role chain", but the call reached
    # `providers.resolve(None)` -> `default_ref()`: ONE model, no chain. That made
    # the config comment false AND kept the original defect alive one layer down —
    # if the default model is the one having a bad day (a 403 key, an empty reply),
    # `ask_json` returns None and the verifier silently answers "no verdict" for
    # every turn, which is exactly what the operator could not see.
    #
    # Now the empty value WALKS the chain: the first candidate that returns
    # parseable JSON wins, and a dead head is skipped instead of swallowing the
    # verdict. An EMPTY chain (no `roles.subagent` configured) falls back to the
    # single `None` call, so this changes nothing for a setup that only has a
    # default model.
    models = _candidates(cfg)
    for model in models:
        got = judge.ask_json(prompt, model)
        if got is None or "_raw" in got:
            continue
        return {"ok": bool(got.get("complete")), "missing": got.get("missing") or []}
    return None


def _candidates(cfg):
    """The model refs to try, in order. `[]` means "one call on the default".

    An EXPLICIT `turn_verify.model` is honoured alone (the operator named it, so
    it is the contract). An EMPTY one resolves through
    `routing.model_chain("subagent")` — the role chain this config documents —
    with the configured default appended as a last resort when the chain does not
    already end with it. Every entry is a config string: nothing is hardcoded.
    """
    explicit = str(cfg.get("model") or "").strip()
    if explicit:
        return [explicit]
    try:
        from longrun.model import providers, routing
        chain = [str(r) for r in (routing.model_chain("subagent") or []) if r]
        default = providers.default_ref()
        if default and default not in chain:
            chain.append(default)
        return chain
    except Exception:  # noqa: BLE001 — no chain is not an error: one call on the default
        return []
