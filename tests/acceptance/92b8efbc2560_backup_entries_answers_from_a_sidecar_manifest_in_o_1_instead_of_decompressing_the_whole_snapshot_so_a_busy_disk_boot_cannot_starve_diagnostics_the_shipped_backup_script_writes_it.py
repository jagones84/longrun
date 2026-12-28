#!/usr/bin/env python3
"""92b8efbc2560 — backup_entries answers from a sidecar manifest in O(1) instead of decompressing the whole snapshot, so a busy-disk boot cannot starve diagnostics; the shipped backup script writes it

WHY: on 2026-12-28 every service start left the Diagnostics panel on the cold
"still computing" placeholder for ~140 s. The new per-check timing named the
culprit: the `backup` check. Its `backup_entries()` decompresses the WHOLE
~500 MB snapshot tar.gz, because the tar orders `data/` first and
`config/config.json` LAST — so every listing reads the entire archive. A single
read is ~2.7 s on an idle, cached disk, but on a boot that saturates the disk it
starved /api/diagnostics for 137 s.

Fix: the snapshot is left with a tiny `<snapshot>.manifest.json` sidecar naming
its top-level members. `backup_entries()` reads the sidecar (validated against
the snapshot's (mtime_ns, size) stamp) in O(1); a missing/stale sidecar falls
back to listing the tar AND rewrites the sidecar, so at most ONE cold read ever
happens per snapshot. The canonical backup script now lives IN the repo
(`scripts/backup-data-15min.sh`) — before this it existed only at the installed
path, a hidden step a fresh clone could not reproduce (spec #17).

Pins:
  A  no sidecar -> the tar is listed and a sidecar is left behind, stamped right;
  B  a matching sidecar answers WITHOUT opening the tar at all (O(1));
  C  a stale sidecar is ignored and the tar is read instead;
  D  an incomplete snapshot (no config) is still flagged by the diagnostics check;
  E  the canonical script ships in the repo, keeps the whole-folder tar, and
     writes the sidecar from the SAME operands.

Deterministic and offline: a tiny local tar.gz in a temp dir; no model, no
network, no server, and never the real ~/.longrun.
Run: python3 tests/acceptance/92b8efbc2560_..._.py
"""
import json
import os
import shutil
import sys
import tarfile
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-backup-manifest-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.util import paths            # noqa: E402
from longrun.core import diagnostics as diag  # noqa: E402

_BK = os.path.join(_TMP, "backups")
os.makedirs(_BK, exist_ok=True)
paths.backup_dir = lambda: _BK            # never the operator's real ~/backups


def _clear_memo():
    paths._BACKUP_ENTRIES_MEMO["stamp"] = None
    paths._BACKUP_ENTRIES_MEMO["entries"] = []


def _reset():
    _clear_memo()
    try:
        os.remove(paths.backup_manifest_file())
    except OSError:
        pass


def _make_snapshot(with_config=True):
    """A tar.gz mirroring reality: data/ members FIRST, config/ LAST."""
    _src = os.path.join(_TMP, "src")
    with tarfile.open(paths.backup_file(), "w:gz") as tf:
        for name in ("data/sessions/a.json", "data/events.db"):
            p = os.path.join(_src, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write("{}")
            tf.add(p, arcname=name)
        if with_config:
            p = os.path.join(_src, "config/config.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write("{}")
            tf.add(p, arcname="config/config.json")


# ---- A) no sidecar -> list the tar, then LEAVE a correctly stamped sidecar ----
_reset()
_make_snapshot()
_ents = paths.backup_entries()
check("A1 the tar is listed when no sidecar exists",
      _ents == ["config", "data"], _ents)
check("A2 the first read leaves a sidecar so the next one is O(1)",
      os.path.exists(paths.backup_manifest_file()), paths.backup_manifest_file())
with open(paths.backup_manifest_file()) as _fh:
    _man = json.load(_fh)
check("A3 the sidecar is stamped to the snapshot it describes",
      _man.get("entries") == ["config", "data"]
      and int(_man.get("size", -1)) == os.stat(paths.backup_file()).st_size
      and int(_man.get("mtime_ns", -1)) == os.stat(paths.backup_file()).st_mtime_ns,
      _man)

# ---- B) a matching sidecar answers WITHOUT opening the tar (O(1)) -------------
_clear_memo()                              # keep the sidecar written by A
_called = {"tar": False}
_orig_open = tarfile.open


def _spy_open(*a, **k):
    _called["tar"] = True
    return _orig_open(*a, **k)


tarfile.open = _spy_open
try:
    _ents = paths.backup_entries()
finally:
    tarfile.open = _orig_open
check("B1 a matching sidecar answers without opening the tar",
      _ents == ["config", "data"] and not _called["tar"], (_ents, _called))

# ---- C) a STALE sidecar is ignored; the tar is read instead -------------------
_reset()
_make_snapshot()
with open(paths.backup_manifest_file(), "w") as _fh:
    json.dump({"mtime_ns": 1, "size": 1, "entries": ["config"]}, _fh)
_ents = paths.backup_entries()
check("C1 a stale sidecar is ignored and the tar is read instead",
      _ents == ["config", "data"], _ents)

# ---- D) an incomplete snapshot is still flagged by the diagnostics check ------
_reset()
_make_snapshot(with_config=False)
_codes = [i.get("code") for i in diag.backup_issues()]
check("D1 a snapshot missing config/ is still flagged backup.incomplete",
      "backup.incomplete" in _codes, _codes)

# ---- E) the canonical script ships in the repo and writes the sidecar ---------
_script = os.path.join(REPO, "scripts", "backup-data-15min.sh")
check("E1 the canonical backup script lives in the repo", os.path.exists(_script), _script)
_txt = ""
if os.path.exists(_script):
    with open(_script, encoding="utf-8") as _fh:
        _txt = _fh.read()
check("E2 it tars the whole data folder, only the codebase index out",
      "--exclude=data/codebase" in _txt and "data config/config.json" in _txt, "")
check("E3 it writes the sidecar manifest for the snapshot it just made",
      ".manifest.json" in _txt and "entries" in _txt and "mtime_ns" in _txt, "")

shutil.rmtree(_TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
