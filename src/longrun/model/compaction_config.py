"""JAG-431r: load the compaction policy from `config/compaction.yaml`.

The file is the single source of truth for `trigger_pct`, `target_pct`,
`keep_recent`, and the summarizer's `instruction`/`max_chars`. The previous
implementation read scattered env vars and module-level constants; this loader
fixes that in one place so a user can tune compaction behaviour WITHOUT a code
edit and WITHOUT a service restart (the file is hot-path).

The loader is intentionally tiny: `load()` returns a plain dict, with safe
defaults substituted for any missing key. Callers cache via `@lru_cache` so we
re-read the file only when its mtime changes.
"""
import os
import time
import threading

from longrun.util.fswrite import write_text  # 62efc92644ec: atomic settings overlay

try:
    import yaml  # PyYAML — already a dependency
except ImportError:                # pragma: no cover — bare-bones fallback
    yaml = None

_LOCK = threading.Lock()
# JAG-487: this file is at <repo>/src/longrun/model/, so THREE dirnames landed on
# `src/` — `_PATH` pointed at `src/config/compaction.yaml` (nonexistent) and the
# loader silently served the hard-coded defaults: every edit to the shipped policy
# file was dead. Use the central anchor (4 levels up) instead.
try:
    from longrun.util import paths as _paths
    from longrun.util.paths import REPO_ROOT as _REPO
except Exception:  # pragma: no cover — never let path setup break imports
    _paths = None
    _REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
_PATH = os.path.join(_REPO, "config", "compaction.yaml")
# JAG-487: user overrides saved by the WebUI live in a SIBLING overlay, exactly like
# `providers.local.yaml` / `mcp_clients.local.yaml`. The shipped file keeps its
# comments; the overlay wins key-by-key and is hot-reloaded with it.
# 2026-12-30: through the isolation knob — this overlay sat at a fixed REPO path, so
# an acceptance test that saved the compaction form overwrote the OPERATOR's live
# values (see paths.config_overlay_path for the incident).
_LOCAL_PATH = (_paths.config_overlay_path(os.path.dirname(_PATH), "compaction.local.yaml")
               if _paths is not None
               else os.path.join(os.path.dirname(_PATH), "compaction.local.yaml"))

# Defaults match the values recommended in config/compaction.yaml. If the file
# disappears or a key is missing we still behave sensibly (the values match
# the file the user just shipped, so the user never sees a sudden policy shift).
_DEFAULTS = {
    "trigger_pct": 70,
    "target_pct": 30,
    "keep_recent": 4,
    "keep_recent_min_tokens": 15000,
    "summarizer": {
        "mode": "llm",
        "input_max_chars": 40000,
        "output_max_chars": 6000,
        "max_parts": 24,
        "instruction": (
            "Compress the OLDER turns above into the smallest faithful summary "
            "possible. TARGET: ~10x compression of the input. KEEP (one line "
            "each): decisions, concrete facts, open questions, file paths and "
            "function names referenced, the user's stated preferences. DROP: "
            "greetings, narration, partial reasoning, meta-commentary. FORMAT: "
            "terse bullets, no role prefixes, no preamble. Reply in the same "
            "language as the transcript."
        ),
    },
}

_CACHE = {"mtime": None, "data": None}


def _read_file(path):
    """Return the `compaction:` section of ONE policy file ({} when absent/broken)."""
    try:  # 2026-12-13: a lost overlay heals from its `.bak`, never to defaults.
        from longrun.util.fswrite import restore_bak
        restore_bak(path)
    except Exception:  # noqa: BLE001 — healing must never break the read
        pass
    if not os.path.isfile(path):
        return {}
    if yaml is None:
        # Bare-bones YAML loader for the very small subset we use: top-level
        # keys, 2-space indent, scalar values, `|` block scalars for the long
        # instruction string. This keeps the policy file editable even on a
        # minimal install.
        return (_fallback_yaml(path) or {}).get("compaction") or {}
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except Exception:
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("compaction"), dict):
        return raw["compaction"]
    return raw if isinstance(raw, dict) else {}


def _read():
    # Shipped policy first, then the WebUI overlay (JAG-487).
    return _merge(_merge(dict(_DEFAULTS), _read_file(_PATH)), _read_file(_LOCAL_PATH))


def _merge(defaults, override):
    out = dict(defaults)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _fallback_yaml(path):
    """Tiny YAML subset reader — used only when PyYAML is not installed.

    Parses exactly the shape `config/compaction.yaml` ships (JAG-462 fixed the
    PATH but the reader still mis-parsed the file — see dfbc04e80f8e):
      - a single top-level `compaction:` map at indent 0;
      - 2-space `key: value` SCALARS (`trigger_pct: 70`) — a 2-space `key:` with
        an EMPTY value opens the one nested map (`summarizer:`);
      - 4-space `key: value` scalars under that map;
      - a `|` block scalar whose lines sit at 6 spaces (the summarizer instruction).
    """
    out = {"compaction": {}}
    section = None
    in_block = False
    block_key = None
    block_buf = []

    def _scalar(v):
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            return [x.strip() for x in v[1:-1].split(",") if x.strip()]
        if v.lower() in ("true", "false"):
            return v.lower() == "true"
        if v in ("", "~", "null"):
            return None
        try:
            return int(v) if "." not in v else float(v)
        except ValueError:
            return v.strip('"').strip("'")

    def _flush_block():
        out["compaction"].setdefault(section, {})[block_key] = "\n".join(block_buf).rstrip()

    with open(path, encoding="utf-8") as f:
        for ln in f:
            if in_block:
                if ln.startswith("      ") or ln.strip() == "":
                    block_buf.append(ln[6:].rstrip("\n") if ln.startswith("      ") else "")
                    continue
                _flush_block()
                in_block = False
                block_buf = []
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            if not ln.startswith(" "):
                # indent 0: only the `compaction:` root map belongs here
                if ln.rstrip().rstrip(":").strip() == "compaction":
                    section = None
                continue
            indent = len(ln) - len(ln.lstrip(" "))
            body = ln.strip()
            if ":" not in body:
                continue
            k, _, v = body.partition(":")
            k, v = k.strip(), v.strip()
            if indent <= 2:
                # a root-level key: empty value opens a section, else a scalar
                if v == "":
                    section = k
                    out["compaction"].setdefault(section, {})
                else:
                    section = None
                    out["compaction"][k] = _scalar(v)
            elif v in ("|", "|-", "|+", ">", ">-"):
                in_block, block_key, block_buf = True, k, []
            else:
                out["compaction"].setdefault(section, {})[k] = _scalar(v)
        if in_block:
            _flush_block()
    return out


def load(force=False):
    """Return the parsed policy dict, refreshing when either file changes."""
    with _LOCK:
        try:
            mtime = (os.path.getmtime(_PATH), os.path.getmtime(_LOCAL_PATH))
        except OSError:
            try:
                mtime = (os.path.getmtime(_PATH), None)
            except OSError:
                mtime = (None, None)
        if force or _CACHE["mtime"] != mtime or _CACHE["data"] is None:
            # JAG-462: `_read()` already returns the UNWRAPPED policy dict (it merges
            # `raw["compaction"]` over `_DEFAULTS`). Calling `.get("compaction")` on it
            # always returned None, so `config/compaction.yaml` was SILENTLY IGNORED and
            # the hard-coded defaults won — every user edit to the compaction policy
            # (trigger/target/keep_recent/summarizer) was dead. Accept BOTH shapes so a
            # raw document is handled too.
            data = _read()
            if isinstance(data, dict) and isinstance(data.get("compaction"), dict):
                data = data["compaction"]
            _CACHE["data"] = data or dict(_DEFAULTS)
            _CACHE["mtime"] = mtime
        return _CACHE["data"]


def reset_cache():
    """Used by tests; forces the next `load()` to re-read the file."""
    with _LOCK:
        _CACHE["mtime"] = None
        _CACHE["data"] = None


def path():
    return _PATH


def local_path():
    """The WebUI-owned overlay (JAG-487); absent until the user saves a policy."""
    return _LOCAL_PATH


def _pct(x):
    """A percentage as an INT when it is whole (16 -> 16, 16.5 -> 16.5).

    JAG-2.5: `save` used to write `float(...)` unconditionally, so the overlay stored
    `trigger_pct: 70.0`. The settings schema declares those keys as `int`, and the
    diagnostics then reported TWO identical false errors ("Saved setting is invalid")
    for one perfectly valid policy (live, 2026-10-22). Keep the declared type.
    """
    f = float(x)
    return int(f) if f.is_integer() else f


def save(trigger_pct=None, target_pct=None, keep_recent=None, patch=None,
         top_patch=None, keep_recent_min_tokens=None):
    """Persist the user-tunable policy keys into the local overlay.

    Writes only the keys passed (the rest keep coming from the shipped file), so
    `config/compaction.yaml` and its comments are never rewritten. The loader
    picks the new values up on the next access — no service restart (JAG-487).
    Returns the validated policy after the write.

    JAG-491: `patch` carries any other policy keys (the summarizer caps + its
    instruction, edited from the structured form). Every prior overlay key is
    kept, so saving from one panel never drops what the other one saved.
    2026-12-11: `top_patch` carries any other TOP-LEVEL key (today
    `overflow_note`) — a form field with no ride-along is a silent drop (the
    form says "saved" but the value never lands).
    """
    cur = _read()
    trig = float(cur["trigger_pct"] if trigger_pct is None else trigger_pct)
    targ = float(cur["target_pct"] if target_pct is None else target_pct)
    keep = int(cur["keep_recent"] if keep_recent is None else keep_recent)
    if not (0 < trig <= 100):
        raise ValueError("trigger_pct must be > 0 and <= 100")
    if not (0 <= targ < trig):
        raise ValueError("target_pct must be >= 0 and below trigger_pct")
    if not (1 <= keep <= 50):
        raise ValueError("keep_recent must be between 1 and 50")
    # Hybrid tail floor: an explicit argument wins, else a `top_patch` ride-along
    # (the Settings form's route for top-level keys). Validated here, once, so
    # neither route can persist a floor the loader would serve unchecked.
    top_patch = dict(top_patch or {})
    _floor_raw = keep_recent_min_tokens
    if _floor_raw is None and "keep_recent_min_tokens" in top_patch:
        _floor_raw = top_patch.pop("keep_recent_min_tokens")
    _floor = None
    if _floor_raw is not None:
        try:
            _floor = int(_floor_raw)
        except (TypeError, ValueError):
            raise ValueError("keep_recent_min_tokens must be an integer")
        if not (0 <= _floor <= 200000):
            raise ValueError("keep_recent_min_tokens must be between 0 and 200000")
    merged = dict(_read_file(_LOCAL_PATH))
    if _floor is not None:
        merged["keep_recent_min_tokens"] = _floor
    merged.update({"trigger_pct": _pct(trig), "target_pct": _pct(targ),
                   "keep_recent": keep})
    for key, val in (top_patch or {}).items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **val}
        else:
            merged[key] = val
    for key, val in (patch or {}).items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **val}
        else:
            merged[key] = val
    summ = merged.get("summarizer")
    if isinstance(summ, dict):
        if "mode" in summ:
            mode = str(summ["mode"] or "").strip().lower()
            if mode not in ("llm", "extractive"):
                raise ValueError("summarizer.mode must be 'llm' or 'extractive'")
            summ["mode"] = mode
        for k, lo, hi in (("input_max_chars", 1000, 1000000),
                          ("output_max_chars", 200, 100000),
                          ("max_parts", 1, 64)):
            if k in summ:
                try:
                    n = int(summ[k])
                except (TypeError, ValueError):
                    raise ValueError("summarizer.%s must be an integer" % k)
                if n < lo or n > hi:
                    raise ValueError("summarizer.%s must be between %d and %d"
                                     % (k, lo, hi))
                summ[k] = n
        if "instruction" in summ:
            txt = str(summ["instruction"] or "").strip()
            if not txt:
                raise ValueError("summarizer.instruction must not be empty")
            summ["instruction"] = txt[:200000]
    payload = {"compaction": merged}
    with _LOCK:
        if yaml is not None:
            body = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
        else:  # pragma: no cover — minimal install without PyYAML
            body = ("compaction:\n"
                    "  trigger_pct: %s\n  target_pct: %s\n  keep_recent: %s\n"
                    % (trig, targ, keep))
        # 62efc92644ec: atomic (temp + os.replace). This overlay is the operator's
        # compaction SETTINGS, not a cache — a truncated in-place write silently
        # reverts them to the shipped defaults on the next load.
        # 2026-12-13: the previous version is kept at `.bak` (see fswrite).
        write_text(_LOCAL_PATH, body, bak=True)
        _CACHE["mtime"] = None
        _CACHE["data"] = None
    return load(force=True)


if __name__ == "__main__":  # quick smoke test
    import json as _j
    print(_j.dumps(load(force=True), indent=2)[:1500])
