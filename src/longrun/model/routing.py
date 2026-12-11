#!/usr/bin/env python3
"""Longrun multi-model routing — v0.3 role-based model selection + fallback.

The llama.cpp router on :8080 exposes a roster of models (some loaded, some
unloaded). Routing picks the model per *role* (chat, planner, agent, subagent,
summarizer) by matching configured alias patterns against the live roster,
preferring loaded models. There are NO implicit fallbacks: a role resolves to a
single model via its `pattern` unless the user configures explicit `fallbacks`.

Config: `config/routing.yaml` (edited via POST /api/routing):

    roles:
      chat:     {pattern: "nex-n25-mini", fallbacks: []}
      planner:  {pattern: "qwen", fallbacks: []}
      ...
    default_fallbacks: []          # empty by default — never decided for you

Matching is a case-insensitive substring match on the roster alias, in the
order the patterns appear. `pick()` returns None only if the roster itself is
unreachable — callers then keep their current default behaviour.
"""

import copy
import os
import re
import threading
import time

from longrun.tools import registry
from longrun.util import paths as _paths
from longrun.util.dataio import dump_yaml as _yaml_dump, load_yaml
from longrun.util.fswrite import write_text

REPO = registry.REPO
CONFIG_PATH = os.path.join(REPO, "config", "routing.yaml")


def _base_path():
    """The shipped routing file (tracked, commented) — read, never written."""
    env = os.environ.get("LONGRUN_ROUTING_CFG")
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    return CONFIG_PATH


def _overlay_path():
    """The operator's routing delta (gitignored) — the ONLY file a save writes.

    Same split as decisions/hooks/cascade/rerank/index/tools: the shipped file
    keeps its documentation and the overlay wins key-by-key, so a WebUI edit
    survives restarts, pulls and worktree merges instead of dirtying the
    tracked file (2026-12-11: a WebUI routing save rewrote
    ``config/routing.yaml`` itself, so the next git op could wipe it).
    """
    env = os.environ.get("LONGRUN_ROUTING_OVERLAY")
    if env and env.strip():
        return os.path.abspath(os.path.expanduser(env.strip()))
    return os.path.join(_paths.DATA_DIR, "routing.overlay.yaml")

DEFAULT_CONFIG = {
    # JAG-403: NO hardcoded fallback chains. Each role picks its model by
    # `pattern` (substring match on the live roster) only. A user who wants a
    # failover chain can add `fallbacks` per role (CLI/UI or config/routing.yaml).
    # JAG-455: there is NO `planner` role. The planner call always runs on the
    # turn's own model (`turn_model`) — a separate planner model silently made a
    # session pinned to a cloud model burn the LOCAL weights.
    # JAG-461: NO hardcoded model aliases/patterns EITHER. A shipped pattern like
    # `glm` made a role silently match a LOCAL GGUF alias and the router autoloaded
    # it. Roles carry NO default here; config/routing.yaml is the single source of
    # truth, and an unconfigured role falls through to `default_model()` (cloud).
    "roles": {"chat": {}, "agent": {}, "subagent": {}, "summarizer": {}, "architect": {}},
    "default_fallbacks": [],
}

# JAG-509: a role may FOLLOW the model the chat is using right now instead of a
# fixed ref. `roles.<role>.model: "@chat"` stores that intent; the caller that
# knows the session resolves it at call time (`httpapi._summarize_with_llm`). A
# sentinel is never a real model ref, so it is kept OUT of `model_chain()` — the
# failover chain must never try to send "@chat" to a provider.
CHAT_MODEL_REF = "@chat"
_DYNAMIC_REFS = (CHAT_MODEL_REF,)


# ------------------------------------------------------------ cost allow-list --
# cf924a25168d: an OPTIONAL cost valve, shipped OFF (`allowed_models: []`). The operator
# chooses models in `roles`; filling this list refuses to PAY for anything outside
# it. When non-empty it is enforced at the ONE point a model is chosen
# (role_model / pick / model_chain / turn_model) and at the ONE point a call is
# dispatched (server.stream_with_fallback). A LOCAL provider and an UNRESOLVED ref
# (a llama.cpp alias, or a synthetic id in a test) are never blocked: neither can
# spend money at a cloud provider.
ALLOWED_KEY = "allowed_models"
_WARNED: set[str] = set()


def allowed_models():
    """The operator's cost allow-list of `provider:model` refs ([] = no restriction)."""
    try:
        raw = load_config().get(ALLOWED_KEY) or []
    except Exception:  # noqa: BLE001 — a config probe must never break routing
        return []
    return [str(r).strip() for r in raw if str(r or "").strip()]


def _is_paid(ref):
    """True when `ref` resolves to a NON-local provider, i.e. a call that costs money.

    An unresolved ref is NOT paid: a llama.cpp roster alias or a test's synthetic
    model never reaches a cloud provider through `providers.resolve`.
    """
    try:
        from longrun.model import providers
        hit = providers.resolve(ref)
    except Exception:  # noqa: BLE001
        return False
    if not hit:
        return False
    p, _mid = hit
    return not bool(p.get("local"))


def model_allowed(ref):
    """Whether this machine may spend on `ref` (cf924a25168d).

    No allow-list configured → everything is allowed. A local provider or an
    unresolved ref → allowed (it cannot cost anything). A paid ref → allowed only
    when it matches an entry, either full (`provider:model`) or by its bare
    `model` id (so `deepseek-flash` matches `deepseek:deepseek-flash`).
    """
    allowed = allowed_models()
    if not allowed or not ref or is_dynamic_ref(ref):
        return True
    if not _is_paid(ref):
        return True
    want = str(ref).strip().lower()
    for a in allowed:
        na = str(a).strip().lower()
        if want == na:
            return True
        if ":" in na and want == na.split(":", 1)[1]:
            return True
    return False


def enforce(ref):
    """`ref` when this machine may use it, else None (callers fall to the default)."""
    if not ref:
        return ref
    if model_allowed(ref):
        return ref
    if ref not in _WARNED:
        _WARNED.add(ref)
        import sys
        print("Longrun: model %r is outside allowed_models — using an authorized one instead."
              % (ref,), file=sys.stderr, flush=True)
    return None


def is_dynamic_ref(ref):
    """True when `ref` is a call-time sentinel, not a `provider:model` ref."""
    return str(ref or "").strip().lower() in _DYNAMIC_REFS


_lock = threading.RLock()
_cache = None
_cache_mtime = None


def _read_doc(path):
    """One YAML mapping from `path` ({} when absent/broken — never raises)."""
    try:
        with open(path, encoding="utf-8") as _f:
            data = load_yaml(_f.read(), default={})
    except OSError:
        return {}
    except Exception:  # noqa: BLE001 — a broken overlay must not break routing
        return {}
    return data if isinstance(data, dict) else {}


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _deep_merge(base, override):
    """Recursive mapping merge (lists/scalars replaced) — the overlay wins."""
    out = dict(base or {})
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _diff_overlay(cfg, base_data):
    """Only the keys of `cfg` that differ from the base file (same merge).

    A key the caller cleared to "" stays "" in the overlay (it shadows the
    base with a falsy value, which every `model` reader treats as unpinned),
    so clearing a pin never needs to rewrite the shipped file. But an empty
    value where the base has NOTHING (None/"") is not a difference at all —
    storing it would freeze an empty shadow over a default the ship may add
    later (measured 2026-12-11: a form round-trip wrote `pattern: ''` for
    every role), so it is skipped.
    """
    out = {}
    for k, v in (cfg or {}).items():
        b = (base_data or {}).get(k)
        if isinstance(v, dict) and isinstance(b, dict):
            d = _diff_overlay(v, b)
            if d:
                out[k] = d
        elif b != v and not (b in (None, "") and v in (None, "")):
            out[k] = copy.deepcopy(v)
    return out


def _srv():
    from longrun.core import server
    return server


def _yaml_load(text):
    """YAML (or JSON) config text; the shipped defaults on garbage (JAG-483)."""
    return load_yaml(text, default=dict(DEFAULT_CONFIG))


def load_config(reload=False):
    """Return the routing config as a deep COPY (DR-N).

    Layering (2026-12-11): DEFAULT_CONFIG <- shipped ``config/routing.yaml``
    <- the gitignored overlay. The shipped file is NEVER written — a save
    lands only in the overlay, so the operator's routes survive restarts,
    pulls and worktree merges.

    This used to hand out `_cache` itself: any caller that mutated what it
    received silently changed the live routing for every later turn — a second
    writer with no save, no audit row and no way to see who did it. A caller that
    wants a change to persist passes its copy to `save_config`.
    """
    global _cache, _cache_mtime
    with _lock:
        mt = (_mtime(_base_path()), _mtime(_overlay_path()))
        if _cache is not None and not reload and _cache_mtime == mt:
            return copy.deepcopy(_cache)
        base_path = _base_path()
        if os.path.isfile(base_path):
            with open(base_path, encoding="utf-8") as _f:
                base = _yaml_load(_f.read())
            if not isinstance(base, dict):
                base = dict(DEFAULT_CONFIG)
        else:
            base = dict(DEFAULT_CONFIG)
            try:
                os.makedirs(os.path.dirname(base_path), exist_ok=True)
                write_text(base_path, _yaml_dump(base))
            except OSError:
                pass
            base = _read_doc(base_path) or dict(DEFAULT_CONFIG)
        overlay = _read_doc(_overlay_path())
        _cache = _deep_merge(_deep_merge(dict(DEFAULT_CONFIG), base), overlay)
        _cache_mtime = (_mtime(base_path), _mtime(_overlay_path()))
        return copy.deepcopy(_cache)


def save_config(cfg):
    """Persist ONLY the delta vs the shipped file into the gitignored overlay.

    The shipped ``config/routing.yaml`` (and its comments) is never rewritten:
    the overlay the loader merges on top holds just what the operator changed,
    so a later change to the shipped defaults still reaches the operator and a
    WebUI save can never dirty the tracked file. Delete the overlay to revert.
    The cache holds the merged view, so the next turn already uses the save.
    """
    global _cache, _cache_mtime
    with _lock:
        base = _read_doc(_base_path())
        overlay = _diff_overlay(cfg or {}, base)
        opath = _overlay_path()
        if overlay:
            os.makedirs(os.path.dirname(opath), exist_ok=True)
            write_text(opath, _yaml_dump(overlay))
        else:
            # Nothing differs from the ship: no overlay file at all, so the
            # data home stays clean and "delete the overlay to revert" is the
            # steady state, not a chore (self-heals clutter written before).
            try:
                if os.path.isfile(opath):
                    os.unlink(opath)
            except OSError:
                pass
        _cache = _deep_merge(_deep_merge(dict(DEFAULT_CONFIG), base), overlay)
        _cache_mtime = (_mtime(_base_path()), _mtime(opath))


def _roster():
    try:
        return _srv().router_models()
    except Exception:
        return []


def _match(patterns, roster, loaded_only=True):
    """First roster alias matching any pattern (substring, case-insensitive).

    JAG-447r: a model the router reports as FAILED is never a candidate — before
    this, a pattern matching a broken model (e.g. the whole `glm` family) made the
    caller select something that could never load and hang until the load timeout
    (the root cause of "subagent timeout").
    """
    for pat in patterns:
        rx = re.compile(re.escape(str(pat)), re.I)
        for m in roster:
            if m.get("failed"):
                continue
            if loaded_only and not m.get("loaded"):
                continue
            if rx.search(m.get("alias") or ""):
                return m["alias"]
    if loaded_only:
        # nothing loaded matched: fall back to any matching (non-failed) alias
        return _match(patterns, roster, loaded_only=False)
    return None


def pick(role, preferred=None):
    """Choose the model alias for a role.

    Order: explicit `preferred` (if present in the roster) → role pattern
    (loaded first) → role fallbacks → default fallbacks → any loaded model.
    With no configured fallbacks this resolves to the role pattern only.
    Returns None if the roster is empty (caller keeps its own default).
    """
    cfg = load_config()
    roster = _roster()
    base = None
    if roster:
        if preferred and model_allowed(preferred):
            # JAG-462: match the pin CASE-INSENSITIVELY and never return a model the
            # router marked FAILED — `==` missed a pin whose casing differed from the
            # roster alias (silently falling through to the role pattern, i.e. the
            # operator's chosen model got replaced) and also bypassed the JAG-447r guard.
            p = str(preferred).strip().lower()
            for m in roster:
                if m.get("failed"):
                    continue
                if str(m.get("alias") or "").strip().lower() == p:
                    base = m["alias"]
                    break
        if base is None:
            entry = (cfg.get("roles") or {}).get(role) or {}
            chain = [entry.get("pattern")] + list(entry.get("fallbacks") or []) + \
                    list(cfg.get("default_fallbacks") or [])
            # cf924a25168d: a paid model outside `allowed_models` is not a candidate.
            chain = [c for c in chain if c and model_allowed(c)]
            base = _match(chain, roster)
    try:
        from longrun.core import matrix as _mtx
        override = _mtx.call_hook("model", "pick_model", role, base, default=base)
        if isinstance(override, str) and override.strip() and model_allowed(override.strip()):
            return override.strip()
    except Exception:  # noqa: BLE001
        pass
    return base


def role_model(role):
    """Explicit model ref configured for a role (e.g. roles.summarizer.model).

    JAG-160: lets the WebUI pin an EXACT model (a local alias OR a
    ``provider:model`` ref) instead of a substring pattern. Returns None when
    unset, so callers keep the pattern/fallback behaviour of ``pick()``.
    """
    entry = (load_config().get("roles") or {}).get(role) or {}
    m = entry.get("model") or None
    # cf924a25168d: a paid pin outside `allowed_models` resolves to None, so the caller
    # falls through to the authorized default instead of spending on it.
    return m if (m and model_allowed(m)) else None


def turn_model(sess=None, model=None):
    """The ONE model a turn runs on — and therefore the model its planner runs on.

    JAG-455: there is deliberately NO separate planner model. The resolution is
    IDENTICAL to the answering call: an explicit request model, else the session's
    pinned model, else the harness default. `roles.planner` is NOT consulted: it
    matched `pattern: qwen`, i.e. the LOCAL weights, so a session pinned to a cloud
    model still ran its planner on the local GPU (and the router's autoload loaded
    it). A harness comparison must test ONE model — never a mix where a stronger or
    cheaper helper model answers part of the turn.

    `sess` may be a session dict OR a session id (str). Never raises; returns None
    only if the default itself cannot be resolved.
    """
    if model:
        m = enforce(model)
        if m:
            return m
        # cf924a25168d: an unauthorized explicit/session pin is not a hard error — the turn
        # runs on the authorized default, and `enforce` has already warned once.
    pin = None
    if isinstance(sess, dict):
        pin = sess.get("model")
    elif isinstance(sess, str) and sess:
        try:
            pin = (_srv().load_session(sess) or {}).get("model")
        except Exception:  # noqa: BLE001 — a missing store must not break a turn
            pin = None
    if pin:
        p = enforce(pin)
        if p:
            return p
    try:
        d = _srv().default_model()
    except Exception:  # noqa: BLE001
        return None
    if d and not model_allowed(d):
        allowed = allowed_models()
        if allowed:
            return allowed[0]
    return d


def runtime_facts(sess=None, model=None):
    """Who answers THIS turn: the model ref, provider, local flag and endpoint.

    ONE derivation behind the prompt's runtime line and `self.info.llm`: an agent
    that cannot name its own model invents one (measured live 2026-11-14: asked
    "am I speaking with the local model?", the agent could only describe the
    router URL). Never raises, and never probes the router: the resolution is
    explicit model → session pin → configured default, all config-only, because
    this runs on every prompt render.
    """
    from longrun.model import providers
    ref, source = None, None
    if model:
        ref, source = model, "explicit"
    else:
        pin = None
        if isinstance(sess, dict):
            pin = sess.get("model")
        elif isinstance(sess, str) and sess:
            try:
                pin = (_srv().load_session(sess) or {}).get("model")
            except Exception:  # noqa: BLE001 — a missing store must not break self-knowledge
                pin = None
        if pin and not is_dynamic_ref(pin):
            ref, source = pin, "session"
    if not ref:
        try:
            ref, source = providers.default_ref(), "default"
        except Exception:  # noqa: BLE001
            ref, source = None, None
    try:
        fact = providers.describe(ref)
    except Exception:  # noqa: BLE001 — self-knowledge must never break a turn
        fact = {"model": ref, "provider": None, "model_id": ref,
                "kind": None, "local": None, "base_url": None, "resolved": False}
    fact["source"] = source
    try:
        from longrun.model import rllm as _rllm
        fact["router"] = _rllm.ROUTER_BASE
    except Exception:  # noqa: BLE001
        fact["router"] = None
    return fact


def model_chain(role):
    """Literal model refs for a role, primary first: [explicit model] + fallbacks.

    JAG-448: unlike ``fallback_chain`` (which matches ALIAS patterns against the
    live LOCAL llama.cpp roster), these are FULL ``provider:model`` refs resolved
    by ``providers.resolve()`` — used by the agent/subagent loop which calls the
    endpoint directly (cloud or local) and needs a real failover for cloud models
    (e.g. the subagent's OpenRouter GLM with a Meta contributor fallback). Every
    entry is a string from config — NOTHING is hardcoded — and returns [] when
    the role has no explicit model/fallbacks, so callers keep ``pick()``.

    JAG-509: a call-time sentinel (``@chat``) is DROPPED — it is not a
    ``provider:model`` ref, so it can never sit in the failover chain.
    """
    cfg = load_config()
    entry = (cfg.get("roles") or {}).get(role) or {}
    chain = [entry.get("model")] + list(entry.get("fallbacks") or []) + \
            list(cfg.get("default_fallbacks") or [])
    out, seen = [], set()
    for ref in chain:
        ref = str(ref or "").strip()
        # cf924a25168d: never offer a paid model outside `allowed_models` as a candidate.
        if ref and ref not in seen and not is_dynamic_ref(ref) and model_allowed(ref):
            out.append(ref)
            seen.add(ref)
    return order_candidates(out)


# ---------------------------------------------------------- I-2 quota cooldown --
# A provider that answers 429 has a CLOSED window for a while. The turn already
# fails over (`api_v02` / `stream_with_fallback` walk the chain), but without a
# memory of the 429 the NEXT turn puts the same model first again and pays one
# doomed call + its latency. Process-local on purpose: a restart forgets it,
# which is correct for a transient quota, and nothing is written to disk.
_EXHAUSTED = {}                 # model ref -> monotonic deadline
_EXHAUSTED_LOCK = threading.Lock()
QUOTA_DEFAULT_COOLDOWN = 3600.0  # seconds, when the transport reports no hint


def quota_cooldown_on():
    """Whether I-2 applies (config `quota_cooldown`, default on)."""
    try:
        return bool(load_config().get("quota_cooldown", True))
    except Exception:  # noqa: BLE001 — a config probe must never break routing
        return True


def note_exhausted(model, secs=None):
    """Remember that `model` hit a quota wall for `secs` (default 1h).

    Returns the deadline (monotonic seconds) or None when nothing was recorded.
    A non-positive `secs` CLEARS the note (the operator/`retry_not_before_s=0`
    saying "try it now").
    """
    ref = str(model or "").strip()
    if not ref or not quota_cooldown_on():
        return None
    try:
        wait = float(secs if secs is not None else QUOTA_DEFAULT_COOLDOWN)
    except (TypeError, ValueError):
        wait = QUOTA_DEFAULT_COOLDOWN
    wait = max(0.0, min(wait, 24 * 3600.0))
    if wait <= 0:
        with _EXHAUSTED_LOCK:
            _EXHAUSTED.pop(ref, None)
        return None
    deadline = time.monotonic() + wait
    with _EXHAUSTED_LOCK:
        _EXHAUSTED[ref] = deadline
    return deadline


def is_exhausted(model):
    """True while `model` is inside a recorded quota window (expires in place)."""
    ref = str(model or "").strip()
    if not ref:
        return False
    with _EXHAUSTED_LOCK:
        deadline = _EXHAUSTED.get(ref)
        if deadline is None:
            return False
        if deadline <= time.monotonic():
            _EXHAUSTED.pop(ref, None)
            return False
        return True


def order_candidates(chain):
    """Exhausted models LAST, order otherwise unchanged, never emptied (I-2).

    A single-model chain still returns that model: a closed quota must cost a
    retry, never a dead end.
    """
    items = []
    for m in (chain or []):
        ref = str(m or "").strip()
        if ref and ref not in items:
            items.append(ref)
    if len(items) < 2 or not quota_cooldown_on():
        return items
    fresh = [m for m in items if not is_exhausted(m)]
    tired = [m for m in items if is_exhausted(m)]
    return fresh + tired


def fallback_chain(role):
    """Full alias candidates for a role, resolved against the roster.

    Used for live-call fallback: when the primary model fails, the caller
    retries down this chain. Empty unless the user configured fallbacks.
    """
    cfg = load_config()
    roster = _roster()
    entry = (cfg.get("roles") or {}).get(role) or {}
    chain = [entry.get("pattern")] + list(entry.get("fallbacks") or []) + \
            list(cfg.get("default_fallbacks") or [])
    chain = [c for c in chain if c]
    out, seen = [], set()
    for pat in chain:
        alias = _match([pat], roster, loaded_only=False)
        if alias and alias not in seen:
            out.append(alias)
            seen.add(alias)
    return out


def status():
    roster = _roster()
    cfg = load_config()
    roles = {}
    for role in (cfg.get("roles") or {}):
        roles[role] = {
            "model": (cfg.get("roles", {}).get(role) or {}).get("model"),
            # 2026-11-18 (round 77): an exact `model:` pin is what the harness
            # actually runs — every consumer uses `role_model(role) or pick(role)`
            # — so reporting only the roster pick made every pinned role (optimizer,
            # architect, reviewer…) read `selected: null` on /api/routing.
            "selected": role_model(role) or pick(role),
            "chain": fallback_chain(role),
        }
    return {"config": cfg, "roster": roster, "roles": roles,
            "config_path": CONFIG_PATH, "overlay_path": _overlay_path(),
            "base_path": _base_path()}


def update(body):
    """POST /api/routing — update role patterns/fallbacks, persist to yaml."""
    cfg = load_config()
    roles = body.get("roles") or {}
    for role, entry in roles.items():
        cur = cfg.setdefault("roles", {}).setdefault(role, {})
        if "model" in entry:
            # JAG-160: explicit model ref (local alias or provider:model); an
            # empty value clears the pin and restores pattern-based selection.
            # 2026-12-11: the save is a gitignored overlay over a read-only
            # base, so "clear" shadows the base with "" (falsy = unpinned for
            # every `model` reader) instead of deleting a key from the base.
            cur["model"] = str(entry.get("model") or "")
        if "pattern" in entry:
            cur["pattern"] = str(entry["pattern"])
        if "fallbacks" in entry:
            cur["fallbacks"] = [str(f) for f in entry["fallbacks"]]
    if "default_fallbacks" in body:
        cfg["default_fallbacks"] = [str(f) for f in body["default_fallbacks"]]
    save_config(cfg)
    return status()
