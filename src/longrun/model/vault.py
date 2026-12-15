"""Encrypted secret vault — values live OUTSIDE the repo, never in `.env`.

The flat repo `.env` was the canonical secret store (see `keys.py`): one
plaintext file any process on the host could read, with "never print it" as a
convention rather than an enforcement. The vault moves the VALUES into an
encrypted store under the data home (`<DATA_DIR>/vault/`):

  vault.key   Fernet key, 0600, generated on first use, never in the repo
  vault.enc   Fernet-encrypted JSON object {NAME: value}, 0600

Only NAMES ever leave this module (`names()`, `status()`); values come out one
at a time through `get()`, called by `keys.read_secret` and by
`providers.refresh_env` when it seeds `os.environ`. Nothing here logs a value.

Encryption uses the OPTIONAL `cryptography` package (requirements.txt lists it
as an unlock, not a core dependency). Without it the vault is unavailable and
callers fall back to the legacy `.env` path — compatibility is total, and
`available()` says which world the install is in.

Migration is explicit and reversible: `migrate_from_env()` copies the values
of an existing `.env` into the vault and verifies every round-trip before
returning the names; stripping the flat file is a separate operator step
(`strip_env_values()`), and the caller keeps the backup outside the repo.
"""
from __future__ import annotations

import json
import os

from longrun.util import paths
from longrun.util.fswrite import write_text

_NAME_OK = None  # compiled lazily to keep import cheap


def _valid_name(name: str) -> bool:
    global _NAME_OK
    if _NAME_OK is None:
        import re

        _NAME_OK = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
    return bool(name) and bool(_NAME_OK.fullmatch(name))


def vault_dir() -> str:
    return os.path.join(paths.DATA_DIR, "vault")


def _key_path() -> str:
    return os.path.join(vault_dir(), "vault.key")


def _store_path() -> str:
    return os.path.join(vault_dir(), "vault.enc")


def _fernet():
    """A Fernet instance, or None when the optional crypto lib is missing."""
    try:
        from cryptography.fernet import Fernet
    except Exception:  # noqa: BLE001 — optional dependency, absence is a state
        return None
    key_file = _key_path()
    try:
        if os.path.isfile(key_file):
            with open(key_file, "rb") as f:
                key = f.read().strip()
        else:
            os.makedirs(vault_dir(), exist_ok=True)
            key = Fernet.generate_key()
            write_text(key_file, key.decode("ascii") + "\n", mode=0o600)
        return Fernet(key)
    except Exception:  # noqa: BLE001 — an unreadable key means unavailable
        return None


def available() -> bool:
    return _fernet() is not None


def _read_all() -> dict:
    f = _fernet()
    if f is None or not os.path.isfile(_store_path()):
        return {}
    try:
        with open(_store_path(), "rb") as fh:
            raw = fh.read().strip()
        if not raw:
            return {}
        data = json.loads(f.decrypt(raw).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — a corrupt store reads as empty, never raises
        return {}


def _write_all(data: dict) -> bool:
    f = _fernet()
    if f is None:
        return False
    try:
        os.makedirs(vault_dir(), exist_ok=True)
        blob = f.encrypt(json.dumps(data, sort_keys=True).encode("utf-8"))
        write_text(_store_path(), blob.decode("ascii") + "\n", mode=0o600)
        return True
    except Exception:  # noqa: BLE001
        return False


def names() -> list[str]:
    """The NAMES held in the vault. Never a value."""
    return sorted(_read_all())


def get(name: str) -> str:
    name = (name or "").strip()
    if not _valid_name(name):
        return ""
    val = _read_all().get(name)
    return val if isinstance(val, str) else ""


def set(name: str, value: str) -> bool:  # noqa: A001 — the domain verb
    name = (name or "").strip()
    if not _valid_name(name):
        return False
    data = _read_all()
    if value:
        data[name] = str(value)
    else:
        data.pop(name, None)
    return _write_all(data)


def remove(name: str) -> bool:
    return set(name, "")


def status() -> dict:
    """Presence only: availability, names, count. Safe for diagnostics/UI."""
    held = names()
    return {"available": available(), "names": held, "count": len(held),
            "dir": vault_dir()}


def migrate_from_env(env_path: str) -> dict:
    """Copy every NAME=value of `env_path` into the vault, verified.

    Returns {"migrated": [names], "verified": bool}. The flat file is NOT
    modified here — stripping is the caller's separate, backed-up step.
    """
    migrated: list[str] = []
    if not available() or not os.path.isfile(env_path):
        return {"migrated": migrated, "verified": False}
    try:
        with open(env_path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return {"migrated": migrated, "verified": False}
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        if ln.startswith("export "):
            ln = ln[7:].strip()
        k, v = ln.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if _valid_name(k) and v and set(k, v):
            migrated.append(k)
    verified = all(get(k) for k in migrated)
    return {"migrated": sorted(migrated), "verified": verified}


def strip_env_values(env_path: str) -> list[str]:
    """Rewrite `env_path` as a NAME INDEX: every secret value removed.

    Each migrated line becomes `# NAME (value in vault)`; comments and blank
    lines survive. Returns the names stripped. The caller MUST have a backup
    outside the repo and a verified vault before calling this.
    """
    stripped: list[str] = []
    if not os.path.isfile(env_path):
        return stripped
    held = {n for n in names()}
    out = []
    with open(env_path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and "=" in s:
            body = s[7:].strip() if s.startswith("export ") else s
            k = body.split("=", 1)[0].strip()
            if k in held:
                out.append("# %s (value in vault)" % k)
                stripped.append(k)
                continue
        out.append(ln)
    write_text(env_path, "\n".join(out).strip("\n") + "\n", mode=0o600)
    return stripped
