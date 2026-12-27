"""Generic editor for the YAML config store (JAG-488).

The WebUI already has structured editors for routing, tool policy, providers,
subagents, MCP clients, the knowledge indexes and the compaction policy. Every
other file under ``config/`` (``decisions.yaml``, ``hooks.yaml``, ...) could
only be edited by hand on the host, so the SETTINGS panel was not a complete
view of the harness configuration.

This module makes the WHOLE top-level ``config/*.yaml`` store editable from the
WebUI: list -> read -> validate -> atomic write -> hot-reload.

Safety rules:
  * only top-level ``config/*.yaml`` / ``config/*.yml`` (no subdirectories, no
    ``..``, no symlink escape);
  * the submitted text MUST parse as YAML; a parse error is rejected before
    anything is written;
  * the previous version is copied to ``data/config-backups/`` first;
  * writes are atomic (temp file in the same directory + ``os.replace``);
  * a file whose loader merges a sibling overlay (``OVERLAY_RULES`` below) is
    READ from and WRITTEN to that overlay ``config/<name>.local.yaml``, never
    the tracked base: the edit then wins at runtime AND survives a restart, a
    ``git pull`` and a worktree merge, because the tracked base is untouched.
    The base file a `git pull` rewrites can therefore never revert a WebUI edit
    again — the exact loss the operator reported on compaction thresholds.
"""

import os
import re
import shutil
import tempfile
import time

from longrun.util import paths
from longrun.util.paths import REPO_ROOT

CONFIG_DIR = os.path.join(REPO_ROOT, "config")
# JAG-533: backups are USER STATE (they hold your edits), so they live in the data
# home — a `git pull` must never be able to discard them.
BACKUP_DIR = os.path.join(paths.DATA_DIR, "config-backups")
MAX_BYTES = 1024 * 1024  # a config file is not a dataset
_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml$")


def _path(name):
    """Resolve an allowed config file name to its absolute path (or raise)."""
    name = str(name or "").strip()
    if not _NAME_RX.match(name) or "/" in name or "\\" in name:
        raise ValueError("invalid config file name: %r" % (name,))
    path = os.path.join(CONFIG_DIR, name)
    real_dir = os.path.realpath(CONFIG_DIR)
    if os.path.dirname(os.path.realpath(path)) != real_dir:
        raise ValueError("refusing a path outside config/: %r" % (name,))
    return path


def list_files():
    """Every editable file in ``config/`` with size + mtime (newest last)."""
    out = []
    try:
        names = sorted(os.listdir(CONFIG_DIR))
    except OSError:
        return out
    for name in names:
        path = os.path.join(CONFIG_DIR, name)
        if not os.path.isfile(path):
            continue
        if not _NAME_RX.match(name):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        out.append({"name": name, "bytes": st.st_size,
                    "mtime": int(st.st_mtime)})
    return out


def read_file(name):
    """Read one config file. Returns ``{ok, name, text, mtime, source}``.

    For a file whose loader merges a sibling overlay (``OVERLAY_RULES``), the
    WINNING text is the overlay once it exists — that is the file a save writes
    and the one the runtime resolves — so the editor shows THAT, not the shipped
    base the overlay shadows. ``source`` says which file was read
    (``"overlay"`` / ``"shipped"``), so the textarea never shows a value the
    runtime ignores.
    """
    path = _path(name)
    oname = overlay_name(name)
    source = "shipped"
    if oname:
        opath = os.path.join(CONFIG_DIR, oname)
        if os.path.isfile(opath):
            path, source = opath, "overlay"
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return {"ok": False, "error": "not found: %s" % name}
    except OSError as e:
        return {"ok": False, "error": "cannot read %s: %s" % (name, e)}
    return {"ok": True, "name": name, "text": text,
            "mtime": int(os.stat(path).st_mtime), "source": source,
            "overlay_name": oname}


# Files that REALLY have a user overlay next to them (`<name>.local.yaml`), and
# HOW their loader merges it. Only these six read a sibling; every other config
# file is used exactly as written. Verified at the loader, not assumed:
#   recursive   — the override map is merged key-by-key into the shipped one
#                 (`compaction_config._read`, `editorctx.cfg`, `market.config`,
#                 `market_taxonomy._load`), so a dotted leaf has ONE truth.
#   by_identity — rows are matched by `id`/name and unioned
#                 (`providers._merge` by provider `id`, `mcp_client.load_doc` by
#                 client name). A dotted leaf path would be a FICTION there,
#                 so `effective_file` reports the overlay's rows instead.
OVERLAY_RULES = {
    "compaction.yaml": ("recursive", "compaction"),
    "editor_context.yaml": ("recursive", None),
    "market.yaml": ("recursive", None),
    "market_taxonomy.yaml": ("recursive", None),
    "providers.yaml": ("by_identity", "providers"),
    "mcp_clients.yaml": ("by_identity", "clients"),
    # harness.yaml maps `drivers:` by harness basename; external.load_config
    # unions the sibling harness.local.yaml by driver name.
    "harness.yaml": ("by_identity", "drivers"),
}


def overlay_name(name):
    """The sibling overlay for ``name`` (``providers.yaml`` -> ``providers.local.yaml``)."""
    name = str(name or "").strip()
    if name not in OVERLAY_RULES:
        return None
    base = name[:-5] if name.endswith(".yaml") else name[:-4]
    return base + ".local.yaml"


def _overlay_path(name):
    """Absolute path of the sibling overlay for an ``OVERLAY_RULES`` file, else None."""
    oname = overlay_name(name)
    return _path(oname) if oname else None


def _flatten(data, prefix=""):
    """Dotted leaves of a parsed YAML mapping (``{'a': {'b': 1}}`` -> ``a.b``)."""
    out = {}
    if not isinstance(data, dict):
        return out
    for key, value in data.items():
        key = str(key)
        path = (prefix + "." + key) if prefix else key
        if isinstance(value, dict) and value:
            out.update(_flatten(value, path))
        else:
            out[path] = value
    return out


def _unwrap_root(name, data):
    """Drop the wrapper the LOADER drops, so dotted keys match what it resolves.

    ``config/compaction.yaml`` keeps its policy under a single root key
    (``compaction:``) and ``compaction_config._read_file`` returns THAT section,
    so the value the user tunes is ``trigger_pct``, never ``compaction.trigger_pct``.
    ``mcp_clients.yaml`` wraps its map in ``clients:`` — a DIFFERENT key from the
    file's base name — so the key comes from OVERLAY_RULES, never a guess.
    A shape that does not carry that wrapper is reported exactly as written.

    The wrapper is dropped whenever the LOADER would drop it: sibling root
    keys (``providers.yaml`` also carries ``version``/``env_files``/``default``)
    and a LIST wrapper (``providers:`` is a list of maps) do not disqualify
    it. An earlier ``len(data) == 1`` + dict-only test left providers
    reporting ``{}`` and mcp_clients inventing a ``clients`` identity
    (measured live, 2026-12-15).
    """
    if not isinstance(data, dict):
        return data
    wrapper = (OVERLAY_RULES.get(str(name)) or (None, None))[1]
    if wrapper and isinstance(data.get(wrapper), (dict, list)):
        return data[wrapper]
    return data


def _identities(data):
    """``{identity: row}`` for a by-identity config, in declared order.

    ``providers.yaml`` is a LIST of maps each identified by ``id``;
    ``mcp_clients.yaml`` is a MAP of client name -> settings. Both loaders union
    on that identity, so a row is the only unit that has one truth.
    """
    out = {}
    if isinstance(data, list):
        for row in data:
            if isinstance(row, dict) and str(row.get("id") or "").strip():
                out[str(row["id"]).strip()] = row
    elif isinstance(data, dict):
        for key, row in data.items():
            if isinstance(row, dict):
                out[str(key)] = row
    return out


def _effective_rows(shipped, overlay):
    """One entry per identity: where it lives, and which keys the overlay overrides.

    Reported INSTEAD of dotted leaves under a by-identity merge, because there
    ``providers.0.model`` has no stable meaning — the loader matches by ``id``,
    unions the model lists and drops a ``disabled`` provider, so a dotted path
    would describe a position in a list that the overlay reorders.
    """
    rows = {}
    base = _identities(shipped)
    over = _identities(overlay)
    for ident in list(base) + [i for i in over if i not in base]:
        row_shipped = base.get(ident) or {}
        row_overlay = over.get(ident) or {}
        keys = set(row_shipped) | set(row_overlay)
        rows[ident] = {
            "in_shipped": ident in base,
            "in_overlay": ident in over,
            "overridden": sorted(k for k in keys
                                 if row_shipped.get(k) != row_overlay.get(k)),
            "disabled": bool(row_overlay.get("disabled",
                                             row_shipped.get("disabled", False))),
            "source": "overlay" if ident in over else "shipped",
        }
    return rows


def effective_file(name):
    """Read one config file AND the values the runtime actually resolves.

    ``read_file`` answers "what is in ``config/<name>``"; that is NOT the answer
    to "what is the harness using", because six loaders merge a sibling overlay
    (``config/<name>.local.yaml``) on top of the shipped file. Both were
    'correct' and the operator read the disagreement as broken sync.

    Returns ``{effective, overlay_name, overlay_present, overlay_mode}``.
    ``overlay_mode`` says HOW the loader merges, and that decides the shape of
    ``effective`` — the two are never mixed:

      * ``recursive`` (compaction, editor_context, market, market_taxonomy): the
        override map is merged key-by-key, so ``effective`` is
        ``{dotted_key: {'shipped', 'overlay', 'effective', 'source'}}``.
      * ``by_identity`` (providers by ``id``, mcp_clients by client name): rows
        are unioned, so ``effective`` is ``{identity: {...}}`` — see
        ``_effective_rows``; a dotted leaf there would be a fiction.

    A file that reads no sibling overlay reports ``overlay_name: None`` and an
    empty map, never a guess. A file with no overlay (or an unreadable one)
    yields no error — reading is always safe.
    """
    out = {"effective": {}, "overlay_name": None, "overlay_present": False,
           "overlay_mode": None, "overlay_text": None, "overlay_mtime": None}
    oname = overlay_name(name)
    if not oname:
        return out
    mode = (OVERLAY_RULES[str(name).strip()] or (None, None))[0]
    out["overlay_name"] = oname
    out["overlay_mode"] = mode
    try:
        shipped = _unwrap_root(name, _yaml_parse(_read_text(_path(name))) or {})
    except (ValueError, OSError):
        return out  # an unreadable/garbage shipped file is read_file's problem
    opath = os.path.join(CONFIG_DIR, oname)
    overlay = {}
    if os.path.isfile(opath):
        out["overlay_present"] = True
        out["overlay_files"] = [oname]
        try:
            # Same wrapper for both files: an overlay carries the section the
            # shipped file carries, so `providers:` / `clients:` is unwrapped too.
            overlay = _unwrap_root(name, _yaml_parse(_read_text(opath)) or {})
        except (ValueError, OSError):
            # A broken overlay is a REAL problem, but it is not this reader's to
            # raise: report the shipped truth and say the overlay exists.
            overlay = {}
    if str(name).strip() == "mcp_clients.yaml":
        # The canonical local MCP document is JSON, not the YAML sibling:
        # `mcp_client.save_local_doc` writes `mcp_clients.local.json` and
        # `load_local_doc` merges it OVER the legacy YAML. Reading only the
        # YAML reported almost nothing while the runtime resolved every
        # server in the JSON (measured live, 2026-12-15: 7 live servers,
        # {} identities here). Mirror that merge — YAML underneath, JSON on
        # top. The JSON stays the MCP panel's file; this reader only reports.
        jpath = os.path.join(CONFIG_DIR, "mcp_clients.local.json")
        if os.path.isfile(jpath) and not os.path.isfile(opath):
            # No legacy YAML on disk: the JSON is the ONLY overlay there
            # is, so it is the one overlay_name must name — naming the
            # absent YAML left the panel describing a phantom file while
            # the JSON carried every server (measured 2026-12-15).
            out["overlay_name"] = "mcp_clients.local.json"
            opath = jpath
        if os.path.isfile(jpath):
            out["overlay_present"] = True
            files = out.setdefault("overlay_files", [])
            if "mcp_clients.local.json" not in files:
                files.append("mcp_clients.local.json")
            try:
                import json
                doc = json.loads(_read_text(jpath) or "{}")
            except (ValueError, OSError):
                doc = {}
            raw = {}
            if isinstance(doc, dict):
                raw = doc.get("mcpServers") or doc.get("clients") or {}
            if isinstance(raw, dict) and isinstance(overlay, dict):
                merged = dict(overlay)
                for key, row in raw.items():
                    merged[str(key)] = row if isinstance(row, dict) else {}
                overlay = merged
    if out["overlay_present"]:
        try:
            out["overlay_text"] = _read_text(opath)
            out["overlay_mtime"] = int(os.stat(opath).st_mtime)
        except OSError:
            pass
    if mode == "by_identity":
        out["effective"] = _effective_rows(shipped, overlay)
        return out
    flat_shipped = _flatten(shipped)
    flat_overlay = _flatten(overlay)
    for key in sorted(set(flat_shipped) | set(flat_overlay)):
        in_overlay = key in flat_overlay
        out["effective"][key] = {
            "shipped": flat_shipped.get(key),
            "overlay": flat_overlay.get(key),
            "effective": flat_overlay[key] if in_overlay else flat_shipped.get(key),
            "source": "overlay" if in_overlay else "shipped",
        }
    return out


def _read_text(path):
    """The raw text of one path (raises OSError; the ONE reader for both files)."""
    with open(path, encoding="utf-8") as f:
        return f.read()


def _backup(name, path):
    """Keep a timestamped copy of the previous version (best effort)."""
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, os.path.join(BACKUP_DIR, "%s.%s.bak" % (name, stamp)))
    except OSError:
        pass


def _yaml_parse(text):
    """Parse ``text`` the way the loaders do. Raises ValueError on garbage."""
    try:
        import yaml
    except ImportError:  # the harness ships PyYAML; JSON is still valid YAML-ish
        import json
        try:
            return json.loads(text) if text.strip() else None
        except Exception as e:  # noqa: BLE001
            raise ValueError("invalid JSON: %s" % e)
    try:
        return yaml.safe_load(text)
    except Exception as e:  # noqa: BLE001
        raise ValueError("invalid YAML: %s" % e)


def write_file(name, text):
    """Validate + atomically write one config file, then hot-reload its module.

    A file whose loader merges a sibling overlay (``OVERLAY_RULES``) is written
    to that overlay ``config/<name>.local.yaml``, NOT to the tracked base: the
    edit then WINS at runtime (the loader merges the overlay on top) and
    survives a restart, a ``git pull`` and a worktree merge, because the
    tracked base — the file a pull rewrites — is never touched. Every other
    file is written as named. ``read_file`` reads the same overlay back, so
    what the editor shows is exactly what this save writes.

    Returns ``{ok, name, target, overlay, bytes, mtime, reloaded, backup}``; on
    a validation or IO error returns ``{ok: False, error}`` and leaves every
    file untouched.
    """
    path = _path(name)
    overlay = _overlay_path(name)
    if overlay:
        path = overlay
    if not isinstance(text, str):
        return {"ok": False, "error": "text must be a string"}
    if len(text.encode("utf-8")) > MAX_BYTES:
        return {"ok": False, "error": "file too large (max %d bytes)" % MAX_BYTES}
    try:
        data = _yaml_parse(text)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    # A config file is a mapping (the loaders index it by key). An EMPTY file is
    # valid — it means "defaults" — but a scalar or a list is a typo.
    if data is not None and not isinstance(data, dict):
        return {"ok": False, "error": "the top level must be a mapping (key: value)"}
    existed = os.path.exists(path)
    if existed:
        _backup(os.path.basename(path), path)
        # Keep the file's original newline style: `read_file` decodes CRLF to LF
        # (universal newlines), so a save would otherwise rewrite every line of a
        # Windows-authored file and produce a whole-file diff.
        try:
            with open(path, "rb") as f:
                if b"\r\n" in f.read(4096):
                    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        except OSError:
            pass
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".%s." % name, dir=CONFIG_DIR)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                if not text.endswith("\n"):
                    f.write("\n")
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    except OSError as e:
        return {"ok": False, "error": "cannot write %s: %s" % (name, e)}
    return {"ok": True, "name": name, "target": os.path.basename(path),
            "overlay": bool(overlay), "bytes": len(text.encode("utf-8")),
            "mtime": int(os.stat(path).st_mtime), "reloaded": refresh(name),
            "backup": existed}


def refresh(name):
    """Re-read whichever module owns this config file — the ONE post-write hook.

    A Settings save (`settings._save`), the raw YAML editor above and the config
    file watcher (`events.start_config_watch`) all call this, so "the file was
    written" and "the change is LIVE" are the same event: a provider added in
    Settings resolves on the next turn, a Turn-budgets card applies to the next
    turn, a hooks/routing/mcp edit is used at once. No restart.
    """
    done = []
    base = name[:-5] if name.endswith(".yaml") else name[:-4]

    def attempt(label, fn):
        try:
            fn()
            done.append(label)
        except Exception as e:  # noqa: BLE001 — a reload failure must not undo a write
            done.append("%s: %s" % (label, e))

    if base.startswith("tools"):
        from longrun.model import context_limits
        from longrun.tools import registry
        attempt("tools", lambda: registry.load_config(reload=True))
        # agent.py / prompt.py / rules.py / term.py / sandbox.py bind a few context
        # limits at import; re-read them so a caps save is active on the next turn.
        attempt("limits", context_limits.refresh)
    if base.startswith("routing"):
        from longrun.model import routing
        attempt("routing", lambda: routing.load_config(reload=True))
    if base.startswith("compaction"):
        from longrun.model import compaction_config
        attempt("compaction", lambda: compaction_config.load(force=True))
    if base.startswith("editor_context"):
        from longrun.agent import editorctx
        attempt("editor-context", lambda: editorctx.cfg(reload=True))
    if base.startswith("market_taxonomy"):
        from longrun.core import market_taxonomy
        attempt("market-taxonomy", market_taxonomy.reload)
    elif base.startswith("market"):
        from longrun.core import market
        attempt("market", market.reload)
    if base.startswith("hooks"):
        from longrun.tools import hooks
        attempt("hooks", lambda: hooks.load(reload=True))
    if base.startswith("providers"):
        from longrun.model import providers
        attempt("providers", providers.reload)
    if base.startswith("mcp_clients"):
        from longrun.interop import mcp_client
        attempt("mcp", mcp_client.reload)
    if base.startswith("subagents"):
        from longrun.agent import subagent
        attempt("subagents", lambda: subagent.load_cfg(reload=True))
    if base.startswith("decisions"):
        done.append("decisions (mtime-cached)")
    if base.startswith("index") or base.startswith("embedding"):
        done.append("index (read per call)")
    if base.startswith("harness"):
        # external.load_config() reads config/harness.yaml (+ .local.yaml) on
        # every call, so a drivers/delegate edit is live on the next turn with
        # no reload step. Recorded so the panel shows the file as applied.
        done.append("harness (read per call)")
    return done
