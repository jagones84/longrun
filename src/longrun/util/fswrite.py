"""Shared atomic JSON helpers for the harness stores.

Single source of truth for reading and writing JSON state so every store
handles a crash (or concurrent writers) the same way: a UNIQUE temp file in the
target directory + ``os.replace``. A fixed ``<path>.tmp`` collides when two
threads write the same file at once — the first ``os.replace`` renames the tmp
away and the second raises ``FileNotFoundError`` (JAG-201 for transcripts,
JAG-287 for task graphs). Before this module each store re-implemented its own
variant, and some still used the racy fixed-name tmp.

Stdlib-only and imports nothing from the rest of the package, so it can never
create an import cycle.
"""

import json
import os
import stat
import uuid


def _existing_mode(path):
    """The permission bits of ``path`` when it exists, else ``None``.

    ``os.replace`` lands the TEMP file's mode onto the target, so an atomic
    overwrite that creates the temp with the umask default silently RESETS the
    target's mode (a 0755 script becomes 0664; a 0600 secret becomes 0664, i.e.
    group/other-readable). An in-place ``open(path, "w")`` never did this. The
    agent doors hand-patched it around ``write_text``; the ONE writer owns the
    contract now, so every caller — editor Save, undo, rewind, pre-image
    restore, the JSON stores — keeps the target's own mode (v1446).
    """
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return None


def _fail_back(path):
    """Copy the live file to ``<path>.bak`` before an atomic replace (best effort).

    2026-12-13 incident: the data home was recreated empty once (cause unknown)
    and every operator-approved setting silently became the shipped default —
    there was exactly ONE copy of each overlay. The `.bak` is the last-known-good
    previous version: `restore_bak` heals a missing/corrupt live file from it,
    loudly (returns True) instead of silently serving defaults.
    """
    try:
        with open(path, "rb") as f:
            body = f.read()
        with open(path + ".bak", "wb") as f:
            f.write(body)
    except OSError:
        pass


def restore_bak(path):
    """Restore ``path`` from ``<path>.bak`` when the live file is missing.

    Returns True when restored. A corrupt-but-present live file is healed by the
    CALLER (it knows the parser): this only answers "is there a previous good
    copy?" — `read_yaml_bak` below is the YAML-shaped spelling.
    """
    bak = path + ".bak"
    if os.path.isfile(path) or not os.path.isfile(bak):
        return False
    try:
        import shutil
        shutil.copy2(bak, path)
        return True
    except OSError:
        return False


def _quarantine_corrupt(path):
    """Move a present-but-unparseable file aside, bounded to the newest 3.

    A corrupt snapshot left in place is re-read (and silently defaulted)
    forever, and the evidence of what broke it is lost. Renaming it to
    ``<path>.corrupt-<ts>`` preserves the bytes for forensics while the
    live path serves the default (or heals from ``.bak`` via the caller).
    Best-effort: a failed rename never breaks the read.
    """
    try:
        import glob as _glob
        import time as _time
        stamp = int(_time.time() * 1000)
        dest = "%s.corrupt-%d" % (path, stamp)
        n = 0
        while os.path.exists(dest):
            n += 1
            dest = "%s.corrupt-%d-%d" % (path, stamp, n)
        os.replace(path, dest)
        old = _glob.glob(_glob.escape(path) + ".corrupt-*")
        old.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        for stale in old[3:]:
            try:
                os.remove(stale)
            except OSError:
                pass
    except Exception:  # noqa: BLE001 — quarantine must never break a read
        pass


def read_json(path, default=None):
    """Return the JSON document at ``path``, or ``default`` on any read/parse error.

    A file that exists but does not parse is quarantined aside (see
    ``_quarantine_corrupt``) instead of being silently defaulted on every
    read; a missing file just serves the default.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        return json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        # Confirm the bytes are STABLE before moving the file: a writer that is
        # mid-write leaves a transient truncation, and quarantining it would
        # steal the live snapshot. Same bytes twice = genuinely corrupt.
        try:
            with open(path, "r", encoding="utf-8") as f:
                again = f.read()
        except OSError:
            again = None
        if again is not None and again == raw:
            _quarantine_corrupt(path)
        return default
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001
        return default


def read_registry(path, **defaults):
    """Read the JSON registry at ``path`` and guarantee its top-level keys exist.

    Every registry (agents, jobs, routines, teams) is a plain ``{...: {}, "seq": 0}``
    document whose readers must survive a missing or corrupt file AND a document
    written by an older version. ``read_registry(FILE, agents={}, seq=0)`` is that
    contract in one place instead of four slightly different copies (JAG-483).
    """
    d = read_json(path, None)
    d = d if isinstance(d, dict) else {}
    for k, v in defaults.items():
        d.setdefault(k, v)
    return d


def retract_seq(d, key):
    """Pull a registry counter back to the highest LIVE record number.

    Deletes pop the record but never touched ``seq``, so A/J/R/T numbers grew
    forever (delete 50 agents, the next is still A51 — then A10000). Retracting
    to ``max(live n)`` means: deleting everything restarts at 1; deleting the
    top pulls the counter back; deleting from the middle changes nothing.
    Retraction only stops the counter running away — the create path calls
    `free_number` to fill a freed MIDDLE slot. Call it inside the store lock
    after any pop.
    """
    live = []
    for rec in (d.get(key) or {}).values():
        try:
            live.append(int((rec or {}).get("n") or 0))
        except (TypeError, ValueError):
            continue   # one malformed record must not disable the whole retract
    d["seq"] = max(live + [0])
    return d


def free_number(d, key, *, start=1, reserved=(), exclude=None):
    """The LOWEST number at or above ``start`` that no LIVE record holds.

    The operator rule is "IDs reset after deletes — agent numbers, todos, jobs,
    every object", but a registry that only ever did ``seq += 1`` never gave a
    freed number back: measured 2026-12-27 on the live job store, ``seq`` 170
    for 49 records — 121 holes nobody could reuse (a deleted J2 stayed gone,
    the next job was J171). `retract_seq` fixes only the TOP (a delete of the
    highest record); this fills a MIDDLE hole, which is what a create needs.

    ``reserved`` holds numbers pinned by another rule (agents: A1, A8; a
    non-int like the ``AX`` literal is ignored). ``exclude`` skips one record
    by its key (an update that re-mints its own number). A record without an
    int ``n`` reads as 0 and is ignored.
    """
    used = {int(r) for r in reserved if isinstance(r, int)}
    for k, rec in (d.get(key) or {}).items():
        if exclude is not None and k == exclude:
            continue
        try:
            used.add(int((rec or {}).get("n") or 0))
        except (TypeError, ValueError):
            continue
    n = max(1, int(start or 1))
    while n in used:
        n += 1
    return n


def write_json(path, obj, *, indent=2, ensure_ascii=False, sort_keys=False, bak=False):
    """Atomically write ``obj`` as JSON to ``path``.

    Writes to a unique ``<path>.<uuid>.tmp`` in the same directory, then
    ``os.replace`` it onto the target so a reader never sees a half-written
    file. The unique temp name is deliberate — see the module docstring. An
    existing target keeps its own mode (v1446). ``bak=True`` keeps the previous
    version at ``<path>.bak`` for `restore_bak` (overlay/``.local`` owners).
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    mode = _existing_mode(path)
    if bak and os.path.isfile(path):
        _fail_back(path)
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=indent, ensure_ascii=ensure_ascii, sort_keys=sort_keys)
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def write_text(path, text, *, mode=None, bak=False):
    """Atomically write ``text`` (UTF-8) to ``path`` using a unique temp file.

    When ``mode`` is given (e.g. ``0o600`` for a secrets file such as the repo
    ``.env``) the temp is created with it, so ``os.replace`` lands those
    permissions from birth — no window where the target is world-readable, and
    no in-place truncate that a crash could leave empty (3f58c896aa8e). When ``mode`` is
    absent and the target already exists, the target's OWN mode is reused, so an
    atomic overwrite never resets it (v1446). ``bak=True`` keeps the previous
    version at ``<path>.bak`` for `restore_bak` (overlay/``.local`` owners).
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if bak and os.path.isfile(path):
        _fail_back(path)
    if mode is None:
        mode = _existing_mode(path)
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex)
    body = text if isinstance(text, str) else ("" if text is None else str(text))
    try:
        if mode is None:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(body)
        else:
            fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, mode)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
            # os.open is umask-filtered; force the exact bits before the replace.
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def safe_id(val, default="unknown", max_len=96):
    """Sanitize ``val`` into a safe filename token (alnum + ``._-``)."""
    s = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(val or default))[:max_len]
    return s or default


def path_under(path, root):
    """Return True when ``path`` resolves inside ``root`` (both realpath'd)."""
    try:
        p = os.path.realpath(path)
        r = os.path.realpath(root)
        return p == r or p.startswith(r + os.sep)
    except Exception:  # noqa: BLE001
        return False


def guard_new_root_write(path, root):
    """False only for a NEW file directly at a GIT checkout root (J53 guard).

    Deliveries/reports belong in ``<root>/.longrun/scratch/``; a brand-new
    file at the checkout root is the recurrence this refuses. Existing
    files (edits), nested paths, scratch paths and paths outside any git
    checkout are allowed. The git root is discovered by walking up from
    the file's directory, so a workspace that is a subdirectory of a
    checkout is still guarded at the checkout root (a NEW file directly
    at that root); temp/session workspaces (no .git ancestor) are free.
    ``root`` is the caller's workspace hint — the discovered checkout
    root wins when the file sits directly at it.
    """
    try:
        p = os.path.realpath(path)
        r = os.path.realpath(root)
        if not p.startswith(r + os.sep) and os.path.dirname(p) != r:
            # Outside the hinted workspace: only guard when the file is
            # directly at a discovered git root.
            if not _at_git_root(p):
                return True
        elif os.path.dirname(p) == r:
            if not _at_git_root(p):
                return True
        else:
            return True  # nested under the workspace: allowed
        return os.path.isfile(p)
    except Exception:  # noqa: BLE001 — never break a write on the guard itself
        return True


def _at_git_root(p):
    """True when ``p``'s directory IS a git checkout root (has .git)."""
    d = os.path.dirname(p)
    return os.path.exists(os.path.join(d, ".git"))
