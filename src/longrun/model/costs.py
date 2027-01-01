#!/usr/bin/env python3
"""Live cost ledger for model calls (JAG-355, tightened in JAG-361).

The harness captures the provider's REAL `usage` on every LLM call. This module
prices each call and keeps a per-session ledger, so the UI can show the session
total AND the cost of every single API call while you work.

How the cost is computed — EXACT first, estimate second:

  1. EXACT — when the provider reports the charge itself, use it verbatim. Some
     gateways do (OpenRouter puts the billed USD in `usage.cost`, plus a
     `usage.cost_details` breakdown; the same number is re-fetchable from
     ``GET /api/v1/generation?id=<generation_id>``). No estimation is involved.
  2. ESTIMATE — otherwise price the REAL token counts against the rate table
     (USD per 1M tokens). The table may carry the prompt, the completion, the
     cache-read/cache-write rates and a fixed per-request fee, so a cache hit is
     billed at the cache rate instead of the full input rate.

Records carry ``src``: ``"provider"`` (exact) / ``"estimate"`` / ``None`` (no
known price -> ``usd: null``, NEVER a fake zero; a model priced explicitly 0 is
genuinely free).

Prices are resolved, in order, from:
  1. the `LONGRUN_PRICES` env var (JSON: ``{"model": [in, out]}``),
  2. ``config/prices.yaml`` (or ``config/prices.json``),
  3. ``data/prices.json`` — the cache written by :func:`refresh_openrouter`, which
     pulls OpenRouter's PUBLIC models endpoint (no API key required).

Provider-qualified references (``provider:model``) use an exact provider/model
price key. OpenRouter prices are scoped to OpenRouter; direct-provider prices use
explicit namespaced config or environment entries. Unqualified references retain
legacy basename matching.

Ledger: ``data/costs/<session>.json`` (override dir with LONGRUN_COSTS_DIR) —
an object ``{"entries": [<row>, ...], "rollup": {...}}``: `entries` is the
ROLLING window (bounded by MAX_CALLS and `cost_retention_days`), `rollup` the
CUMULATIVE all-time counters folded on EVERY append BEFORE the slice, so a
row falling out of the window can never shrink an all-time total. A ledger
written before the rollup existed is still a bare LIST of rows: it reads as
before and says its all-time numbers were only DERIVED from what survived.
Stdlib only.
"""
import json
import math
import os
import re
import threading
import time

from longrun.util.dataio import as_int, read_yaml as _read_doc
from longrun.util.fswrite import write_json
from longrun.util.paths import REPO_ROOT as REPO, DATA_DIR
from longrun.model import context_limits as _ctx_limits

COSTS_DIR = os.environ.get("LONGRUN_COSTS_DIR", os.path.join(DATA_DIR, "costs"))
_PRICES_YAML = os.environ.get("LONGRUN_PRICES_YAML",
                              os.path.join(REPO, "config", "prices.yaml"))
_PRICES_JSON = os.path.join(REPO, "config", "prices.json")
_CACHE_JSON = os.environ.get("LONGRUN_PRICES_FILE", os.path.join(DATA_DIR, "prices.json"))
OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
# JAG-527: the OFFICIAL provider-direct price page. The trailing slash matters:
# without it the docs site serves the "Your First API Call" page instead of the
# pricing table (verified over plain urllib, 49 KB vs 26 KB, no "CACHE HIT").
DEEPSEEK_PRICING = "https://api-docs.deepseek.com/quick_start/pricing/"
# These retired V4 identifiers are still accepted and billed at the Flash rate.
# `deepseek-chat` and `deepseek-reasoner` were retired and are not price aliases.
_FLASH_ALIASES = ("deepseek-v4-flash", "deepseek-v4-flash-vision-exp")
MAX_CALLS = 2000
# JAG-415: keep at most one month of the per-session ledger (space bound). Older
# calls are dropped on read, so the file shrinks the next time a call is recorded.
# 2026-12-18 (operator: "no hardcode … synced in real time"): ONE home for this
# window — `config/tools.yaml` → `limits.cost_retention_days`, shared with the
# embedding ledger (memory/costlog.py), which carried the same 30 a second time.
RETENTION_DEFAULT_DAYS = 30


def retention_days():
    """Days of cost history kept, read live from the config chain."""
    return max(0, _ctx_limits.limit("cost_retention_days"))


_lock = threading.RLock()
_prices = None
_prices_idx = None
_scoped_prices_idx = None
_price_stamp = None


def _sources_stamp():
    """mtime+size of the three price sources + LONGRUN_PRICES env (JAG-527: hot reload)."""
    out = [os.environ.get("LONGRUN_PRICES")]
    for p in (_CACHE_JSON, _PRICES_JSON, _PRICES_YAML):
        try:
            st = os.stat(p)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _f(v):
    """float(v) or None — a price field may be a string, a number or absent."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _f_or_zero(v):
    x = _f(v)
    return 0.0 if x is None else x


def _median(values):
    """Middle value of a numeric list, or None when empty (p50, like latency_ms_p50)."""
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)))
    return None if not vals else round(vals[len(vals) // 2], 3)


def _pair(v):
    """Normalise one price entry to (input_per_1m, output_per_1m) floats."""
    r = _rates(v)
    if r is None or r["in"] is None or r["out"] is None:
        return None
    return (r["in"], r["out"])


def _rates(v):
    """Full rate set (USD per 1M tokens) for one price entry, or None.

    Accepts the compact ``[in, out]`` form or the rich form
    ``{"in","out","cache_read","cache_write","request"}`` (``request`` is the
    fixed USD cost of one API call, not a per-token rate). Unknown fields are
    None so the caller can fall back sensibly.
    """
    if v is None:
        return None
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        return {"in": _f(v[0]), "out": _f(v[1]), "cache_read": None,
                "cache_write": None, "request": None}
    if isinstance(v, dict):
        r = {
            "in": _f(v.get("in", v.get("input", v.get("prompt")))),
            "out": _f(v.get("out", v.get("output", v.get("completion")))),
            "cache_read": _f(v.get("cache_read", v.get("input_cache_read"))),
            "cache_write": _f(v.get("cache_write", v.get("input_cache_write"))),
            "request": _f(v.get("request")),
        }
        # Optional per-provider off-peak multiplier (never part of the shared
        # shape, so existing exact-equality consumers keep working).
        off = _f(v.get("off_peak"))
        if off is not None:
            r["off_peak"] = off
        return r if (r["in"] is not None or r["out"] is not None) else None
    return None


# DeepSeek is the one provider that publishes a TIME-OF-DAY price: peak hours are
# 01:00-04:00 and 06:00-10:00 UTC, Monday-Friday; every other hour is billed at
# exactly HALF the peak rates (official pricing page, read 2026-10-23). Storing
# peak rates and halving at record time keeps one table and prices each call at
# the rate that was actually in force. Chinese public holidays are also off-peak;
# treating them as peak over-reports, never under-reports.
DEEPSEEK_OFF_PEAK_FACTOR = 0.5
DEEPSEEK_PEAK_HOURS_UTC = ((1, 4), (6, 10))   # [start, end) in UTC


def deepseek_is_peak(ts=None):
    """True when DeepSeek bills PEAK rates at epoch `ts` (UTC, Mon-Fri)."""
    t = time.gmtime(float(ts if ts is not None else time.time()))
    if t.tm_wday >= 5:                      # Saturday / Sunday: always off-peak
        return False
    return any(start <= t.tm_hour < end for start, end in DEEPSEEK_PEAK_HOURS_UTC)


def _is_deepseek_direct(model):
    return str(model or "").split(":", 1)[0].strip().lower() == "deepseek"



def _provider_ids() -> set:
    """Return built-in and configured provider IDs used by qualified model refs."""
    ids = {"openrouter", "deepseek", "openai", "anthropic", "google",
           "cohere", "voyage", "jina", "mistral", "vllm", "dgx", "win"}
    try:
        from longrun.model import providers
        ids.update(str(p.get("id", "")).lower() for p in providers.providers()
                   if p.get("id"))
    except Exception:  # noqa: BLE001 — legacy unqualified pricing must still work
        pass
    return ids


def _is_scoped_price_key(key: str, provider_ids: set) -> bool:
    """True when a colon separates a known provider from its model identifier."""
    value = str(key)
    colon = value.find(":")
    slash = value.find("/")
    return colon > 0 and (slash < 0 or colon < slash) \
        and value[:colon].lower() in provider_ids


def _build_price_index(table):
    provider_ids = _provider_ids()
    idx = {}
    for k, v in (table or {}).items():
        s = str(k)
        if _is_scoped_price_key(s, provider_ids):
            continue
        for key in (s, s.split("/")[-1], s.split(":")[-1]):
            idx[key.lower()] = v
    return idx


def _build_scoped_price_index(table, provider_ids=None):
    """Build exact provider/model mappings without alias or basename matching."""
    provider_ids = provider_ids or _provider_ids()
    return {str(k).lower(): v for k, v in (table or {}).items()
            if _is_scoped_price_key(k, provider_ids)}


def _prices_table():
    global _prices, _prices_idx, _scoped_prices_idx, _price_stamp
    with _lock:
        cur = _sources_stamp()
        if _prices is not None and cur == _price_stamp:
            return _prices
        table = {}
        provider_ids = _provider_ids()
        scoped = {}
        cache = _read_doc(_CACHE_JSON) or {}
        if isinstance(cache, dict):
            table.update(cache)
            for model_id, value in cache.items():
                if _is_scoped_price_key(model_id, provider_ids):
                    scoped[model_id] = value
                else:
                    scoped["openrouter:" + str(model_id)] = value
        for p in (_PRICES_JSON, _PRICES_YAML):
            d = _read_doc(p)
            if d:
                table.update(d)
                scoped.update(_build_scoped_price_index(d, provider_ids))
        env = os.environ.get("LONGRUN_PRICES")
        if env:
            try:
                e = json.loads(env)
                if isinstance(e, dict):
                    table.update(e)
                    scoped.update(_build_scoped_price_index(e, provider_ids))
            except ValueError:
                pass
        _prices = table
        _prices_idx = _build_price_index(table)
        _scoped_prices_idx = {str(k).lower(): v for k, v in scoped.items()}
        _price_stamp = cur
        return table


def _lookup_raw(table, model):
    """Look up exact provider-qualified prices before legacy unqualified aliases."""
    if not model:
        return None
    provider_ids = _provider_ids()
    model_ref = str(model)
    if _is_scoped_price_key(model_ref, provider_ids):
        if table is _prices and _scoped_prices_idx is not None:
            scoped = _scoped_prices_idx
        else:
            scoped = _build_scoped_price_index(table, provider_ids)
        return scoped.get(model_ref.lower())
    if table is _prices and _prices_idx is not None:
        idx = _prices_idx
    else:
        idx = _build_price_index(table)
    m = model_ref
    for key in (m, m.split("/")[-1], m.split(":")[-1]):
        v = idx.get(key.lower())
        if v is not None:
            return v
    return None


def _lookup(table, model):
    v = _lookup_raw(table, model)
    return _pair(v) if v is not None else None


def price_for(model):
    """(input, output) USD per 1M tokens, or None when the price is unknown."""
    return _lookup(_prices_table(), model)


def rates_for(model, ts=None):
    """Full rate set (USD per 1M) for a model, or None when unknown.

    When `ts` is given, a DIRECT DeepSeek call is priced with the rate that was in
    force at that instant: the table stores PEAK rates, and every off-peak hour
    (outside 01-04 / 06-10 UTC on weekdays, plus the whole weekend) is billed at
    half. OpenRouter refs are never adjusted: its price already reflects the
    upstream peak/off-peak mix.
    """
    r = _rates(_lookup_raw(_prices_table(), model))
    if r is None or ts is None or not _is_deepseek_direct(model):
        return r
    if deepseek_is_peak(ts):
        return r
    out = dict(r)
    factor = r["off_peak"] if r.get("off_peak") is not None else DEEPSEEK_OFF_PEAK_FACTOR
    for key in ("in", "out", "cache_read", "cache_write"):
        if out.get(key) is not None:
            out[key] = round(float(out[key]) * factor, 6)
    return out


def _int(v):
    """int(v) or None — a usage field may be absent or a string (JAG-231)."""
    return as_int(v, default=None)


def usage_tokens(usage):
    """(prompt, completion, cache_read, cache_write) from a provider `usage` dict.

    Every documented provider shape is accepted, because a missed cache counter is
    not cosmetic — it prices cached input at the FULL input rate:
      * OpenAI-compatible  ``prompt_tokens_details.cached_tokens``
      * DeepSeek           ``prompt_cache_hit_tokens`` / ``prompt_cache_miss_tokens``
      * Anthropic          ``cache_read_input_tokens`` / ``cache_creation_input_tokens``
      * llama.cpp          ``timings.cache_n``
    The returned `prompt` is ALWAYS the inclusive total, so callers can subtract the
    cached part without double-counting.
    """
    u = usage or {}
    pt = _int(u.get("prompt_tokens"))
    ct = _int(u.get("completion_tokens"))
    # Anthropic-native usage names them `input_tokens` / `output_tokens`.
    if pt is None:
        pt = _int(u.get("input_tokens"))
    if ct is None:
        ct = _int(u.get("output_tokens"))
    det = u.get("prompt_tokens_details") or {}
    read = _int(det.get("cached_tokens"))
    write = _int(det.get("cache_creation_tokens"))

    # DeepSeek: hit + miss are reported separately and are INCLUDED in prompt_tokens.
    if read is None:
        read = _int(u.get("prompt_cache_hit_tokens"))
    if read is None:
        miss = _int(u.get("prompt_cache_miss_tokens"))
        if miss is not None and pt is not None:
            read = max(0, pt - miss)

    # Anthropic: `input_tokens` EXCLUDES the cache, so make `pt` inclusive here.
    a_read = _int(u.get("cache_read_input_tokens"))
    a_write = _int(u.get("cache_creation_input_tokens"))
    if a_read is not None or a_write is not None:
        base = pt if pt is not None else (_int(u.get("input_tokens")) or 0)
        if a_read is not None:
            read = a_read
        pt = base + (a_read or 0) + (a_write or 0)
        if write is None:
            write = a_write

    if read is None:
        read = _int((u.get("timings") or {}).get("cache_n"))
    return pt, ct, read, write


def timings_split(usage):
    """The provider's OWN latency split, when it reports one (llama.cpp `timings`).

    Total latency says WHERE the time is not: a slow turn is either a long prompt
    (prefill) or a slow answer (decode). llama.cpp reports both — `prompt_ms` is
    the prefill (the wait before the FIRST output token, i.e. TTFT) and
    `predicted_ms` / `predicted_per_second` are the decode (generation) time and
    rate. Returns {} when the provider says nothing: the OpenAI-compatible shape
    carries no timings, and a caller must never invent a split it cannot measure.
    """
    t = (usage or {}).get("timings")
    if not isinstance(t, dict):
        return {}
    out = {}
    ttft = _f(t.get("prompt_ms"))
    decode = _f(t.get("predicted_ms"))
    rate = _f(t.get("predicted_per_second"))
    if ttft is not None:
        out["ttft_ms"] = round(ttft, 3)
    if decode is not None:
        out["decode_ms"] = round(decode, 3)
    if rate is not None:
        out["tokens_per_sec"] = round(rate, 3)
    return out


def provider_cost(usage):
    """The provider's OWN charge for this call, when it reports one (EXACT).

    OpenRouter returns it as ``usage.cost`` (+ ``usage.cost_details``); some
    gateways use ``total_cost``. Returns None when the provider says nothing, so
    the caller can fall back to pricing the token counts itself.
    """
    u = usage or {}
    for k in ("cost", "total_cost"):
        x = _f(u.get(k))
        if x is not None:
            return x
    cd = u.get("cost_details")
    if isinstance(cd, dict):
        for k in ("upstream_inference_cost", "total_cost"):
            x = _f(cd.get(k))
            if x is not None:
                return x
        total, seen = 0.0, False
        for k in ("upstream_inference_prompt_cost",
                  "upstream_inference_completions_cost", "server_tool_cost"):
            x = _f(cd.get(k))
            if x is not None:
                total += x
                seen = True
        if seen:
            return round(total, 6)
    return None


def cost_from_rates(rates, prompt, completion, cached, cached_write=None):
    """USD for one call from REAL token counts + a rate set (USD per 1M).

    Cached prompt READS are billed at the cache-read rate, cache WRITES at the
    cache-write rate (both falling back to the normal input rate when the provider
    does not publish a separate one), the rest at the input rate, the completion at
    the output rate, plus the fixed per-request fee when the provider charges one.
    """
    if rates is None:
        return None
    pin, pout = rates["in"], rates["out"]
    if pin is None and pout is None:
        return None
    pt = int(prompt or 0)
    ct = int(completion or 0)
    cw = max(0, min(int(cached_write or 0), pt))
    cr = max(0, min(int(cached or 0), max(0, pt - cw)))
    plain = max(0, pt - cr - cw)
    read_rate = rates["cache_read"] if rates["cache_read"] is not None else _f_or_zero(pin)
    write_rate = rates["cache_write"] if rates.get("cache_write") is not None else _f_or_zero(pin)
    usd = (plain / 1e6 * _f_or_zero(pin)) + (cr / 1e6 * read_rate) \
        + (cw / 1e6 * write_rate) + (ct / 1e6 * _f_or_zero(pout))
    if rates["request"]:
        usd += _f_or_zero(rates["request"])
    return round(usd, 6)


def path(session):
    from longrun.util.fswrite import safe_id
    return os.path.join(COSTS_DIR, safe_id(session) + ".json")


def _rollup_recovered(roll):
    """Mark a rollup rebuilt from RETAINED rows after a corrupt one was found.

    It is a real cumulative counter from here on, but the rows that fell out of
    the window before the corruption are gone — so the reader must still report
    the number as DERIVED, never as the complete original total.
    """
    if isinstance(roll, dict):
        roll["recovered"] = True
    return roll


def _empty_rollup():
    """The CUMULATIVE all-time counters carried beside the rolling `entries`.

    The keys mirror `summarise`'s own so a reader compares like with like.
    `by_day` buckets the spend by LOCAL calendar day: the rows that fall out of
    the rolling window are gone with their timestamps, and a day bucket is what
    still lets a day-aligned window (`spent_today`, the daily money stop) answer
    exactly instead of undercounting.
    """
    return {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cached": 0,
            "cache_write": 0, "usd": 0.0, "priced_calls": 0, "unknown_calls": 0,
            "provider_calls": 0, "estimated_calls": 0, "failed": 0,
            "missing_usage": 0, "by_model": {}, "by_role": {}, "by_day": {}}


_ROLLUP_SUMS = ("calls", "tokens_in", "tokens_out", "cached", "cache_write",
                "priced_calls", "unknown_calls", "provider_calls",
                "estimated_calls", "failed", "missing_usage")


def _day_key(ts):
    """The LOCAL calendar day of an epoch timestamp — the `by_day` bucket key.

    A non-numeric or out-of-range `ts` (a corrupt caller-supplied row) answers
    None instead of raising: the caller then SKIPS the by_day bucket, keeping
    the ledger's never-raise-on-a-corrupt-row contract.
    """
    try:
        return time.strftime("%Y-%m-%d", time.localtime(float(ts or 0)))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _day_bounds(key):
    """(start, end) epoch seconds of one local calendar day (DST-safe)."""
    import datetime as _dt
    y, m, d = (int(x) for x in str(key).split("-"))
    nxt = _dt.date(y, m, d) + _dt.timedelta(days=1)
    return (time.mktime((y, m, d, 0, 0, 0, 0, 0, -1)),
            time.mktime((nxt.year, nxt.month, nxt.day, 0, 0, 0, 0, 0, -1)))


def _rnum(v):
    """A rollup's numeric field, coerced. A corrupt ledger must never raise:
    `record()` folds a row on EVERY LLM call, so a mangled row degrades to 0."""
    if isinstance(v, bool):
        return 0
    if isinstance(v, (int, float)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0


def _rint(v):
    return int(_rnum(v))


def _rnum_ok(v):
    """A stored numeric a reader may trust: a FINITE, NON-NEGATIVE real number.

    A bool, a string, NaN/Infinity or a negative count is NOT a number the
    ledger ever writes — trusting one would poison every total, so it makes the
    whole stored rollup degrade to the derived read.
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v) and v >= 0
    except (TypeError, ValueError):
        return False


#: The inner keys `_rollup_add` writes into each bucket kind. A stored rollup
#: must carry ALL of them: a bucket with a missing key would KeyError or
#: under-report instead of degrading to the derived read.
_INNER_KEYS = {
    "by_model": ("calls", "usd", "unknown", "failed"),
    "by_role": ("calls", "tokens_in", "tokens_out", "usd", "unknown", "failed"),
    "by_day": ("calls", "usd"),
}


def _rollup_ok(roll):
    """True when a STORED rollup has the shape the readers assume.

    A truncated or hand-mangled file must degrade to the derived read (and SAY
    so), never crash `summarise` / `all_summary` on a missing key or a string
    where a dict belongs. EVERY counter is REQUIRED: a partial rollup labelled
    `stored` would silently report 0 for the counters it never held.
    """
    if not isinstance(roll, dict):
        return False
    for k in _ROLLUP_SUMS + ("usd",):
        if not _rnum_ok(roll.get(k)):
            return False
    for k, need in _INNER_KEYS.items():
        blk = roll.get(k)
        if not isinstance(blk, dict):
            return False
        for v in blk.values():
            if not isinstance(v, dict):
                return False
            for ik in need:
                if not _rnum_ok(v.get(ik)):
                    return False
            if k == "by_role":
                md = v.get("models")
                if not isinstance(md, dict):
                    return False
                if not all(_rnum_ok(n) for n in md.values()):
                    return False
    return True


def _rollup_add(roll, row):
    """Fold ONE ledger row into the cumulative rollup (in place).

    Called on EVERY append BEFORE the rolling window is sliced, so a row that is
    about to fall out of `entries` has already been counted here — that is the
    whole point: dropping a row from the window must not drop its spend.
    """
    usd = row.get("usd")
    failed = row.get("status") == "failed"
    roll["calls"] = _rint(roll.get("calls")) + 1
    roll["tokens_in"] = _rint(roll.get("tokens_in")) + _rint(row.get("prompt"))
    roll["tokens_out"] = _rint(roll.get("tokens_out")) + _rint(row.get("completion"))
    roll["cached"] = _rint(roll.get("cached")) + _rint(row.get("cached"))
    roll["cache_write"] = (_rint(roll.get("cache_write"))
                           + _rint(row.get("cache_write")))
    if usd is None:
        roll["unknown_calls"] = _rint(roll.get("unknown_calls")) + 1
    else:
        roll["priced_calls"] = _rint(roll.get("priced_calls")) + 1
        roll["usd"] = round(_rnum(roll.get("usd")) + _rnum(usd), 6)
    if row.get("src") == "provider":
        roll["provider_calls"] = _rint(roll.get("provider_calls")) + 1
    elif row.get("src") == "estimate":
        roll["estimated_calls"] = _rint(roll.get("estimated_calls")) + 1
    if failed:
        roll["failed"] = _rint(roll.get("failed")) + 1
    if row.get("usage_basis") == "missing":
        roll["missing_usage"] = _rint(roll.get("missing_usage")) + 1
    m = row.get("model") or "?"
    b = roll.setdefault("by_model", {}).setdefault(
        m, {"calls": 0, "usd": 0.0, "unknown": 0, "failed": 0})
    b["calls"] = _rint(b.get("calls")) + 1
    if failed:
        b["failed"] = _rint(b.get("failed")) + 1
    if usd is None:
        b["unknown"] = _rint(b.get("unknown")) + 1
    else:
        b["usd"] = round(_rnum(b.get("usd")) + _rnum(usd), 6)
    _role = str(row.get("role") or "").strip() or "main"
    r = roll.setdefault("by_role", {}).setdefault(
        _role, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0,
                "unknown": 0, "failed": 0, "models": {}})
    r["calls"] = _rint(r.get("calls")) + 1
    r["tokens_in"] = _rint(r.get("tokens_in")) + _rint(row.get("prompt"))
    r["tokens_out"] = _rint(r.get("tokens_out")) + _rint(row.get("completion"))
    if failed:
        r["failed"] = _rint(r.get("failed")) + 1
    if usd is None:
        r["unknown"] = _rint(r.get("unknown")) + 1
    else:
        r["usd"] = round(_rnum(r.get("usd")) + _rnum(usd), 6)
    _models = r.setdefault("models", {})
    _models[m] = _rint(_models.get(m)) + 1
    day = _day_key(row.get("ts"))
    if day is None:
        return roll                     # an unusable ts: no day bucket, never a raise
    _days = roll.setdefault("by_day", {})
    if day not in _days:
        # Bounded: a day bucket past the retention horizon is dropped, so the rollup
        # can never grow past `cost_retention_days` day keys. Only on a NEW day —
        # the check re-reads config, and an append must stay cheap.
        _cut = _day_key(time.time() - (retention_days() + 1) * 86400)
        if _cut is not None:
            for _k in [k for k in _days if k < _cut]:
                _days.pop(_k, None)
    d = _days.setdefault(day, {"calls": 0, "usd": 0.0})
    d["calls"] = _rint(d.get("calls")) + 1
    if usd is not None:
        d["usd"] = round(_rnum(d.get("usd")) + _rnum(usd), 6)
    return roll


def _rollup_from_rows(rows):
    """A rollup DERIVED from the rows a legacy ledger still has."""
    r = _empty_rollup()
    for c in rows or []:
        if isinstance(c, dict):
            _rollup_add(r, c)
    return r


def _rollup_merge(dst, src):
    """Add one session's rollup into another (the cross-session total).

    Every container is created on demand (`setdefault`): a PARTIAL stored rollup
    — a key the writer of an older version never emitted — must merge, never
    raise a KeyError out of `all_summary`.
    """
    src = src if isinstance(src, dict) else {}
    for k in _ROLLUP_SUMS:
        dst[k] = _rint(dst.get(k)) + _rint(src.get(k))
    dst["usd"] = round(_rnum(dst.get("usd")) + _rnum(src.get("usd")), 6)
    bm = dst.setdefault("by_model", {})
    for m, b in (src.get("by_model") or {}).items():
        b = b if isinstance(b, dict) else {}
        d = bm.setdefault(m, {"calls": 0, "usd": 0.0, "unknown": 0, "failed": 0})
        for k in ("calls", "unknown", "failed"):
            d[k] = _rint(d.get(k)) + _rint(b.get(k))
        d["usd"] = round(_rnum(d.get("usd")) + _rnum(b.get("usd")), 6)
    br = dst.setdefault("by_role", {})
    for role, r in (src.get("by_role") or {}).items():
        r = r if isinstance(r, dict) else {}
        d = br.setdefault(
            role, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0,
                   "unknown": 0, "failed": 0, "models": {}})
        for k in ("calls", "tokens_in", "tokens_out", "unknown", "failed"):
            d[k] = _rint(d.get(k)) + _rint(r.get(k))
        d["usd"] = round(_rnum(d.get("usd")) + _rnum(r.get("usd")), 6)
        dm = d.setdefault("models", {})
        for mk, n in (r.get("models") or {}).items():
            dm[mk] = _rint(dm.get(mk)) + _rint(n)
    bd = dst.setdefault("by_day", {})
    for day, b in (src.get("by_day") or {}).items():
        b = b if isinstance(b, dict) else {}
        d = bd.setdefault(day, {"calls": 0, "usd": 0.0})
        d["calls"] = _rint(d.get("calls")) + _rint(b.get("calls"))
        d["usd"] = round(_rnum(d.get("usd")) + _rnum(b.get("usd")), 6)
    return dst


def _read_store(session):
    """``(entries, rollup_or_None, discarded)`` for one session ledger.

    The file is the object `_save` writes: ``{"entries": [...], "rollup": {...}}``.
    A ledger written BEFORE the rollup existed is a bare LIST of rows: its rows
    come back and the rollup is None, so the reader can SAY its all-time numbers
    were only DERIVED from what survived. `entries` is BOUNDED (the rolling
    MAX_CALLS window); the rollup is not.

    `discarded` is True when the FILE carried a rollup this read had to REJECT —
    the caller then knows a rebuild from the retained rows is not the whole truth
    (`_rollup_recovered`) WITHOUT re-opening and re-parsing the file.
    """
    try:
        with open(path(session), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return [], None, False
    roll = None
    discarded = False
    if isinstance(d, dict):
        if isinstance(d.get("rollup"), dict) and _rollup_ok(d["rollup"]):
            roll = d["rollup"]
        elif "rollup" in d and d.get("rollup") is not None:
            discarded = True          # a rollup was there and this read rejected it
        rows = d.get("entries")
    else:
        rows = d
    if not isinstance(rows, list):
        return [], roll, discarded
    # JAG-415: bound the ROLLING WINDOW to the last month so the file cannot grow
    # forever. A malformed `ts` (truncated/corrupt write) must be DROPPED, never
    # crash the caller — `record()` calls this on every LLM call.
    cutoff = time.time() - retention_days() * 86400
    out = []
    for c in rows:
        if not isinstance(c, dict):
            continue
        try:
            ts = float(c.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts >= cutoff:
            out.append(c)
    return out, roll, discarded


def _load(session):
    """The rolling `entries` window of one session ledger (newest MAX_CALLS)."""
    return _read_store(session)[0]


def _save(session, led, roll=None):
    """Write the rolling window AND the cumulative rollup as ONE atomic file.

    `led` is sliced to the newest MAX_CALLS rows; the rows that fall out of the
    window are ALREADY counted in `roll` (folded on append), so dropping them
    from `entries` cannot lose their spend. A caller that passes no `roll` (a
    direct `_save` of a bare row list) gets one derived from those rows, so the
    file on disk is always complete — and when the file already knew MORE, that
    stored rollup wins, so a window-only write can never shrink an all-time
    total. To CLEAR a ledger drop the file (`reset(session)`), never shrink it.
    """
    discarded = False
    if roll is None:
        # A caller that hands us only rows must not REPLACE what the file already
        # knows: the rows it passed may be a window, while the stored rollup is
        # cumulative. MERGE the two (the stored counters never shrink), and when
        # the stored rollup had been discarded as corrupt, keep the `recovered`
        # provenance so the rebuilt number is never presented as complete.
        _rows, _stored, discarded = _read_store(session)
        roll = _rollup_from_rows(led)
        if _stored:
            # The stored rollup is CUMULATIVE and already counts the rows in the
            # window the caller passed — merging the two would double-count. So
            # the LARGER count wins: the stored history when the caller passed a
            # window, the caller's rows when they are a strict superset (a
            # restored ledger). Either way the stored counters never shrink.
            if _rint(_stored.get("calls")) >= _rint(roll.get("calls")):
                roll = _stored
            if _stored.get("recovered"):
                _rollup_recovered(roll)
        if discarded:
            _rollup_recovered(roll)
    write_json(path(session), {"entries": list(led)[-MAX_CALLS:], "rollup": roll},
               indent=None)


def _session_view(session, since=None, until=None):
    """``(rows, rollup_or_None, basis)`` for one session ledger read.

    Unbounded -> the rows plus the cumulative rollup (`stored`, or `derived` for
    a legacy file that has none). A bounded window -> the rows inside it and NO
    rollup: an all-time counter cannot answer a timeframe question.
    """
    raw, stored, _discarded = _read_store(session)
    if since is not None or until is not None:
        return _window_rows(raw, since, until), None, "window"
    if stored is None:
        return raw, _rollup_from_rows(raw), "derived"
    if stored.get("recovered"):
        return raw, stored, "derived"      # rebuilt after corruption: not the whole truth
    return raw, stored, "stored"


def _with_rollup(out, roll, basis):
    """Overlay ONE session's cumulative rollup onto a `summarise`-shaped dict.

    The ALL-TIME numbers (calls, tokens, usd, per-model, per-role, priced /
    unknown / provider / estimated / failed / missing-usage) come from the
    rollup; the row-shaped measures it cannot carry (latency / TTFT / decode /
    tokens-per-second percentiles) stay as measured over the retained rows, and
    `rollup_basis` says which of the two the headline numbers came from (`stored`
    = the file's own cumulative counter; `derived` = a legacy ledger with none).
    A bounded window passes `roll=None` and `basis="window"`: a cumulative counter
    cannot answer a timeframe question, so the rows are the whole truth there.
    """
    out["rollup_basis"] = basis
    if not isinstance(roll, dict) or not basis or basis == "window":
        return out
    out["calls"] = int(roll.get("calls") or 0)
    out["attempts"] = out["calls"]
    out["tokens_in"] = int(roll.get("tokens_in") or 0)
    out["tokens_out"] = int(roll.get("tokens_out") or 0)
    out["cached"] = int(roll.get("cached") or 0)
    out["cache_write"] = int(roll.get("cache_write") or 0)
    out["total_usd"] = round(float(roll.get("usd") or 0.0), 6)
    for k in ("priced_calls", "unknown_calls", "provider_calls",
              "estimated_calls", "failed", "missing_usage"):
        out[k] = int(roll.get(k) or 0)
    out["by_model"] = {m: dict(b or {}) for m, b in (roll.get("by_model") or {}).items()}
    out["by_role"] = {r: dict(b or {}) for r, b in (roll.get("by_role") or {}).items()}
    return out


def summarise(led, roll=None, basis=None):
    """Totals over a ledger. `roll`/`basis` (optional) overlay the cumulative
    all-time rollup — see `_with_rollup`; without them it reads the rows alone."""
    tot = 0.0
    priced = unknown = provider_calls = estimated_calls = 0
    tin = tout = tcached = tcached_w = 0
    failed = missing_usage = 0
    latencies = []
    ttfts = []
    decodes = []
    rates = []
    by_model = {}
    # Per-CALLER aggregation, next to `by_model`: the operator asked to see WHICH
    # agent he called and what it cost. The key comes from the LEDGER (which got it
    # from `config/subagents.yaml` at spawn time), never from a hardcoded list here.
    # A row with no `role` is the main turn and is bucketed as `main`.
    by_role = {}
    for c in led:
        tin += c.get("prompt") or 0
        tout += c.get("completion") or 0
        tcached += c.get("cached") or 0
        tcached_w += c.get("cache_write") or 0
        _failed = c.get("status") == "failed"
        if _failed:
            failed += 1
        if c.get("usage_basis") == "missing":
            missing_usage += 1
        if not _failed and isinstance(c.get("latency_ms"), (int, float)) \
                and c["latency_ms"] >= 0:
            latencies.append(int(c["latency_ms"]))
        # AISHC-6: the prefill/decode split of the rows whose provider reported it.
        for _key, _bucket in (("ttft_ms", ttfts), ("decode_ms", decodes),
                              ("tokens_per_sec", rates)):
            _v = c.get(_key)
            if isinstance(_v, (int, float)) and _v >= 0:
                _bucket.append(float(_v))
        if c.get("usd") is None:
            unknown += 1
        else:
            priced += 1
            tot += float(c["usd"])
        if c.get("src") == "provider":
            provider_calls += 1
        elif c.get("src") == "estimate":
            estimated_calls += 1
        m = c.get("model") or "?"
        b = by_model.setdefault(m, {"calls": 0, "usd": 0.0, "unknown": 0, "failed": 0})
        b["calls"] += 1
        if _failed:
            b["failed"] += 1
        if c.get("usd") is None:
            b["unknown"] += 1
        else:
            b["usd"] = round(b["usd"] + float(c["usd"]), 6)
        _role = str(c.get("role") or "").strip() or "main"
        r = by_role.setdefault(_role, {"calls": 0, "tokens_in": 0, "tokens_out": 0,
                                       "usd": 0.0, "unknown": 0, "failed": 0,
                                       "models": {}})
        r["calls"] += 1
        # WHICH model this role actually ran on. The operator asked for the pair
        # ("che agente ho chiamato … e con che LLM"); the honest source is the
        # ledger row itself, never `routing.yaml` — a role can run on a fallback
        # model, and the ledger is the only record of what was really called.
        # `m` is the same key `by_model` uses ("?" when the row names no model).
        r["models"][m] = r["models"].get(m, 0) + 1
        r["tokens_in"] += c.get("prompt") or 0
        r["tokens_out"] += c.get("completion") or 0
        if _failed:
            r["failed"] += 1
        if c.get("usd") is None:
            r["unknown"] += 1
        else:
            r["usd"] = round(r["usd"] + float(c["usd"]), 6)
    latencies.sort()
    return _with_rollup({"calls": len(led), "attempts": len(led),
            "tokens_in": tin, "tokens_out": tout,
            "cached": tcached, "cache_write": tcached_w, "total_usd": round(tot, 6),
            "priced_calls": priced, "unknown_calls": unknown,
            "provider_calls": provider_calls, "estimated_calls": estimated_calls,
            "failed": failed, "missing_usage": missing_usage,
            "latency_ms_p50": (latencies[len(latencies) // 2] if latencies else None),
            "ttft_ms_p50": _median(ttfts),
            "decode_ms_p50": _median(decodes),
            "tokens_per_sec_p50": _median(rates),
            "by_model": by_model,
            "by_role": by_role}, roll, basis)


def record(session, model, usage, run=None, status="completed", error=None,
           latency_ms=None, tag=None, role=None):
    """Price ONE LLM attempt from its real `usage` and append it to the ledger.

    The provider's OWN charge wins when it reports one (``src: "provider"``,
    exact); otherwise the real token counts are priced against the rate table
    (``src: "estimate"``). An unknown price yields ``usd: null``.

    ``run`` is an optional turn/run id: every LLM call made inside the SAME
    user turn shares it, so the UI can group calls "per turn" and collapse them.

    ``role`` names the CALLER when it is not the main turn: the subagent role
    from `config/subagents.yaml` (`researcher`, `coder`, …). It is OPTIONAL and
    additive — a row written before this field existed simply has no `role` key
    and every reader keeps working (the UI shows no label, the summary counts it
    under `main`). The role is NOT re-derived here: the caller that knows it
    (the subagent run, via `RunState.role`) passes it in.

    Attempt accounting (JAG-560, shape borrowed from Maka's
    ``usage_model_call_attempts``): a call that FAILED, or one that succeeded
    without the provider reporting any counters, is still a row. Hiding it made
    retries and outages invisible in the Cost panel and let a broken provider
    look free. ``usage_basis`` is ``reported`` or ``missing`` — never a proxy
    number; ``latency_ms`` is the wall clock of the attempt.

    Returns the call record (with the running session total), or None when the
    caller gave no usage at all (not even an empty provider block) and the call
    did not fail.
    """
    pt, ct, cached, cache_write = usage_tokens(usage)
    failed = str(status or "completed").strip().lower() != "completed"
    has_tokens = bool(pt or ct or cached or cache_write)
    if not has_tokens and not failed and not (isinstance(usage, dict) and usage):
        return None
    ts = round(time.time(), 3)
    if failed:
        usd, src = None, None
    else:
        exact = provider_cost(usage)
        if exact is not None:
            usd, src = round(float(exact), 6), "provider"
        elif has_tokens:
            usd = cost_from_rates(rates_for(model, ts), pt, ct, cached, cache_write)
            src = "estimate" if usd is not None else None
        else:
            # No counters: pricing 0 tokens would report a fake "$0.00".
            usd, src = None, None
    rec = {"ts": ts, "model": str(model or ""),
           "prompt": pt or 0, "completion": ct or 0, "cached": cached or 0,
           "cache_write": cache_write or 0,
           "usd": usd, "src": src, "run": (run or None),
           "status": "failed" if failed else "completed",
           "usage_basis": "reported" if has_tokens else "missing"}
    # The caller's role, when it is not the main turn. Written ONLY when known, so
    # an old ledger and a main-turn row are byte-identical to before this change.
    _role = str(role or "").strip()
    if _role:
        rec["role"] = _role[:32]
    # AISHC-6: the provider's prefill/decode split (llama.cpp `timings`) rides on
    # the SAME row as the total `latency_ms`, so the Cost panel can show WHERE the
    # time went — a long prompt (TTFT) vs a slow answer (tokens/s). Absent when the
    # provider reports no timings; the row then carries no split, never a fake one.
    rec.update(timings_split(usage))
    if latency_ms is not None:
        try:
            rec["latency_ms"] = max(0, int(latency_ms))
        except (TypeError, ValueError):
            pass
    if failed and error:
        rec["error"] = str(error)[:200]
    if tag:
        # 4e35c91e43ef: WHY this call was made, when it is not the ordinary turn step
        # (`bestofn` = an extra candidate sampled for the ranker). Without it the
        # cost of test-time compute had to be inferred from a zero-latency row.
        rec["tag"] = str(tag)[:24]
    if _is_deepseek_direct(model) and not failed:
        # Truthful provenance for the estimate: which half of the day was billed.
        rec["off_peak"] = not deepseek_is_peak(ts)
    with _lock:
        led, roll, discarded = _read_store(session)
        if roll is None:
            # A ledger written before the rollup existed (or one whose rollup was
            # mangled): count what it still has ONCE, then this row — so the
            # cumulative counters stay monotonic from here on instead of
            # restarting at the newest MAX_CALLS rows. When the FILE did carry a
            # rollup this read rejected, the rebuild is marked `recovered` so the
            # lost pre-window rows are not silently presented as complete.
            roll = _rollup_from_rows(led)
            if discarded:
                _rollup_recovered(roll)
        led.append(rec)
        _rollup_add(roll, rec)      # BEFORE the slice: a dropped row is not a lost row
        _save(session, led, roll)
        # The row-shaped percentiles describe the persisted window, so the caller
        # reads the same numbers the NEXT `summary()` will report.
        s = summarise(led[-MAX_CALLS:], roll,
                      "derived" if roll.get("recovered") else "stored")
    rec.update({key: s[key] for key in (
        "total_usd", "calls", "tokens_in", "tokens_out", "priced_calls", "unknown_calls",
        "provider_calls", "estimated_calls", "attempts", "failed", "missing_usage",
        "latency_ms_p50")})
    rec["tokens_cached"] = s["cached"]
    rec["tokens_cache_write"] = s["cache_write"]
    return rec


def summary(session, tail=60, end=None, since=None, until=None):
    """Session totals + the most recent calls (newest first).

    `end` optionally pins the session's lifecycle outcome for the
    `cost_per_success` block; absent, that block derives it live.
    `since`/`until` optionally bound the window (epoch seconds, inclusive);
    omitting both keeps the whole retained ledger.
    """
    led, roll, basis = _session_view(session, since, until)
    s = summarise(led, roll, basis)
    s["session"] = session
    s["cost_per_success"] = cost_per_success(session, end=end, led=led,
                                             roll=roll, basis=basis)
    s["recent"] = list(reversed(led[-max(1, int(tail or 60)):]))
    s["priced"] = bool(_prices_table())
    s["window"] = {"since": since, "until": until}
    return s


def for_run(session, run_id):
    """ONE run's share of a session ledger — the run record's cost truth.

    Every chat call is tagged with the turn's run id (`record(..., run=...)`),
    so this is the only place that can say what a turn cost and how much of its
    input came from the provider's prefix cache. Rows with an unknown price are
    counted (`unknown`) and left out of `usd`; a run with no priced row reports
    `usd: None`, never 0 (a fake zero reads as "free").

    `run_id` empty/None sums the whole session (the unbound legacy path).
    """
    led = _load(session) if session else []
    if run_id is None and session:
        # `run_id is None` asks for the WHOLE session, which is the all-time total:
        # the cumulative rollup, not the rolling window (the rows of a run that
        # fell out of the window cannot answer for it anyway).
        _rows, _roll, _basis = _session_view(session)
        if _basis in ("stored", "derived"):
            _r = _roll or {}
            return {"calls": int(_r.get("calls") or 0),
                    "tokens_in": int(_r.get("tokens_in") or 0),
                    "tokens_out": int(_r.get("tokens_out") or 0),
                    "cached": int(_r.get("cached") or 0),
                    "cache_write": int(_r.get("cache_write") or 0),
                    "usd": (round(float(_r.get("usd") or 0.0), 6)
                            if int(_r.get("priced_calls") or 0) else None),
                    "priced_calls": int(_r.get("priced_calls") or 0),
                    "unknown_calls": int(_r.get("unknown_calls") or 0)}
    if run_id is not None:
        led = [c for c in led if c.get("run") == run_id]
    tin = tout = cached = cache_write = 0
    usd = 0.0
    priced = unknown = 0
    for c in led:
        tin += c.get("prompt") or 0
        tout += c.get("completion") or 0
        cached += c.get("cached") or 0
        cache_write += c.get("cache_write") or 0
        if c.get("usd") is None:
            unknown += 1
        else:
            priced += 1
            usd += float(c["usd"])
    return {"calls": len(led), "tokens_in": tin, "tokens_out": tout,
            "cached": cached, "cache_write": cache_write,
            "usd": round(usd, 6) if priced else None,
            "priced_calls": priced, "unknown_calls": unknown}


def per_success(led, ends):
    """Cost per successful task over EXISTING records (audit: llm-cost-routing).

    `led` is a cost ledger (rows as `record` wrote them, the shape
    `summarise` takes); `ends` carries ONE lifecycle end identifier per
    task/run over the same spend — a plain string, or a lifecycle snapshot
    dict with an `end` key. A task succeeds ONLY when its end is
    `lifecycle.END_GOAL_REACHED` (the goal verified by the independent
    check). Every priced row counts in the numerator, including the spend
    of failed and budget-ended tasks; only successes count in the
    denominator.

    Honesty rules, the ledger's own: unpriced rows are `unknown`, never a
    fake zero spend; with no priced row `total_usd` is None; with zero
    successes (or no priced spend) `cost_per_success_usd` is None — never
    0.0, never a ZeroDivision.
    """
    from longrun.memory.lifecycle import END_GOAL_REACHED

    rows = [c for c in (led or []) if isinstance(c, dict)]
    outcomes = list(ends or [])

    def _end(e):
        if isinstance(e, dict):
            e = e.get("end")
        return str(e or "").strip().lower()

    successes = sum(1 for e in outcomes if _end(e) == END_GOAL_REACHED)
    tot = 0.0
    priced = unknown = 0
    for c in rows:
        if c.get("usd") is None:
            unknown += 1
        else:
            priced += 1
            tot += float(c["usd"])
    total = round(tot, 6) if priced else None
    return {"calls": len(rows), "priced_calls": priced,
            "unknown_calls": unknown, "total_usd": total,
            "tasks": len(outcomes), "successes": successes,
            "cost_per_success_usd": (round(total / successes, 6)
                                     if total is not None and successes
                                     else None)}


def _per_success_rolled(rows, ends, roll, basis):
    """Cross-session `cost_per_success` whose all-time spend is the MERGED rollup.

    Same honesty rules as `per_success` (an unpriced ledger stays unknown and a
    None total stays None, never 0.0). A bounded window carries no rollup, so the
    rows are the whole truth there.
    """
    out = per_success(rows, ends)
    if basis not in ("stored", "derived") or not isinstance(roll, dict):
        return out
    if not int(roll.get("calls") or 0):
        return out
    priced = int(roll.get("priced_calls") or 0)
    out["calls"] = int(roll.get("calls") or 0)
    out["priced_calls"] = priced
    out["unknown_calls"] = int(roll.get("unknown_calls") or 0)
    out["total_usd"] = round(float(roll.get("usd") or 0.0), 6) if priced else None
    out["cost_per_success_usd"] = (round(out["total_usd"] / out["successes"], 6)
                                   if out["total_usd"] is not None
                                   and out["successes"] else None)
    return out


def cost_per_success(session, end=None, led=None, roll=None, basis=None):
    """ONE session's cost-per-success block (see `per_success`).

    The session is ONE task: its outcome is the explicit `end` when given,
    else the session's LIVE lifecycle end (`lifecycle.live_end`, derived
    from the run ledger the session already owns). A session with NO cost
    records is excluded cleanly: it reports zero successes and a None cost
    per success, however it ended — spend that was never recorded cannot
    make a success look cheap.
    """
    if led is None:
        led, roll, basis = _session_view(session)
    rows = led or []
    if not rows and not (isinstance(roll, dict) and int(roll.get("calls") or 0)):
        return per_success([], [])
    if end is None:
        try:
            from longrun.memory import lifecycle as _life
            end = _life.live_end(session)
        except Exception:  # noqa: BLE001 — a cost read must never raise on a probe
            end = None
    out = per_success(rows, [end])
    # The session's spend is its ALL-TIME spend: the rolling window cannot carry it
    # past MAX_CALLS, and an unpriced-only ledger still reports None, never 0.0.
    if (basis in ("stored", "derived") and isinstance(roll, dict)
            and int(roll.get("calls") or 0)):
        priced = int(roll.get("priced_calls") or 0)
        out["calls"] = int(roll.get("calls") or 0)
        out["priced_calls"] = priced
        out["unknown_calls"] = int(roll.get("unknown_calls") or 0)
        out["total_usd"] = round(float(roll.get("usd") or 0.0), 6) if priced else None
        out["cost_per_success_usd"] = (round(out["total_usd"] / out["successes"], 6)
                                       if out["total_usd"] is not None
                                       and out["successes"] else None)
    return out


def local_midnight(now=None):
    """Epoch seconds of the most recent LOCAL midnight — the "today" boundary."""
    lt = time.localtime(now if now is not None else time.time())
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


_DURATION_UNITS = {
    "s": 1.0, "sec": 1.0, "secs": 1.0, "second": 1.0, "seconds": 1.0,
    "m": 60.0, "min": 60.0, "mins": 60.0, "minute": 60.0, "minutes": 60.0,
    "h": 3600.0, "hr": 3600.0, "hrs": 3600.0, "hour": 3600.0, "hours": 3600.0,
    "d": 86400.0, "day": 86400.0, "days": 86400.0,
    "w": 604800.0, "week": 604800.0, "weeks": 604800.0,
}
_DURATION_RE = re.compile(r"^(?:last\s+)?(\d+(?:\.\d+)?)?\s*([a-z]+)$")


def _parse_instant(text, now):
    """One timeframe endpoint -> epoch seconds. Raises ValueError when unparsable."""
    raw = str(text or "").strip()
    low = raw.lower()
    if low == "now":
        return float(now)
    if low == "today":
        return local_midnight(now)
    m = _DURATION_RE.match(low)
    if m and m.group(2) in _DURATION_UNITS:
        n = float(m.group(1)) if m.group(1) else 1.0
        return float(now) - n * _DURATION_UNITS[m.group(2)]
    if re.fullmatch(r"\d+(?:\.\d+)?", raw) and float(raw) >= 1e9:
        return float(raw)
    try:
        import datetime as _dt
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = _dt.datetime.fromisoformat(iso)
    except ValueError:
        raise ValueError(
            "cannot parse %r — use 'all', 'today', a relative span like '1h' / "
            "'last 2 days' / '7d', an ISO date/datetime, an epoch, or 'A..B'"
            % (raw,)) from None
    if dt.tzinfo is not None:
        return float(dt.timestamp())
    if len(iso) == 10:          # date only -> local midnight of that day
        return time.mktime((dt.year, dt.month, dt.day, 0, 0, 0, 0, 0, -1))
    return float(time.mktime(dt.timetuple()) + dt.microsecond / 1e6)


def parse_timeframe(spec, now=None):
    """Parse a cost-window spec into ``(since_ts, until_ts)`` epoch seconds.

    Accepted forms (case-insensitive, surrounding spaces ignored):
      * empty / ``all`` / ``any`` / ``forever`` -> ``(None, None)`` (whole ledger)
      * ``today`` -> since LOCAL midnight
      * a relative span: ``1h``, ``30m``, ``last 2 days``, ``7d``, ``2w``
      * an absolute instant: ISO date/datetime (``2027-01-02``,
        ``2027-01-02T10:00``) or an epoch number -> from that instant on
      * a range ``A..B`` -> both endpoints, each relative / absolute / ``today``

    Raises ValueError on anything unparsable, so a typo never silently
    widens the window to the whole ledger.
    """
    now = time.time() if now is None else float(now)
    raw = str(spec or "").strip()
    if not raw or raw.lower() in ("all", "any", "forever", "unbounded"):
        return None, None
    if ".." in raw:
        left, _, right = raw.partition("..")
        since = _parse_instant(left, now) if left.strip() else None
        until = _parse_instant(right, now) if right.strip() else None
        if since is not None and until is not None and until <= since:
            raise ValueError("empty timeframe range %r (end must be after start)" % raw)
        return since, until
    return _parse_instant(raw, now), None


def _window_rows(rows, since=None, until=None):
    """Rows whose `ts` falls inside the inclusive [since, until] window."""
    if since is None and until is None:
        return list(rows or [])
    out = []
    for c in rows or []:
        if not isinstance(c, dict):
            continue
        try:
            ts = float(c.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if since is not None and ts < float(since):
            continue
        if until is not None and ts > float(until):
            continue
        out.append(c)
    return out


def session_ids():
    """Session names that have a ledger file in COSTS_DIR (sorted)."""
    if not os.path.isdir(COSTS_DIR):
        return []
    return sorted(fn[:-5] for fn in os.listdir(COSTS_DIR) if fn.endswith(".json"))


def _embedding_summary(since=None, until=None):
    """Embedding-cost rollup over the same window (never breaks the LLM read)."""
    try:
        from longrun.memory import costlog
        return costlog.aggregate(since_ts=since, until_ts=until)
    except Exception:  # noqa: BLE001 — the LLM rollup must survive an embedding store error
        return {}


def all_summary(since=None, until=None, tail=20):
    """Cross-session cost rollup over every ledger in COSTS_DIR.

    ONE home for the total view: `cost.status` / `cost.reset`
    read THIS. Rows outside [since, until] are excluded; unpriced rows stay
    counted as `unknown` (never a fake zero). `embedding` is the embedding
    ledger over the same window and `combined_total_usd` is the two together.
    """
    all_entries = []
    ends = []
    sessions_counted = 0
    total_roll = _empty_rollup()
    bases = set()
    for sess_name in session_ids():
        rows, roll, basis = _session_view(sess_name, since, until)
        if not rows and not int((roll or {}).get("calls") or 0):
            continue
        sessions_counted += 1
        bases.add(basis)
        if basis in ("stored", "derived") and roll:
            _rollup_merge(total_roll, roll)
        for c in rows:
            row = dict(c)
            row.setdefault("session", sess_name)
            all_entries.append(row)
        try:
            from longrun.memory import lifecycle as _life
            ends.append(_life.live_end(sess_name))
        except Exception:  # noqa: BLE001
            ends.append(None)
    all_entries.sort(key=lambda r: float(r.get("ts") or 0))
    # The cross-session ALL-TIME total is the sum of every ledger's cumulative
    # rollup; a bounded window has none, so the rows are the whole truth there.
    _basis = ("window" if (since is not None or until is not None) else
              ("derived" if "derived" in bases else "stored"))
    _roll_for_agg = None if _basis == "window" else total_roll
    agg = summarise(all_entries, _roll_for_agg, _basis)
    emb = _embedding_summary(since, until)
    agg.update({
        "cost_per_success": _per_success_rolled(all_entries, ends, total_roll,
                                               _basis),
        "sessions_counted": sessions_counted,
        "recent": list(reversed(all_entries[-max(1, int(tail or 20)):])),
        "embedding": emb,
        "combined_total_usd": round(
            float(agg.get("total_usd") or 0.0)
            + float(emb.get("total_cost_usd") or 0.0), 6),
        "window": {"since": since, "until": until},
    })
    return agg


def spent_since(session, since_ts):
    """USD billed to one session at/after `since_ts`. Unpriced rows are skipped —
    a null price is *unknown*, never a fake 0 (the ledger's own rule).

    Read through the cumulative `by_day` buckets, so a WHOLE day at/after the
    bound is exact even when its rows have fallen out of the rolling window
    (`spent_today`, the daily money stop, is exactly that case). HONEST LIMITS: a
    PARTIAL day — a `since_ts` in the middle of a day — is counted from the
    retained rows, so it undercounts once that day has more than MAX_CALLS rows;
    and a RECOVERED rollup (rebuilt from the retained rows after a corrupt one)
    is never treated as exact, so it undercounts the same way instead of
    reporting a rebuilt number as the whole day.
    """
    raw, roll, _discarded = _read_store(session)
    since = float(since_ts)
    # A RECOVERED rollup was rebuilt from the retained rows only: its by_day
    # buckets are NOT the whole truth for a day whose rows fell out of the window,
    # so they must not be treated as exact — the rows are counted instead (the
    # honest undercount, never a silent wrong number).
    _recovered = bool(roll is not None and roll.get("recovered"))
    # A whole day at/after the bound is answered by its cumulative bucket (the rows
    # of a day past MAX_CALLS are gone, their spend is not). Track WHICH days were
    # counted: a raw row is skipped ONLY when its bucket really answered for it, so
    # a pruned or missing bucket can never silently drop the row it should cover.
    total = 0.0
    counted = set()
    if not _recovered:
        for _day, b in ((roll or {}).get("by_day") or {}).items():
            try:
                _start, _end = _day_bounds(_day)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if _start < since:
                continue                   # a day that began before the bound
            total += _rnum((b or {}).get("usd"))
            counted.add(_day)
    for c in raw:
        if c.get("usd") is None:
            continue
        try:
            ts = float(c.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < since:
            continue
        _dk = _day_key(ts)
        if _dk is not None and _dk in counted:
            continue                       # that day's bucket already answered
        total += _rnum(c["usd"])
    return round(total, 6)


def spent_today(session, now=None):
    """USD billed to one session since the local midnight (its daily-window spend).

    The daily money hard stop reads THIS — the priced ledger is the single source
    of truth, so a cap can never disagree with what the Cost panel shows.
    """
    return spent_since(session, local_midnight(now))


def reset(session):
    """Drop the ledger for one session (the UI 'clear' action)."""
    with _lock:
        try:
            os.remove(path(session))
        except OSError:
            pass
    return {"ok": True}


def reset_all():
    """Drop EVERY session cost ledger in COSTS_DIR and report what was cleared.

    The ledger is the accounting record, so the caller gets the removed
    call count and USD back: a clear that reports nothing cannot be audited.
    """
    with _lock:
        sessions = calls = 0
        total = 0.0
        for sess_name in session_ids():
            rows, roll, basis = _session_view(sess_name)
            if basis in ("stored", "derived") and isinstance(roll, dict):
                # Report what the ledger really HELD (the cumulative rollup), not
                # only the rows that survived the rolling window.
                calls += int(roll.get("calls") or 0)
                total += float(roll.get("usd") or 0.0)
            else:
                calls += len(rows)
                total += sum(float(r.get("usd") or 0.0)
                             for r in rows if r.get("usd") is not None)
            try:
                os.remove(path(sess_name))
                sessions += 1
            except OSError:
                pass
    return {"ok": True, "sessions_removed": sessions, "calls_removed": calls,
            "total_usd_removed": round(total, 6)}


def _per_1m(x):
    v = _f(x)
    return None if v is None else round(v * 1e6, 6)


def refresh_openrouter(url=None, timeout=12):
    """Fetch OpenRouter's PUBLIC model list and cache prices.

    No API key needed. Writes ``data/prices.json`` as
    ``{"model_id": {"in","out","cache_read","cache_write","request"}}`` (USD per
    1M tokens; ``request`` is the fixed USD cost per API call). Returns
    ``{"ok", "count", "error"}``. Never raises.
    """
    global _prices
    import urllib.request
    if url is None:
        url = os.environ.get("LONGRUN_PRICES_URL") or OPENROUTER_MODELS
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "longrun/costs"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — fixed https URL
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "fetch failed: %s" % e}
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {"ok": False, "error": "unexpected models payload"}

    table = {}
    for m in rows:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        pr = m.get("pricing") or {}
        if not mid:
            continue
        i, o = _per_1m(pr.get("prompt")), _per_1m(pr.get("completion"))
        if i is None or o is None:
            continue
        row = {"in": i, "out": o}
        cr = _per_1m(pr.get("input_cache_read"))
        if cr is not None:
            row["cache_read"] = cr
        cw = _per_1m(pr.get("input_cache_write"))
        if cw is not None:
            row["cache_write"] = cw
        rq = _f(pr.get("request"))     # already USD per call, not per token
        if rq is not None:
            row["request"] = rq
        table[str(mid)] = row
    try:
        write_json(_CACHE_JSON, table, indent=None, sort_keys=True)
    except OSError as e:
        return {"ok": False, "error": "cache write failed: %s" % e}
    with _lock:
        _prices = None  # force a reload on the next lookup
    return {"ok": True, "count": len(table)}


# ------------------------------------------------------- provider-direct table
# JAG-527: the Cost panel can refresh `config/prices.yaml` from DeepSeek's
# OFFICIAL page. The procedure is deterministic ON PURPOSE: it reads the table,
# validates every number (cache hit < cache miss < output) and writes ONLY when
# the whole shape checks out. Any anomaly aborts before the file is touched, so
# a changed/partial page can never install a wrong price.
def _cell_text(cell):
    import html as _html
    txt = re.sub(r"<[^>]+>", " ", cell)
    return re.sub(r"\s+", " ", _html.unescape(txt)).strip()


def _usd(cell):
    m = re.search(r"\$\s*([0-9]+(?:\.[0-9]+)?)", cell or "")
    return float(m.group(1)) if m else None


def _num(v):
    return ("%g" % float(v))


def _write_prices_yaml(table, source, checked_at):
    """Rewrite `config/prices.yaml` atomically from a validated table."""
    lines = [
        "# Longrun price table — generated by the Cost panel's \"refresh prices\" action.",
        "# Source: %s" % source,
        "# Read: %s" % checked_at,
        "# Unit: USD per 1M tokens. PEAK (upper-bound) rates: an off-peak call may be",
        "# over-reported, never under-reported. Hand edits survive until the next refresh.",
        "# Direct rates use exact provider:model keys; see .agent/docs/runbooks/cost-provider-pricing.md.",
        "",
    ]
    for k in sorted(table):
        r = _rates(table[k])
        if not r or r["in"] is None or r["out"] is None:
            continue
        key = '"%s"' % k if _is_scoped_price_key(k, _provider_ids()) else str(k)
        lines.append("%s:" % key)
        lines.append("  in: %s" % _num(r["in"]))
        lines.append("  out: %s" % _num(r["out"]))
        for fld in ("cache_read", "cache_write", "request"):
            if r[fld] is not None:
                lines.append("  %s: %s" % (fld, _num(r[fld])))
        lines.append("")
    from longrun.util.fswrite import write_text
    write_text(_PRICES_YAML, "\n".join(lines).rstrip() + "\n")


def refresh_deepseek_prices(url=None, timeout=15):
    """Refresh `config/prices.yaml` from DeepSeek's official pricing table.

    Returns ``{"ok", "models", "source", "checked_at"}`` or ``{"ok": False,
    "error"}``. Never raises, and never writes when the table does not validate.
    Existing entries the page does not list are PRESERVED (a partial page must
    not delete a price).
    """
    global _prices
    import urllib.request
    if url is None:
        url = os.environ.get("LONGRUN_DEEPSEEK_PRICES_URL") or DEEPSEEK_PRICING
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "longrun/costs"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — fixed https URL
            page = r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "fetch failed: %s" % e}
    t = re.search(r"<table[^>]*>(.*?)</table>", page, re.S)
    if not t:
        return {"ok": False, "error": "official pricing table not found"}
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t.group(1), re.S)

    def cells(row):
        return [_cell_text(c) for c in
                re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]

    head = cells(rows[0]) if rows else []
    if not head or head[0].upper() != "MODEL":
        return {"ok": False, "error": "model header row not found"}
    models = []
    for c in head[1:]:
        name = re.sub(r"\(\d+\)", "", c).strip()
        if re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            models.append(name)
    if not models:
        return {"ok": False, "error": "no model columns in the pricing table"}
    peaks = [cells(r)[1:] for r in rows if cells(r) and cells(r)[0].upper() == "PEAK"]
    if len(peaks) != 3:
        return {"ok": False,
                "error": "expected 3 PEAK rows (cache hit, cache miss, output), got %d"
                         % len(peaks)}
    for p in peaks:
        if len(p) != len(models):
            return {"ok": False, "error": "a PEAK row has %d values for %d models"
                                           % (len(p), len(models))}
    parsed = {}
    for i, m in enumerate(models):
        ch, ci, out = _usd(peaks[0][i]), _usd(peaks[1][i]), _usd(peaks[2][i])
        if None in (ch, ci, out) or not (0 <= ch < ci < out):
            return {"ok": False, "error": "nonsensical rates for %s: %r"
                                           % (m, (ch, ci, out))}
        parsed[m] = {"in": ci, "out": out, "cache_read": ch}
        parsed["deepseek:" + m] = dict(parsed[m])
    flash = next((m for m in models if "flash" in m), None)
    if flash:
        for alias in _FLASH_ALIASES:
            parsed[alias] = dict(parsed[flash])
            parsed["deepseek:" + alias] = dict(parsed[flash])
    old = _read_doc(_PRICES_YAML) or {}
    table = dict(old)
    table.update(parsed)
    checked = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    try:
        _write_prices_yaml(table, url, checked)
    except OSError as e:
        return {"ok": False, "error": "yaml write failed: %s" % e}
    with _lock:
        _prices = None
    return {"ok": True, "models": sorted(models), "source": url, "checked_at": checked}


def refresh_prices():
    """Refresh BOTH sources in one deterministic pass (Cost panel button)."""
    cloud = refresh_openrouter()
    direct = refresh_deepseek_prices()
    return {"ok": bool(cloud.get("ok")) or bool(direct.get("ok")),
            "count": int(cloud.get("count") or 0),
            "openrouter": cloud, "deepseek": direct}
