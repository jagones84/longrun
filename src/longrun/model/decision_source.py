#!/usr/bin/env python3
"""The DECISION source — ONE role, ONE resolver for every small-model scorer.

The harness has two SHADOW scorers that used to be wired sideways, each
with its own private idea of which small model it ran:

  * `model/tier_shadow.py`        — the difficulty-tier CHOICE
    (its own `{enabled, checkpoint, jevlike_path}` section);
  * `harness/after_stage_shadow.py` — the claim-SUPPORT cosine verdict
    (the memory embedder, named by a module constant).

Since 2026-12-21 (operator) there is ONE decision model for the harness,
selected by ONE row of the ONE model list: `roles.decision.model` in the
routing config — the same list Settings ▸ Models renders and writes, no
second list anywhere. This module is the only reader of that role. The
ref grammar:

  ""                       no decision model: choice shadow ABSENT; the
                           support shadow keeps its embedding scorer
                           (claim support is an embedding capability —
                           see harness/after_stage_shadow.py).
  jevlike:<checkpoint>     a LOCAL jevlike (option-attention choice
                           scorer). Empty checkpoint = the data-home
                           default (<data home>/tier_shadow/model.pt);
                           the code clone is `decision.jevlike_path`.
  local:<model>            a local chat model, used as a judge.
  <provider>:<model>       a provider chat model, used as a judge
                           (PAID — the operator's explicit choice, and
                           the cost lock still applies via role_model).
  <provider>:<...embed...> an embedding ref (id contains `embed` or
                           `minilm`): choice by cosine over the option
                           texts, support by the embedding scorer.

Capabilities differ by kind, honestly: a jevlike serves CHOICE only; a
chat judge serves choice and per-claim support; an embedding source
serves support natively and choice by cosine. A source that cannot serve
a capability returns None for it — the caller fails open (shadow absent
or on its documented fallback), never a guessed verdict.

Parameters live in the `decision` section of the SAME routing config
(`enabled` master switch for both shadows, `jevlike_path`); defaults in
`routing.DEFAULT_CONFIG`. Nothing here is hardcoded from user data.

Pure resolver: no model is loaded and no call is made at import; every
factory fails open (None) on any error.
"""
from __future__ import annotations

import os

#: Defaults for the `decision` section (routing.DEFAULT_CONFIG carries
#: the same values; this copy is the fail-open floor for a partial cfg).
_DEFAULTS = {"enabled": True,
             "jevlike_path": "~/Repositories/third-parties/jevlike"}

#: A chat-judge support scorer bounds its calls: at most this many claims
#: per answer, evidence joined to at most this many chars.
MAX_JUDGE_CLAIMS = 12
MAX_EVIDENCE_CHARS = 6000


def parse_ref(ref):
    """Parse a decision ref into {kind, ref, checkpoint, provider, model}.

    kind is one of "jevlike" | "chat" | "embedding" | None. Never raises.
    """
    out = {"kind": None, "ref": "", "checkpoint": "", "provider": "",
           "model": ""}
    ref = str(ref or "").strip()
    if not ref or ref == "@chat":
        return out
    out["ref"] = ref
    if ref.lower().startswith("jevlike:"):
        out["kind"] = "jevlike"
        out["checkpoint"] = ref.split(":", 1)[1].strip()
        return out
    provider, _, model = ref.partition(":")
    out["provider"] = provider.strip()
    out["model"] = model.strip()
    low = model.lower()
    if "embed" in low or "minilm" in low:
        out["kind"] = "embedding"
    else:
        out["kind"] = "chat"
    return out


def section(config=None):
    """The effective `decision` section: defaults <- routing config."""
    out = dict(_DEFAULTS)
    try:
        from longrun.model import routing
        cfg = config if isinstance(config, dict) else routing.load_config()
        live = (cfg or {}).get("decision")
        if isinstance(live, dict):
            out.update({k: v for k, v in live.items() if v is not None})
    except Exception:  # noqa: BLE001 — a config hiccup = defaults
        pass
    return out


def resolve(config=None):
    """The resolved decision source, or None (disabled / no role set).

    {ref, kind, checkpoint, provider, model, jevlike_path, enabled}.
    Reads `roles.decision.model` through `routing.role_model`, so the
    cost lock applies to a paid ref exactly as for any other role.
    """
    try:
        from longrun.model import routing
        if isinstance(config, dict):
            ref = routing.role_model("decision", config)
        else:
            ref = routing.role_model("decision")
    except Exception:  # noqa: BLE001 — resolution must never break a run
        return None
    parsed = parse_ref(ref)
    if parsed["kind"] is None:
        return None
    sec = section(config)
    if not sec.get("enabled", True):
        return None
    parsed["jevlike_path"] = str(sec.get("jevlike_path") or
                                 _DEFAULTS["jevlike_path"])
    parsed["enabled"] = True
    return parsed


def _jevlike_probs(text, options, src):
    """Probabilities over `options` from the local jevlike checkpoint.

    Reuses tier_shadow's once-loaded predictor state (one checkpoint per
    process — the one the decision ref names, or the data-home default).
    """
    from longrun.model import tier_shadow as _ts
    cfg = {"checkpoint": src.get("checkpoint") or "",
           "jevlike_path": src.get("jevlike_path") or ""}
    if not _ts._load_predictor(cfg):
        return None
    import torch
    from jevlike.data import ChoiceExample
    batch = _ts._STATE["collator"](
        [ChoiceExample(str(text), list(options), 0)])
    batch = {k: v.to(_ts._STATE["device"]) for k, v in batch.items()}
    with torch.no_grad():
        probs = _ts._STATE["model"](batch).softmax(-1)[0]
    return [round(float(p), 6) for p in probs[:len(options)].tolist()]


def _judge_choice(text, options, src):
    """One-hot probabilities from a chat judge picking ONE option."""
    from longrun.plan import judge
    listing = "\n".join("%d. %s" % (i, o) for i, o in enumerate(options))
    prompt = ("You are a decision model. Read the task, then choose "
              "exactly ONE of the options.\n\nTask:\n%s\n\nOptions:\n%s\n\n"
              "Reply with JSON only: {\"choice\": <option index>}"
              % (str(text)[:4000], listing))
    got = judge.ask_json(prompt, model=src["ref"])
    if not isinstance(got, dict):
        return None
    try:
        idx = int(got.get("choice"))
    except Exception:  # noqa: BLE001 — an unparseable verdict is no verdict
        return None
    if not 0 <= idx < len(options):
        return None
    return [1.0 if i == idx else 0.0 for i in range(len(options))]


def _embedding_choice(text, options, src):
    """Probabilities from cosine similarity to the option texts."""
    from longrun.memory.memory import embed_batch
    vecs = embed_batch([str(text)] + [str(o) for o in options])
    if not vecs:
        return None
    import math
    import numpy as np
    arr = np.asarray(vecs, dtype=float)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    arr = arr / norms
    sims = [float(arr[0] @ arr[i + 1]) for i in range(len(options))]
    top = max(sims) if sims else 0.0
    exps = [math.exp(s - top) for s in sims]
    tot = sum(exps) or 1.0
    return [round(e / tot, 6) for e in exps]


def choice_predict(options, config=None, src=None):
    """A predict_fn(text) -> [prob per option], or None when the
    configured decision source cannot serve a CHOICE (or is absent).

    The factory resolves ONCE; the returned function fails soft (None
    from the caller's perspective is handled there — a raise here is
    caught by the shadow's own fail-open contract).
    """
    if src is None:
        src = resolve(config)
    if src is None:
        return None
    options = list(options)
    if src["kind"] == "jevlike":
        return lambda text: _jevlike_probs(text, options, src)
    if src["kind"] == "chat":
        return lambda text: _judge_choice(text, options, src)
    if src["kind"] == "embedding":
        return lambda text: _embedding_choice(text, options, src)
    return None


def _judge_support(claims, evidence, src):
    """Per-claim support verdicts from a chat judge.

    Returns [{claim, score, supported}] (score 1.0/0.0 — a judge gives a
    verdict, not a calibrated probability; the record says so), or None
    when the judge cannot answer at all.
    """
    from longrun.plan import judge
    joined = "\n---\n".join(str(e) for e in evidence)[:MAX_EVIDENCE_CHARS]
    out = []
    answered = False
    for claim in list(claims)[:MAX_JUDGE_CLAIMS]:
        prompt = ("You are a decision model. Decide whether the EVIDENCE "
                  "supports the CLAIM.\n\nEvidence:\n%s\n\nClaim:\n%s\n\n"
                  "Reply with JSON only: {\"supported\": true} or "
                  "{\"supported\": false}" % (joined, str(claim)[:1000]))
        got = judge.ask_json(prompt, model=src["ref"])
        if not isinstance(got, dict) or "supported" not in got:
            out.append({"claim": claim, "score": 0.0, "supported": False})
            continue
        answered = True
        ok = bool(got.get("supported"))
        out.append({"claim": claim, "score": 1.0 if ok else 0.0,
                    "supported": ok})
    return out if answered else None


def support_scorer(config=None):
    """A scorer fn(claims, evidence_texts) -> per-claim verdicts, or
    None when the decision source does not serve SUPPORT.

    Only a chat judge serves support through this resolver. An embedding
    source's support IS `harness/after_stage_shadow.score` itself, and
    a jevlike (choice-only) or an unset role leaves that scorer in
    place — claim support is an embedding capability, and a choice-only
    model must not be forced into a verdict it cannot ground.
    """
    src = resolve(config)
    if src is None or src["kind"] != "chat":
        return None
    return lambda claims, evidence: _judge_support(claims, evidence, src)


def describe(config=None):
    """One-line human description of the resolved source (status/UI)."""
    src = resolve(config)
    if src is None:
        return "decision model: none configured (roles.decision.model unset)"
    return "decision model: %s (%s)" % (src["ref"], src["kind"])
