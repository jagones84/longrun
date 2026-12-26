#!/usr/bin/env python3
"""Longrun providers — one catalogue of every LLM the harness can reach (JAG-71).

`config/providers.yaml` declares providers (llama.cpp DGX, llama.cpp Windows,
vLLM, OpenRouter, DeepSeek) and the models each exposes. This module:

  * loads API keys from gitignored .env files (never from the repo),
  * resolves a model reference `<provider>:<model>` (or a bare id, local first)
    to the endpoint + auth headers the request must use,
  * exposes a UI-friendly catalogue (which provider/model is usable right now).

No secret is ever written to the repository: a provider only names its
`api_key_env`, and the value is read from the environment / .env file.
"""

import atexit
import json
import os
import re
import shutil
import socket
import threading
import time

from longrun.util.dataio import as_int as _to_int, read_yaml as _read_yaml
from longrun.util.paths import REPO_ROOT as REPO
CONFIG = os.environ.get("LONGRUN_PROVIDERS") or os.path.join(REPO, "config", "providers.yaml")
# JAG-112: user additions/overrides live in a gitignored overlay (never the repo).
LOCAL_CONFIG = os.environ.get("LONGRUN_PROVIDERS_LOCAL") or \
    os.path.join(REPO, "config", "providers.local.yaml")

DEFAULTS = {"version": "1", "env_files": [".env"],
            "providers": [], "default": None}

_cache = {"ts": None, "cfg": None}
_env_loaded = False


def _invalidate():
    """Drop every cache DERIVED from the provider config.

    `_cache` is the merged file config; `_LOCAL_CTX` is a local server's live model
    roster (kept 600 s) and `_REACH` the TCP reachability verdicts (30 s). Clearing
    all three is what makes a provider saved in Settings ACTIVE on the next read: a
    new/edited `base_url` or model list is never answered from a stale roster or a
    stale "unreachable" probe. Every mutator and `reload()` goes through here.
    """
    _cache.update(ts=None, cfg=None)
    with _LOCAL_CTX_LOCK:
        _LOCAL_CTX.clear()
        _LOCAL_CTX_TS.clear()
    with _REACH_LOCK:
        _REACH.clear()

# JAG-426-fix: the metadata refreshes below run in background threads and do
# network I/O (`urlopen` -> SSL -> libcrypto). A daemon thread still executing
# inside libcrypto when the interpreter unloads its shared libraries (`_dl_fini`
# in `exit()`) segfaults the whole process. Reproduced: `context_budget()` ->
# `local_contexts()` spawned such a thread and ~80% of short-lived runs (the
# acceptance tests) died with SIGSEGV AFTER printing their results. Fix: keep a
# handle on every such thread and JOIN it from an atexit hook (which runs during
# finalisation, BEFORE the .so files are unloaded), bounded by the fetch timeouts.
_BG_LOCK = threading.Lock()
_BG_THREADS = set()
_BG_JOIN_TIMEOUT = 15.0


def _spawn_bg(target, name="lr-bg"):
    """Start a tracked background thread that is joined at interpreter exit."""
    def _wrap():
        try:
            target()
        finally:
            with _BG_LOCK:
                _BG_THREADS.discard(t)
    t = threading.Thread(target=_wrap, daemon=True, name=name)
    with _BG_LOCK:
        _BG_THREADS.add(t)
    t.start()
    return t


def _join_bg():
    with _BG_LOCK:
        threads = list(_BG_THREADS)
    for t in threads:
        try:
            t.join(timeout=_BG_JOIN_TIMEOUT)
        except Exception:  # noqa: BLE001 — shutdown must never raise
            pass


atexit.register(_join_bg)


# ------------------------------------------------------------------- env -----

# 9c4e5e05c684: an operator edits `.env` (or Settings > Keys writes it) while the service
# is running. The keys were populated ONCE at boot, so the WebUI kept using the old
# value until a restart — the reported "the key is not picked up". The files are now
# watched by (mtime, size); a change is applied on the next read, throttled so a
# per-request read costs one stat at most.
_ENV_STATE = {"sig": None, "applied": {}, "checked": 0.0}
_ENV_CHECK_SECS = 1.0


def _env_paths():
    cfg = load()
    files = []
    extra = os.environ.get("LONGRUN_ENV_FILE")
    if extra:
        files.append(extra)
    files.extend(cfg.get("env_files") or [])
    files.append(".env")          # the file Settings > Keys writes
    out = []
    for rel in files:
        path = os.path.expanduser(str(rel))
        if not os.path.isabs(path):
            path = os.path.join(REPO, path)
        if path not in out:
            out.append(path)
    return out


def _env_signature(paths):
    sig = []
    for path in paths:
        try:
            st = os.stat(path)
            sig.append((path, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((path, None, None))
    return tuple(sig)


def refresh_env(force=False):
    """Apply .env edits WITHOUT a restart.

    Only a value THIS process set from the file is replaced or removed: a key
    injected by systemd (or by a test) is never overwritten by a file value.
    Returns True when something was re-read.
    """
    now = time.time()
    if not force and _ENV_STATE["sig"] is not None \
            and now - _ENV_STATE["checked"] < _ENV_CHECK_SECS:
        return False
    paths = _env_paths()
    sig = _env_signature(paths)
    _ENV_STATE["checked"] = now
    if not force and sig == _ENV_STATE["sig"]:
        return False
    values = {}
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    if line.startswith("export "):
                        line = line[7:].strip()
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip("'\"")
                    # 114f405e1a8c: the FIRST file wins. An explicit LONGRUN_ENV_FILE is
                    # listed before the config files and the repo `.env`; letting
                    # a later file overwrite it made the CLI ignore the file it
                    # was told to use (and read the developer's repo token).
                    # An EMPTY value is a name-index entry, not a value:
                    # recording it would make it win over the vault overlay
                    # below and be applied as "" (2026-12-16 boot crash-loop:
                    # LONGRUN_TOKEN applied empty, the bind was refused).
                    if k and v and k not in values:
                        values[k] = v
        except OSError:
            continue
    # Vault overlay (gap P2): an encrypted-vault value WINS over the flat
    # files, and a name held ONLY in the vault is seeded from there. This is
    # what lets the flat .env shrink to a name index without starving any
    # loader: every consumer reads os.environ, and this is the one place
    # os.environ is populated from disk.
    try:
        from longrun.model import vault as _vault
        for _name in _vault.names():
            if _name in values:
                continue  # an explicit env file wins (114f405e1a8c precedence)
            _val = _vault.get(_name)
            if _val:
                values[_name] = _val
    except Exception:  # noqa: BLE001 — vault is optional; flat files still work
        pass
    applied = _ENV_STATE["applied"]
    for k, v in values.items():
        current = os.environ.get(k)
        if current is None or current == applied.get(k):
            os.environ[k] = v
            applied[k] = v
        elif current == v:
            # Settings > Keys wrote the file AND the env in the same action: adopt
            # this value as the file's, so the NEXT edit is still applied.
            applied[k] = v
    for k in list(applied):
        if k not in values and os.environ.get(k) == applied[k]:
            os.environ.pop(k, None)
            applied.pop(k, None)
    _ENV_STATE["sig"] = sig
    return True


def load_env(reload=False):
    """Populate os.environ from the configured .env files.

    Keys live in the repo's gitignored .env (Settings > Keys writes it); the
    repository only ever references them by name. Missing files are skipped.
    An EDITED file is applied on the next read (see `refresh_env`): changing a key
    must not require a service restart.
    """
    global _env_loaded
    if reload or not _env_loaded:
        refresh_env(force=True)
        _env_loaded = True
        return
    refresh_env()


# ----------------------------------------------------------------- config -----

_PROVIDER_KINDS = ("llamacpp", "openai", "openrouter", "deepseek", "anthropic", "custom", "harness")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_ENVNAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _merge(base, local):
    """Merge the local overlay over the base config (JAG-112).

    Providers match by `id`: local scalars override, model lists are unioned by
    id, and `disabled: true` on a provider or a model is a tombstone (excluded).
    A local `default` wins.
    """
    out = dict(base or {})
    order, by_id = [], {}
    for p in out.get("providers") or []:
        if isinstance(p, dict) and p.get("id"):
            by_id[p["id"]] = dict(p)
            order.append(p["id"])
    for lp in (local or {}).get("providers") or []:
        if not isinstance(lp, dict) or not lp.get("id"):
            continue
        pid = lp["id"]
        if pid not in by_id:
            by_id[pid] = dict(lp)
            order.append(pid)
            continue
        cur = by_id[pid]
        for k, v in lp.items():
            if k != "models":
                cur[k] = v
        if "models" in lp:
            m_by, m_order = {}, []
            for m in cur.get("models") or []:
                spec = m if isinstance(m, dict) else {"id": str(m)}
                m_by[spec.get("id")] = dict(spec)
                m_order.append(spec.get("id"))
            for lm in lp["models"] or []:
                spec = dict(lm) if isinstance(lm, dict) else {"id": str(lm)}
                mid = spec.get("id")
                if mid in m_by:
                    m_by[mid].update(spec)
                else:
                    m_by[mid] = spec
                    m_order.append(mid)
            cur["models"] = [m_by[i] for i in m_order]
    res = dict(out)
    res["providers"] = [by_id[i] for i in order if not by_id[i].get("disabled")]
    if (local or {}).get("default"):
        res["default"] = local["default"]
    return res


def load(reload=False):
    """Cached providers config: base merged with the local overlay (JAG-112)."""
    try:
        mt = os.stat(CONFIG).st_mtime
    except OSError:
        mt = 0
    try:
        lmt = os.stat(LOCAL_CONFIG).st_mtime
    except OSError:
        lmt = 0
    stamp = (mt, lmt)
    if not reload and _cache["ts"] == stamp and _cache["cfg"] is not None:
        return _cache["cfg"]
    base = _read_yaml(CONFIG)
    local = _read_yaml(LOCAL_CONFIG)
    if base is None and local is None:
        cfg = json.loads(os.environ.get("LONGRUN_PROVIDERS_JSON", "{}")) or dict(DEFAULTS)
    else:
        cfg = _merge(base or {}, local or {})
    # normalise
    cfg.setdefault("providers", [])
    for p in cfg["providers"]:
        p.setdefault("kind", "openai")
        p.setdefault("local", False)
        p.setdefault("models", [])
        p["models"] = [m if isinstance(m, dict) else {"id": str(m)}
                       for m in p["models"]
                       if not (isinstance(m, dict) and m.get("disabled"))]
    _cache.update(ts=stamp, cfg=cfg)
    return cfg


# ------------------------------------------------------------ user edits -----

def _local_doc():
    return _read_yaml(LOCAL_CONFIG) or {"providers": []}


def _write_local(doc):
    """Atomic write of the overlay (never the versioned base file)."""
    from longrun.util.fswrite import write_text
    try:
        import yaml
        text = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    except Exception:  # noqa: BLE001
        text = json.dumps(doc, indent=2, ensure_ascii=False)
    write_text(LOCAL_CONFIG, text)
    return LOCAL_CONFIG


def _local_provider(doc, pid):
    for p in doc.setdefault("providers", []):
        if isinstance(p, dict) and p.get("id") == pid:
            return p
    return None


def _validate_provider(spec):
    # JAG-247: every field is wire data. `id` could be an int (`.strip()` crashed)
    # and take down POST /api/providers with an unhandled AttributeError.
    pid = spec.get("id")
    if not isinstance(pid, str) or not _ID_RE.match(pid.strip()):
        return "invalid id (use [a-z0-9._-])"
    kind = spec.get("kind") or "openai"
    if kind not in _PROVIDER_KINDS:
        return "invalid kind: %s" % kind
    if kind == "harness":
        # An external harness provider names its BINARY (`harness:`), resolved on
        # PATH at runtime — never a secret, never a host path. It is not an HTTP
        # endpoint, so base_url/api_key_env do not apply: a key here would be a
        # secret in tracked config, so it is refused.
        if not str(spec.get("harness") or "").strip():
            return "kind harness needs a `harness` (the binary name)"
        if spec.get("base_url") or spec.get("api_key_env"):
            return "kind harness takes `harness`, not base_url/api_key_env"
        return None
    url = spec.get("base_url")
    if url and not str(url).startswith(("http://", "https://")):
        return "base_url must start with http(s)://"
    env = spec.get("api_key_env")
    if env and not _ENVNAME_RE.match(str(env)):
        return "api_key_env must be the NAME of the variable (e.g. OPENROUTER_API_KEY)"
    return None


def upsert_provider(spec):
    """Add or update a provider (only `id` is required). Writes the overlay."""
    spec = dict(spec or {})
    # JAG-250: `models` is wire data. `[dict(m) for m in [1,2]]` raised
    # `TypeError: 'int' object is not iterable` and dropped the connection.
    raw_models = spec.get("models")
    if raw_models:
        if not isinstance(raw_models, list):
            return {"ok": False, "error": "models must be a list"}
        norm = []
        for m in raw_models:
            if isinstance(m, dict):
                norm.append(dict(m))
            elif isinstance(m, (str, int, float)):
                norm.append({"id": str(m)})
            else:
                return {"ok": False, "error": "each model must be an id or an object"}
        spec["models"] = norm
    else:
        spec.pop("models", None)
    err = _validate_provider(spec)
    if err:
        return {"ok": False, "error": err}
    pid = spec["id"].strip()
    spec["id"] = pid
    doc = _local_doc()
    cur = _local_provider(doc, pid)
    if cur is None:
        cur = {"id": pid}
        doc["providers"].append(cur)
    cur.pop("disabled", None)
    for k, v in spec.items():
        if k == "id":
            continue
        cur[k] = [dict(m) for m in v] if k == "models" else v
    _write_local(doc)
    _invalidate()
    return {"ok": True, "id": pid, "config": LOCAL_CONFIG}


def remove_provider(pid):
    """Remove a local-only provider, or disable (tombstone) a base one."""
    doc = _local_doc()
    cur = _local_provider(doc, pid)
    in_base = any(isinstance(p, dict) and p.get("id") == pid
                  for p in ((_read_yaml(CONFIG) or {}).get("providers") or []))
    if in_base:
        if cur is None:
            cur = {"id": pid}
            doc["providers"].append(cur)
        cur["disabled"] = True
    elif cur is not None:
        doc["providers"] = [p for p in doc["providers"] if p is not cur]
    _write_local(doc)
    _invalidate()
    return {"ok": True, "id": pid, "disabled": in_base}


def add_model(pid, model_id, context_length=None):
    # JAG-247: `model_id` is wire data (an int crashed `.strip()`), and
    # `context_length` may be a non-numeric string (`int()` crashed).
    if not isinstance(model_id, str):
        model_id = "" if model_id is None else str(model_id)
    mid = model_id.strip()
    if not mid:
        return {"ok": False, "error": "model id required"}
    doc = _local_doc()
    cur = _local_provider(doc, pid)
    if cur is None:
        cur = {"id": pid, "models": []}
        doc["providers"].append(cur)
    cur.setdefault("models", [])
    cur["models"] = [m for m in cur["models"]
                     if (m.get("id") if isinstance(m, dict) else m) != mid]
    entry = {"id": mid}
    if context_length:
        try:
            entry["context_length"] = int(context_length)
        except (TypeError, ValueError):
            return {"ok": False, "error": "context_length must be an integer"}
    cur["models"].append(entry)
    _write_local(doc)
    _invalidate()
    return {"ok": True, "id": pid, "model": mid}


def remove_model(pid, model_id):
    # JAG-247: coerce the wire value before `.strip()`.
    if not isinstance(model_id, str):
        model_id = "" if model_id is None else str(model_id)
    mid = model_id.strip()
    doc = _local_doc()
    cur = _local_provider(doc, pid)
    base_p = next((p for p in ((_read_yaml(CONFIG) or {}).get("providers") or [])
                   if isinstance(p, dict) and p.get("id") == pid), None)
    in_base = bool(base_p and any((m.get("id") if isinstance(m, dict) else m) == mid
                                  for m in (base_p.get("models") or [])))
    if cur is None:
        cur = {"id": pid, "models": []}
        doc["providers"].append(cur)
    cur.setdefault("models", [])
    cur["models"] = [m for m in cur["models"]
                     if (m.get("id") if isinstance(m, dict) else m) != mid]
    if in_base:
        cur["models"].append({"id": mid, "disabled": True})
    _write_local(doc)
    _invalidate()
    return {"ok": True, "id": pid, "model": mid}


def set_default(ref):
    if not isinstance(ref, str):
        ref = "" if ref is None else str(ref)
    ref = ref.strip()
    if not ref:
        return {"ok": False, "error": "ref required"}
    doc = _local_doc()
    doc["default"] = ref
    _write_local(doc)
    _invalidate()
    return {"ok": True, "default": ref}


def reload():
    """Drop caches and re-read providers config + .env (hot reload)."""
    load_env(reload=True)
    _invalidate()
    return load(reload=True)


def providers():
    return load().get("providers", [])


def get(provider_id):
    for p in providers():
        if p.get("id") == provider_id:
            return p
    return None


def default_ref():
    """The configured default model reference, else a GENERAL available model.

    JAG-422: the user's own choice (persisted by `set_default`) always wins. If no
    default is configured — or its provider is unavailable (no key) — fall back to
    the first AVAILABLE *cloud* provider (a general model), then any available one.
    A local router model is never picked while a cloud key exists.
    """
    load_env()
    d = load().get("default")
    if d:
        hit = resolve(d)
        if hit and available(hit[0]):
            return d
    pool = providers()
    for want_cloud in (True, False):
        for p in pool:
            chat = chat_models(p)
            if not chat or p.get("embed_only"):
                continue
            if want_cloud and p.get("local"):
                continue
            if available(p):
                return "%s:%s" % (p["id"], chat[0]["id"])
    return None


# -------------------------------------------------------------------- auth ----

def api_key(provider):
    """The key for a provider (from env / .env); None for a local server."""
    env = (provider or {}).get("api_key_env")
    if not env:
        return None
    load_env()
    return os.environ.get(env) or None


def harness_installed(provider):
    """True when a harness provider's `harness:` binary is on PATH.

    A harness provider names its binary only (`claude`, `codex`) — never a host
    path, never a secret. When the binary is absent the provider is honestly
    unavailable: the picker disables the entry and a delegated turn refuses
    instead of raising.
    """
    name = str((provider or {}).get("harness") or "").strip()
    if not name:
        return False
    return shutil.which(name) is not None


def configured(provider):
    """True when the provider is DECLARED usable.

    Local (no key), a harness whose binary is on PATH, or one whose key is
    present.
    """
    if provider.get("kind") == "harness":
        return harness_installed(provider)
    if provider.get("local"):
        return True
    env = provider.get("api_key_env")
    if not env:
        return True
    return bool(api_key(provider))


def available(provider):
    """Routing helper: "can this provider be picked?" — an alias of `configured`.

    Kept name-compatible for `default_ref`/routing: the routing decision is about
    a key being present, not about a live TCP probe.
    """
    return configured(provider)


# 83b8d1f31a66: a catalog row must not say `available: true` for an endpoint that
# refuses the connection. The probe is a short TCP connect in a TRACKED
# background thread (`_spawn_bg` joins them at exit — the SIGSEGV fix above);
# the request path only reads the cache and never blocks.
_REACH_TTL = 30.0
_REACH_TIMEOUT = 1.0
_REACH = {}                 # (host, port) -> (monotonic deadline, bool)
_REACH_INFLIGHT = set()
_REACH_LOCK = threading.Lock()


def _endpoint_key(provider):
    base = str((provider or {}).get("base_url") or "").strip()
    if not base:
        return None
    try:
        from urllib.parse import urlsplit
        parsed = urlsplit(base if "://" in base else "http://" + base)
        host = parsed.hostname
        if not host:
            return None
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return host, int(port)
    except Exception:  # noqa: BLE001 — a malformed base_url is "unknown", not dead
        return None


def _probe_endpoint(key):
    ok = False
    try:
        sock = socket.create_connection(key, timeout=_REACH_TIMEOUT)
        sock.close()
        ok = True
    except OSError:
        ok = False
    with _REACH_LOCK:
        _REACH[key] = (time.monotonic() + _REACH_TTL, ok)
        _REACH_INFLIGHT.discard(key)


def reachable(provider):
    """Cached TCP reachability: True/False, or None until the first probe ends.

    Never blocks the request path. A provider without `base_url` (the router) is
    "unknown" (`None`), not dead.
    """
    key = _endpoint_key(provider)
    if key is None:
        return None
    # 2026-12-08 (operator): an offline run must not open a socket AT ALL — not
    # even this 1 s TCP probe. `tests/battery.sh` exports LONGRUN_OFFLINE=1, and
    # the catalogue's probe of the machine's real local router (127.0.0.1:8180,
    # read from `config/providers.local.yaml`) is what reached a 57 GB model
    # during a test sweep. Unknown (`None`) is already a legal answer, so the
    # catalogue stays honest and nothing is dialled.
    if _offline():
        return None
    now = time.monotonic()
    with _REACH_LOCK:
        hit = _REACH.get(key)
        if hit and hit[0] > now:
            return hit[1]
        if key in _REACH_INFLIGHT:
            return hit[1] if hit else None
        _REACH_INFLIGHT.add(key)
    _spawn_bg(lambda: _probe_endpoint(key), name="lr-provider-probe")
    return hit[1] if hit else None


def reachable_sync(provider, timeout=1.0):
    """Cached reachability, probing SYNCHRONOUSLY once when unknown.

    `reachable` never blocks (it sits on hot paths). Model resolution is
    NOT hot — it runs once per turn, only for an explicit/pinned ref — and
    it cannot wait for the background probe: the first turn after a restart
    would respect a dead override once and pay the failover anyway (the
    GRAPHICS turn of 2026-12-20 14:47 did exactly that). Returns True/False,
    or None when there is no endpoint to probe (the router) or offline.
    """
    hit = reachable(provider)
    if hit is not None:
        return hit
    key = _endpoint_key(provider)
    if key is None or _offline():
        return None
    try:
        sock = socket.create_connection(key, timeout=timeout)
        sock.close()
        ok = True
    except OSError:
        ok = False
    with _REACH_LOCK:
        _REACH[key] = (time.monotonic() + _REACH_TTL, ok)
        _REACH_INFLIGHT.discard(key)
    return ok


def headers(provider):
    h = {"Content-Type": "application/json"}
    key = api_key(provider)
    if key:
        h["Authorization"] = "Bearer " + key
    return h


# ---------------------------------------------------------------- resolving ---

def harness_provider(ref):
    """The harness provider `ref` names, else None.

    A harness provider is offered as ONE selectable entry whose ref is the
    provider id itself when `models: []` (the harness IS the model); with
    declared models the ref carries a `:<model>` suffix. Either way the provider
    id is the first ':' segment.
    """
    value = str(ref or "").strip()
    if not value:
        return None
    p = get(value.split(":", 1)[0])
    if p is None or p.get("kind") != "harness":
        return None
    return p


def resolve(ref):
    """Resolve `ref` to (provider, model_id). None when nothing matches.

    Grammar: `<provider_id>:<model_id>` when the prefix names a provider (so
    OpenRouter ids that contain ':' — e.g. `deepseek/deepseek-v4.1-flash:batch`
    — are not mis-split); otherwise a bare model id, searched across every
    provider with the local ones first.
    """
    if not ref:
        ref = default_ref()
    if not ref:
        return None
    if ":" in ref:
        pid, mid = ref.split(":", 1)
        p = get(pid)
        if p is not None:
            return p, mid
    # A harness provider with `models: []` is selected by its own id: the harness
    # IS the model, so a bare id naming a harness provider resolves to it.
    hp = get(ref)
    if hp is not None and hp.get("kind") == "harness":
        return hp, ref
    ordered = sorted(providers(), key=lambda p: (not p.get("local"), p.get("id") or ""))
    for p in ordered:
        for m in p["models"]:
            if m.get("id") == ref:
                return p, ref
    return None


def endpoint(ref):
    """(url, headers, model_id) for a chat completion on `ref`.

    A harness provider has no HTTP endpoint — its turn is delegated to a local
    binary, never POSTed — so it resolves to `None` here, exactly like an
    unknown ref.
    """
    hit = resolve(ref)
    if not hit:
        return None
    p, mid = hit
    if p.get("kind") == "harness":
        return None
    base = (p.get("base_url") or "").rstrip("/")
    return base + "/chat/completions", headers(p), mid


def describe(ref):
    """Facts about the model a turn runs on: provider, kind, local flag, URL.

    Added 2026-11-15: an agent could not answer "am I running locally?" — the
    prompt only carried a static "behind a llama.cpp router" sentence and no
    surface exposed the session's own model. ONE derivation, used by the prompt
    (`prompt.runtime_model_text`) and by `self.info.llm`.

    `resolved: False` means the ref is NOT in providers.yaml: a bare id in that
    shape is resolved by the local router's alias list at call time.
    Never raises.
    """
    ref = str(ref or "").strip()
    hit = resolve(ref) if ref else None
    if not hit:
        return {"model": ref or None, "provider": None, "model_id": ref or None,
                "kind": None, "local": None, "base_url": None,
                "resolved": False}
    p, mid = hit
    return {"model": ref, "provider": p.get("id"), "model_id": mid,
            "kind": p.get("kind"), "local": bool(p.get("local")),
            "base_url": (p.get("base_url") or "").rstrip("/"),
            "resolved": True}


def is_rerank_model(entry):
    """A model entry flagged `rerank: true` is a CROSS-ENCODER, not a chat target.

    Added 2026-11-05 with the retrieval re-ranker: it lives in the same
    `providers.yaml` list as the chat models (one catalogue, no second file) but
    must never be offered to a chat picker, chosen as a default, or used as a
    fallback — it answers `/rerank`, not `/chat/completions`.
    """
    return bool(isinstance(entry, dict) and entry.get("rerank"))


def chat_models(provider):
    """The provider's models that can answer a CHAT completion."""
    return [m for m in ((provider or {}).get("models") or []) if not is_rerank_model(m)]


def rerank_models():
    """Every `rerank: true` entry, as `{ref, id, provider, name, available}`.

    The chat catalogue deliberately EXCLUDES these (`catalog()` reads
    `chat_models()`: a cross-encoder answers `/rerank`, not `/chat/completions`),
    so the ONE surface that must offer them — the re-ranker picker in
    Settings ▸ Models — asks for them here instead of trying to spot them inside
    a chat roster. One derivation (`is_rerank_model`), two views.
    """
    out = []
    for p in providers():
        for m in (p.get("models") or []):
            if not is_rerank_model(m):
                continue
            out.append({"ref": ref_of(p, m.get("id")), "id": m.get("id"),
                        "provider": p.get("id"), "name": p.get("name") or p.get("id"),
                        "available": available(p)})
    return out


def rerank_endpoint(ref):
    """(url, headers, model_id) for a RERANK call on `ref`, or None.

    Same resolution as `endpoint()`, so a rerank ref is `<provider>:<model>`
    exactly like every other model ref; only the path differs.
    """
    hit = resolve(ref)
    if not hit:
        return None
    p, mid = hit
    entry = next((m for m in (p.get("models") or [])
                  if isinstance(m, dict) and m.get("id") == mid), None)
    if entry is None or not is_rerank_model(entry):
        return None
    base = (p.get("base_url") or "").rstrip("/")
    return base + "/rerank", headers(p), mid


def ref_of(provider, model_id):
    return "%s:%s" % (provider.get("id"), model_id)


def _probe_reason(code, body):
    """One sentence a human can act on, from an HTTP status or a socket error."""
    if code in (401, 403):
        return "key rejected (HTTP %d) — check api_key_env and the key value" % code
    if code == 404:
        return "no /models endpoint (HTTP 404) — base_url should end with /v1"
    if code == 429:
        return "rate limited (HTTP 429) — retry later"
    if code and 500 <= code <= 599:
        return "provider error (HTTP %d)" % code
    if code:
        return "HTTP %d%s" % (code, (": " + body[:120]) if body else "")
    return "cannot reach the host: %s" % (str(body)[:160] or "no answer")


def probe(spec, timeout=10):
    """One real request to a provider: reachable? key accepted?

    `spec` is a saved provider id or a full provider dict, so the Settings form
    can test BEFORE saving. Never raises — a failed test is a result, not an
    exception. Returns {ok, provider, url, models?, status?, error?}, where
    `error` names the reason (rejected key, wrong base_url, unreachable host).
    """
    import urllib.error
    import urllib.request
    if isinstance(spec, str):
        pid = spec.strip()
        p = get(pid) if pid else None
        if p is None:
            return {"ok": False, "provider": pid,
                    "error": "unknown provider: %s" % (pid or "(empty)")}
    else:
        spec = dict(spec or {})
        pid = str(spec.get("id") or "").strip()
        err = _validate_provider(spec)
        if err:
            return {"ok": False, "provider": pid, "error": err}
        cur = get(pid) if pid else None
        p = dict(cur or {})
        p.update({k: v for k, v in spec.items() if v not in (None, "")})
        if cur is None and not p.get("base_url"):
            return {"ok": False, "provider": pid,
                    "error": "unknown provider: %s" % (pid or "(empty)")}
    base = str(p.get("base_url") or "").rstrip("/")
    if not base:
        return {"ok": False, "provider": pid, "error": "base_url is empty"}
    env = p.get("api_key_env")
    if env and not p.get("local") and not api_key(p):
        return {"ok": False, "provider": pid,
                "error": "missing key: %s is not set in .env" % env}
    url = base + "/models"
    # 2026-12-08 (operator): no network from an offline run — a reachability
    # check is still a request, and a LOCAL base_url is the one that wakes a
    # multi-GB model on this machine. The battery must stay unable to do that.
    if _offline():
        return {"ok": False, "provider": pid, "url": url,
                "error": "offline: network probes are disabled (LONGRUN_OFFLINE=1)"}
    try:
        req = urllib.request.Request(url, headers=headers(p), method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1000000)
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(400).decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            body = ""
        return {"ok": False, "provider": pid, "url": url, "status": e.code,
                "error": _probe_reason(e.code, body)}
    except Exception as e:  # noqa: BLE001 — a probe reports, never raises
        return {"ok": False, "provider": pid, "url": url,
                "error": _probe_reason(None, str(e))}
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        items = data.get("data") if isinstance(data, dict) else data
        count = len(items) if isinstance(items, list) else 0
    except Exception:  # noqa: BLE001 — reachable but not JSON: still a pass
        # A vendor list can be larger than the read window (OpenRouter ships
        # megabytes). Counting the ids we DID read beats reporting "0 models".
        count = raw.count(b'"id"')
    return {"ok": True, "provider": pid, "url": url, "status": status,
            "models": count}


def probe_model(ref, timeout=25):
    """One REAL chat completion on `<provider>:<model>` — the LLM test button.

    Unlike `probe` (which only checks the provider is reachable), this proves
    the MODEL answers: max_tokens=1, prompt "ping", latency measured. Never
    raises — a failed test is a result, not an exception. Returns
    {ok, ref, model, latency_ms?, error?} with `error` from the same mapper as
    the provider probe, so a button reads the same either way.
    """
    import urllib.error
    import urllib.request
    ref = str(ref or "").strip()
    if not ref:
        return {"ok": False, "ref": ref, "error": "no model selected"}
    if ref == "@chat":
        return {"ok": False, "ref": ref,
                "error": "@chat follows the active session model — pick a fixed ref to test it"}
    # 2026-12-08 (operator): the "test this model" button is a REAL chat
    # completion — the exact call that loads a local model and generates tokens.
    # An offline process (every battery test) must never make it, so a sweep can
    # never spin up the machine's local router again.
    if _offline():
        return {"ok": False, "ref": ref, "model": ref,
                "error": "offline: the model probe is disabled (LONGRUN_OFFLINE=1)"}
    # 2026-11-05: a `rerank: true` entry answers /rerank, not /chat/completions.
    # The probe keeps the SAME contract (one real call; latency, or the reason it
    # failed) by scoring two documents, so the re-ranker picker gets the same
    # "test" button every other model picker has.
    if rerank_endpoint(ref) is not None:
        return _probe_rerank(ref, timeout=timeout)
    hit = endpoint(ref)
    if hit is None:
        return {"ok": False, "ref": ref,
                "error": "unknown model: %s is not in any provider catalogue" % ref}
    url, hdrs, mid = hit
    payload = json.dumps({"model": mid, "max_tokens": 1,
                          "messages": [{"role": "user", "content": "ping"}]}).encode("utf-8")
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(url, data=payload, headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(2000)
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(400).decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            body = ""
        return {"ok": False, "ref": ref, "model": mid, "url": url,
                "status": e.code, "error": _probe_reason(e.code, body)}
    except Exception as e:  # noqa: BLE001 — a probe reports, never raises
        return {"ok": False, "ref": ref, "model": mid, "url": url,
                "error": _probe_reason(None, str(e))}
    return {"ok": True, "ref": ref, "model": mid, "url": url, "status": status,
            "latency_ms": int((time.monotonic() - t0) * 1000)}


def _probe_rerank(ref, timeout=25):
    """One REAL `/rerank` call on a cross-encoder — the re-ranker test button.

    Same verdict shape as `probe_model` (`ok` + `latency_ms`, or `error`), plus
    `ranked_first`: the query is "capital of France" and the FIRST document is its
    answer, so the probe also proves the ranking is sane, not only that the
    endpoint answered. Never raises.
    """
    from longrun.model import rerank as rerank_mod
    docs = ["Paris is the capital of France.", "The capital of Germany is Berlin."]
    try:
        res = rerank_mod.rerank("capital of France", docs, model=ref, timeout=timeout)
    except Exception as e:  # noqa: BLE001 — a probe reports, never raises
        return {"ok": False, "ref": ref, "model": ref, "error": _probe_reason(None, str(e))}
    if not res.get("ok"):
        err = str(res.get("error") or "no answer")
        # `HTTP 401 {...}` and friends already read like a reason; keep them verbatim.
        return {"ok": False, "ref": ref, "model": res.get("model") or ref, "error": err}
    best = (res.get("results") or [{}])[0]
    return {"ok": True, "ref": ref, "model": res.get("model") or ref, "status": 200,
            "latency_ms": res.get("ms"), "ranked_first": best.get("index") == 0}


# ------------------------------------------------- remote model metadata ------
_OPENROUTER_CTX = {"ts": None, "map": None, "lock": threading.Lock()}
_OPENROUTER_MODAL = {}   # model_id -> [input modalities] from the live vendor list
_OPENROUTER_FAIL_TS = [0.0]   # last failed fetch (avoid retrying on every turn)
_CTX_TTL = 6 * 3600


def _offline():
    """True when this process promised not to touch the network (`LONGRUN_OFFLINE`).

    2026-11-24: the context meter resolves a model's window from LIVE vendor
    metadata (`_fetch_openrouter_contexts`) or a local router roster
    (`_fetch_local_contexts`). A deterministic/offline run must never open a
    socket from either — the same total promise `rllm.router_models` and the MCP
    client (A54 round 105) already honour. Without this, the meter's new
    model-aware budget reached openrouter.ai from a process that promised no
    network (b935d6ac529a caught it).
    """
    return str(os.environ.get("LONGRUN_OFFLINE") or "").strip().lower() \
        in ("1", "true", "yes", "on")


def _normalise_modalities(raw):
    """Flatten OpenRouter's two modality spellings into a lowercase list.

    The live API exposes `architecture.input_modalities: ["text", "image"]`;
    older responses only carry `modality: "text+image->text"`. Both are read so
    a capability check never depends on one shape.
    """
    out = []
    if isinstance(raw, list):
        out = [str(x).lower() for x in raw]
    elif isinstance(raw, str):
        left = raw.split("->", 1)[0]
        out = [x.strip().lower() for x in left.split("+") if x.strip()]
    return out


def _fetch_openrouter_contexts():
    """One bounded fetch of OpenRouter's live model list.

    Returns {id: context_length} and, as a side effect, caches each model's
    `input_modalities` in `_OPENROUTER_MODAL` so a cloud vision model can be
    detected from live vendor data instead of a hand-maintained flag.
    """
    m = {}
    modal = {}
    if _offline():
        return _OPENROUTER_CTX["map"] or {}
    try:
        import urllib.request
        req = urllib.request.Request("https://openrouter.ai/api/v1/models",
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode())
        for d in data.get("data", []):
            cid, cl = d.get("id"), d.get("context_length")
            if cid and cl:
                m[cid] = int(cl)
            if not cid:
                continue
            arch = d.get("architecture") or {}
            mods = _normalise_modalities(arch.get("input_modalities")
                                         or d.get("modality"))
            if mods:
                modal[cid] = mods
    except Exception:  # noqa: BLE001 — metadata is best-effort, never fatal
        _OPENROUTER_FAIL_TS[0] = time.time()
        m = _OPENROUTER_CTX["map"] or {}
        return m
    _OPENROUTER_MODAL.update(modal)
    _OPENROUTER_CTX.update(ts=time.time(), map=m)
    return m


def openrouter_vision(mid):
    """True when OpenRouter lists `mid` with an image input modality.

    Uses the cached vendor metadata (fetched by `openrouter_contexts`/`warm`);
    on a cold cache one bounded fetch is made. Unknown models stay text-only.
    """
    if not mid:
        return False
    if not _OPENROUTER_MODAL or _OPENROUTER_CTX["map"] is None:
        if (time.time() - _OPENROUTER_FAIL_TS[0]) < 300:
            return False        # vendor list unreachable — stay conservative
        with _OPENROUTER_CTX["lock"]:
            if not _OPENROUTER_MODAL or _OPENROUTER_CTX["map"] is None:
                _fetch_openrouter_contexts()
    mods = _OPENROUTER_MODAL.get(mid)
    if mods is None:
        low = str(mid).lower()
        for k, v in _OPENROUTER_MODAL.items():
            if k.lower() == low:
                mods = v
                break
    return "image" in (mods or [])


def openrouter_contexts(block=True):
    """{model_id: context_length} from OpenRouter, cached for 6h.

    Used to report the REAL max context of a remote model (a guess would make the
    "x / max" indicator wrong, which is exactly the bug this fixes).
    """
    m = _OPENROUTER_CTX["map"]
    fresh = m is not None and _OPENROUTER_CTX["ts"] and time.time() - _OPENROUTER_CTX["ts"] < _CTX_TTL
    if fresh:
        return m
    if m is None and block:
        with _OPENROUTER_CTX["lock"]:
            if _OPENROUTER_CTX["map"] is None:
                return _fetch_openrouter_contexts()
    return _OPENROUTER_CTX["map"] or {}


_LOCAL_CTX = {}          # provider_id -> {model_id: real_ctx}
_LOCAL_CTX_TS = {}       # provider_id -> ts of last fetch
_LOCAL_CTX_LOCK = threading.Lock()
_LOCAL_CTX_TTL = 600.0


def _fetch_local_contexts(p):
    """One bounded fetch of a LOCAL llama.cpp provider's live roster.

    A llama.cpp router reports each model's REAL `--ctx-size` (in `status.args`)
    or `meta.n_ctx`. The hand-edited `context_length` in providers.yaml drifts
    (declared 96000 while the server runs 200000, or missing entirely), which made
    auto-compaction use the wrong window. Best-effort: on any failure return {}
    so the caller falls back to the declared value.

    The map also carries a model the server reports WITHOUT a window as `0`.
    The keys are the live roster, so `catalog()` can list a model the operator
    installed without editing providers.yaml — the server is the truth.
    """
    m = {}
    base = (p.get("base_url") or "").rstrip("/")
    if not base or _offline():
        return m
    try:
        import urllib.request
        with urllib.request.urlopen(base + "/models", timeout=4) as resp:
            data = json.loads(resp.read().decode() or "{}")
        for d in data.get("data", []):
            mid = d.get("id")
            if not mid:
                continue
            meta = d.get("meta") or {}
            ctx = _to_int(meta.get("n_ctx")) or _to_int(meta.get("n_ctx_train"))
            if not ctx:
                args = (d.get("status") or {}).get("args") or []
                for i, a in enumerate(args):
                    if a == "--ctx-size" and i + 1 < len(args):
                        ctx = _to_int(args[i + 1])
                        break
            m[mid] = ctx or 0
    except Exception:  # noqa: BLE001 — metadata is best-effort, never fatal
        pass
    return m


def local_contexts(pid, block=False):
    """{model_id: real_ctx or 0 when unknown} for a local provider, cached.

    Non-blocking by default: returns the last good snapshot (or {}) and, when it
    is stale, refreshes it in the background — so no request waits on the network.
    """
    with _LOCAL_CTX_LOCK:
        cur = _LOCAL_CTX.get(pid)
        ts = _LOCAL_CTX_TS.get(pid, 0.0)
    if cur is not None and (time.time() - ts) < _LOCAL_CTX_TTL:
        return cur
    if not block:
        if cur is None or (time.time() - ts) >= _LOCAL_CTX_TTL:
            # JAG-426-fix: tracked spawner (joined at exit) — not a bare daemon.
            _spawn_bg(lambda: local_contexts(pid, block=True), name="lr-ctx")
        return cur or {}
    p = get(pid)
    if not p:
        return cur or {}
    m = _fetch_local_contexts(p)
    with _LOCAL_CTX_LOCK:
        _LOCAL_CTX[pid] = m
        _LOCAL_CTX_TS[pid] = time.time()
    return m


def warm():
    """Warm remote metadata in the background so no request ever waits on it."""
    def _run():
        try:
            with _OPENROUTER_CTX["lock"]:
                if _OPENROUTER_CTX["map"] is None:
                    _fetch_openrouter_contexts()
        except Exception:  # noqa: BLE001
            pass
        # JAG-259: local llama.cpp windows too — the declared value drifts.
        for p in providers():
            if p.get("local"):
                try:
                    local_contexts(p.get("id"), block=True)
                except Exception:  # noqa: BLE001
                    pass
    # JAG-426-fix: tracked spawner (joined at exit) — this thread does HTTPS.
    _spawn_bg(_run, name="lr-warm")


def _local_live_ctx(pid, mid):
    """Real window for `mid` on local provider `pid`, case-insensitively (0 if none)."""
    ctxs = local_contexts(pid)
    live = _to_int(ctxs.get(mid))
    if not live and mid:
        low = mid.lower()
        for k, v in ctxs.items():
            if k.lower() == low:
                live = _to_int(v)
                break
    return live


def context_length(ref):
    """Declared context window for `ref` (0 when unknown).

    Local models declare it in providers.yaml; OpenRouter models fall back to the
    live vendor metadata (never a hardcoded guess).
    """
    hit = resolve(ref)
    if not hit:
        return 0
    p, mid = hit
    declared = 0
    for m in p["models"]:
        if m.get("id") == mid:
            declared = _to_int(m.get("context_length"))
            break
    # JAG-259: for a LOCAL model the server's real window wins over the
    # hand-edited declared value (declared 96000 vs real 200000; a missing value
    # used to fall back to the 32768 default and compact far too early).
    if p.get("local"):
        live = _local_live_ctx(p.get("id"), mid)
        if live:
            return live
    if declared:
        return declared
    if p.get("kind") == "openrouter":
        return _to_int(openrouter_contexts().get(mid))
    return 0


def catalog(loaded_aliases=None):
    """UI-friendly catalogue: providers, their models and what is usable now.

    `loaded_aliases` (optional) is the set of model ids the local router reports
    as loaded, so a mobile picker can show which local model is warm.

    A LOCAL provider is completed from its server's live roster: an operator who
    installs a model in llama.cpp can select it immediately, even though the
    example list in providers.yaml does not name it.
    """
    loaded = set(loaded_aliases or [])
    out = []
    for p in providers():
        # JAG-403k: embedding-only endpoints carry no chat models — never list
        # them in the chat catalogue (they would be empty rows / clutter).
        if p.get("embed_only"):
            continue
        # 83b8d1f31a66: `configured` is the DECLARED usability (local or key present);
        # `reachable` is the cached TCP probe; `available` no longer advertises a
        # provider the probe has found dead. Until the first probe answers,
        # `reachable` is None and `available` stays the configured value.
        configured_p = configured(p)
        reach = reachable(p) if configured_p else None
        avail = configured_p and reach is not False
        models = []
        known = set()
        for m in chat_models(p):
            # A `rerank: true` entry is a cross-encoder (retrieval second stage),
            # never a chat model: listing it here would offer it to the picker.
            cl = _to_int(m.get("context_length"))
            if p.get("local"):
                # JAG-259: show the server's real window when we have it.
                cl = _local_live_ctx(p.get("id"), m.get("id")) or cl
            elif not cl and p.get("kind") == "openrouter":
                cl = _to_int(openrouter_contexts().get(m.get("id")))
            known.add(m.get("id"))
            models.append({
                "id": m.get("id"),
                "ref": ref_of(p, m.get("id")),
                "context_length": cl,
                "loaded": m.get("id") in loaded if p.get("local") else None,
                # JAG-565: the WebUI needs the declared capability to warn BEFORE
                # an image is sent to a text-only model.
                "vision": bool(m.get("vision")),
            })
        if p.get("local"):
            for mid, live_ctx in sorted(local_contexts(p.get("id")).items()):
                if mid in known:
                    continue
                models.append({
                    "id": mid,
                    "ref": ref_of(p, mid),
                    "context_length": _to_int(live_ctx),
                    "loaded": mid in loaded,
                    # Unknown until declared; the UI only warns on an explicit False.
                    "vision": None,
                })
        # A harness provider declares no chat models — the harness itself IS the
        # ONE selectable entry (`models: []` → ref = the provider id). With
        # declared models the loop above already emitted `pid:model` rows.
        if p.get("kind") == "harness" and not models:
            models.append({
                "id": p.get("id"), "ref": p.get("id"),
                "context_length": 0, "loaded": None, "vision": False,
            })
        out.append({
            "id": p.get("id"), "name": p.get("name") or p.get("id"),
            "kind": p.get("kind"), "base_url": p.get("base_url"),
            "local": bool(p.get("local")),
            "configured": configured_p,
            "reachable": reach,
            "available": avail,
            "key_env": p.get("api_key_env"),
            "models": models,
        })
    return {"providers": out, "default": default_ref(),
            "count": sum(len(p["models"]) for p in out)}   # chat models only
