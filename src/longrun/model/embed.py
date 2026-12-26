"""Embeddings for the knowledge index (JAG-397 / JAG-403).

Stdlib-only and OpenAI-compatible. A batch of texts is embedded through, in order:

1. the configured embedding model ref (``<provider>:<model>``, e.g.
   ``openrouter:openai/text-embedding-3-small``) resolved via the providers table;
2. the local llama.cpp router (``ROUTER_BASE + /v1/embeddings``, model ``default``).

Every failure is non-fatal: callers fall back to lexical (bm25) retrieval, so the
index works with no embedding model at all.

JAG-403: ``embed_texts`` now returns ``(vecs, usage)`` where ``usage`` is a dict
with at least ``tokens`` (the API-reported prompt_tokens, or an estimate) and
optionally ``cost_usd`` (the EXACT USD cost reported by OpenRouter in
``usage.cost``). Callers (``vectors.embed_chunks``) feed the cost into the
embedding cost log.
"""
import json
import os
import threading
import urllib.error
import urllib.request

# Offered in the Models settings dropdown (OpenRouter's embedding catalogue).
SUGGESTED = [
    "openrouter:openai/text-embedding-3-small",
    "openrouter:openai/text-embedding-3-large",
    "openrouter:qwen/qwen3-embedding-8b",
    "openrouter:mistralai/mistral-embed",
    "openrouter:google/gemini-embedding-001",
]

# 2026-12-09 (operator: "the build leaves an error but says only '0 of 4810'"):
# every provider failure used to vanish into `return None`, so the index could
# not say WHY it embedded nothing. Keep the last reason per thread (the indexer
# embeds on its own worker), and let the caller publish it with the count.
_LAST = threading.local()


def _offline():
    """True when this process promised not to touch the network (`LONGRUN_OFFLINE`).

    The same total promise `model.providers._offline` enforces for probes and
    metadata fetches (operator rule, 2026-12-08: an offline run opens NO socket
    at all). This module missed it: under OFFLINE=1 `embed_texts` still POSTed
    to the configured provider and could wake the local router, so a battery
    run embedded fixtures with the REAL model and spent real API credit
    (measured 2026-12-15, pin e27abe503086).
    """
    return str(os.environ.get("LONGRUN_OFFLINE") or "").strip().lower() \
        in ("1", "true", "yes", "on")


def _set_error(message):
    _LAST.error = message


def last_error():
    """Why the last batch produced no vectors — '' when it succeeded."""
    return str(getattr(_LAST, "error", "") or "")


def _body_excerpt(raw, limit=160):
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    text = " ".join(text.split())
    try:
        doc = json.loads(text)
        err = doc.get("error") if isinstance(doc, dict) else None
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("detail") or text)
        elif isinstance(err, str):
            text = err
    except Exception:  # noqa: BLE001 — a non-JSON body is still useful text
        pass
    text = text.replace("https://", "[url]").replace("http://", "[url]")
    return text[:limit].strip()


def model_ref():
    """The configured embedding model ref ('' = lexical only)."""
    try:
        from longrun.memory import indexcfg
        return indexcfg.embed_model()
    except Exception:  # noqa: BLE001
        return ""


def _post(url, headers, model, texts, timeout):
    body = json.dumps({"model": model, "input": list(texts)}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(600)
        except Exception:  # noqa: BLE001 — a body-less HTTPError still has a code
            raw = b""
        _set_error("HTTP %s%s" % (e.code, (": " + _body_excerpt(raw)) if raw else ""))
        return None
    except Exception as e:  # noqa: BLE001
        _set_error("%s: %s" % (type(e).__name__, str(e)[:160]))
        return None
    items = data.get("data")
    if not isinstance(items, list):
        _set_error("embedding endpoint returned no `data` list")
        return None
    out = [None] * len(texts)
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            i = int(it.get("index", 0))
        except (TypeError, ValueError):
            i = 0
        vec = it.get("embedding")
        if isinstance(vec, list) and 0 <= i < len(out):
            out[i] = [float(x) for x in vec]
    if any(v is None for v in out):
        _set_error("embedding endpoint returned %d of %d vectors"
                   % (sum(1 for v in out if v is not None), len(out)))
        return None
    usage = data.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    out_usage = {
        "tokens": int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0),
        # OpenRouter returns `usage.cost` in USD — the EXACT cost for this call.
        "cost_usd": (float(usage["cost"]) if isinstance(usage.get("cost"),
                                                       (int, float)) else None),
    }
    _set_error(None)
    return out, out_usage


# 2026-12-18 (operator: "no hardcode … synced in real time with config files"): the
# HTTP timeout is the config key `embed_timeout_s`, resolved at CALL time — a
# module-level default froze it until a restart.
DEFAULT_TIMEOUT_S = 30


def _timeout_s():
    """The embedding HTTP timeout, read live from the config chain."""
    from longrun.memory import indexcfg as _cfg
    return max(1, _cfg.tuning_int("embed_timeout_s", DEFAULT_TIMEOUT_S))


_LOCAL_MODELS: dict = {}
_LOCAL_LOCK = threading.Lock()


def _embed_local(mid, texts):
    """On-device embedding via sentence_transformers (local: refs).

    Returns (vecs, usage) or (None, usage-with-error); sets last_error()
    with the exact cause. NEVER falls back to the router chat model.
    """
    try:
        with _LOCAL_LOCK:
            model_obj = _LOCAL_MODELS.get(mid)
            if model_obj is None:
                from sentence_transformers import SentenceTransformer
                model_obj = SentenceTransformer(mid)
                _LOCAL_MODELS[mid] = model_obj
    except Exception as e:  # noqa: BLE001 — loader failure is the exact cause
        reason = "local embedding load failed for %s: %s: %s" % (mid, type(e).__name__, str(e)[:300])
        _set_error(reason)
        return None, {"tokens": 0, "cost_usd": None, "error": reason}
    try:
        raw = model_obj.encode(list(texts))
        vecs = [[float(x) for x in row] for row in raw]
    except Exception as e:  # noqa: BLE001
        reason = "local embedding encode failed for %s: %s: %s" % (mid, type(e).__name__, str(e)[:300])
        _set_error(reason)
        return None, {"tokens": 0, "cost_usd": None, "error": reason}
    if len(vecs) != len(texts) or any(not v for v in vecs):
        reason = "local embedding for %s returned %d of %d vectors" % (mid, len(vecs), len(texts))
        _set_error(reason)
        return None, {"tokens": 0, "cost_usd": None, "error": reason}
    _set_error(None)
    tokens = sum(max(1, len(str(t).split())) for t in texts)
    return vecs, {"tokens": tokens, "cost_usd": 0.0}


def embed_texts(texts, model=None, timeout=None):
    """Embed a batch -> (list of float vectors, usage dict) or (None, {}).

    Backward-compatible shape: a non-None ``vecs`` indicates success. The
    ``usage`` dict carries ``tokens`` and (for OpenRouter) the EXACT ``cost_usd``.
    """
    timeout = int(timeout) if timeout else _timeout_s()
    texts = [t for t in (texts or []) if isinstance(t, str) and t.strip()]
    _set_error(None)
    if not texts:
        return [], {"tokens": 0, "cost_usd": None}
    if _offline():
        # Killswitch first, before ANY network path (provider or local
        # router): an offline process embeds nothing and says why, so every
        # caller degrades to lexical retrieval exactly as on a dead endpoint.
        reason = "offline: embeddings are disabled (LONGRUN_OFFLINE=1)"
        _set_error(reason)
        return None, {"tokens": 0, "cost_usd": None, "error": reason}
    ref = (model if model is not None else model_ref()) or ""
    # local: refs are on-device (sentence_transformers) — never the HTTP
    # provider table and NEVER the router chat "default" fallback below.
    if ref.startswith("local:"):
        return _embed_local(ref[len("local:"):].strip(), texts)
    provider_error = ""
    if ref:
        try:
            from longrun.model import providers
            hit = providers.resolve(ref)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            p, mid = hit
            base = (p.get("base_url") or "").rstrip("/")
            if base:
                out = _post(base + "/embeddings", providers.headers(p), mid, texts, timeout)
                if out is not None:
                    return out
                # 2026-12-14: the provider failure was MASKED by the local
                # fallback's own error (the fallback overwrote `last_error`),
                # so a key/model failure read as "no embeddings endpoint
                # answered" with the real cause lost. Keep the provider's
                # reason — it is the actionable one.
                provider_error = last_error()
    try:
        from longrun.model import rllm
        base = (getattr(rllm, "ROUTER_BASE", "") or "").rstrip("/")
    except Exception:  # noqa: BLE001
        base = ""
    if base:
        out = _post(base + "/v1/embeddings", {"Content-Type": "application/json"},
                    "default", texts, timeout)
        if out is not None:
            return out
    reason = provider_error or last_error() or "no embeddings endpoint answered"
    _set_error(reason)
    return None, {"tokens": 0, "cost_usd": None, "error": reason}


def probe(model=None, timeout=None):
    """One test embedding -> {'ok', 'model', 'dim'|'error'} (for the UI / Model Test)."""
    ref = model if model is not None else model_ref()
    vec, _ = embed_texts(["dimension probe"], model=ref,
                         timeout=timeout if timeout else _timeout_s())
    if not vec:
        return {"ok": False, "model": ref or "(local default)",
                "error": "no embeddings endpoint answered"}
    return {"ok": True, "model": ref or "(local default)", "dim": len(vec[0])}
