#!/usr/bin/env python3
"""383b95642f8b — the editor Save and the two pre-image RESTORES are atomic too.

Closing the 3f58c896aa8e/b973c5e3d4ca durability class for the remaining places that write a
file the harness or the operator depends on with a truncating in-place
`open(..., "w")`:

  * `api_v02.fs_write` — `POST /api/fs/write`, the WebUI editor's SAVE of the
    operator's own file. A crash mid-save corrupts that file.
  * `tools.edits.undo` — restores a file's FIRST pre-image.
  * `rewind.restore_workspace` — restores the workspace files a rewind reverts.

Each now routes through the ONE atomic writer `util.fswrite.write_text`
(unique temp + `os.replace`).

Section E: `os.replace` lands the TEMP file's mode, so these conversions reset
the target's permissions (0755 -> 0664, and a 0600 secret -> 0664). The writer
now carries an existing target's mode itself, so every caller keeps it (v1446).

Deterministic: temp data dir / workspace, the writer recorded. No model/server/network.
Run: python3 tests/acceptance/383b95642f8b_editor_and_restore_writes_atomic.py
"""

import os
import stat
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1439-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_EDITOR_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
WS = tempfile.mkdtemp(prefix="sf-v1439-ws-")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite                # noqa: E402
from longrun.tools import edits                 # noqa: E402
from longrun.memory import rewind               # noqa: E402
from longrun.core import api_v02                # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _patch(mod):
    seen = {}
    real = getattr(mod, "write_text", None)

    def rec(path, text, *a, **kw):
        seen["path"] = path
        seen["text"] = text
        if real is not None:
            return real(path, text, *a, **kw)
        with open(path, "w", encoding="utf-8") as f:   # pre-fix: emulate a plain write
            f.write(text)

    mod.write_text = rec

    def restore():
        if real is not None:
            mod.write_text = real
        elif hasattr(mod, "write_text"):
            delattr(mod, "write_text")

    return seen, restore


# ---- A. tools.edits.undo -----------------------------------------------------
EK = "s-383b95642f8b"
FP = os.path.join(WS, "a.txt")
with open(FP, "w", encoding="utf-8") as f:
    f.write("AFTER")
edits.record(EK, FP, "BEFORE", "AFTER", "modified")
_ea, _rea = _patch(edits)
try:
    edits.undo(EK, FP)
finally:
    _rea()
check("A1 tools.edits.undo routes through the atomic writer",
      _ea.get("path") == FP, _ea.get("path"))

# ---- B. rewind.restore_workspace --------------------------------------------
RK = "s-v1439r"
RP = os.path.join(WS, "b.txt")
with open(RP, "w", encoding="utf-8") as f:
    f.write("AFTER2")
edits.record(RK, RP, "BEFORE2", "AFTER2", "modified")
_rw, _rew = _patch(rewind)
try:
    rewind.restore_workspace(RK, 0)
finally:
    _rew()
check("B1 rewind.restore_workspace routes through the atomic writer",
      _rw.get("path") == RP, _rw.get("path"))

# ---- C. api_v02.fs_write (the editor Save) ----------------------------------
CP = os.path.join(WS, "c.txt")
with open(CP, "w", encoding="utf-8") as f:
    f.write("OLD")
_va = api_v02._fs_allowed_roots
_vd = api_v02._fs_deny
_vj = api_v02._journal_save
_vp = api_v02._publish
api_v02._fs_allowed_roots = lambda qs=None: [WS]
api_v02._fs_deny = lambda p, tool: None
api_v02._journal_save = lambda *a, **k: None
api_v02._publish = lambda *a, **k: None
_ca, _rca = _patch(api_v02)
try:
    out = api_v02.fs_write({"path": CP, "content": "NEW"})
finally:
    _rca()
    api_v02._fs_allowed_roots = _va
    api_v02._fs_deny = _vd
    api_v02._journal_save = _vj
    api_v02._publish = _vp
check("C1 the editor Save routes through the atomic writer",
      _ca.get("path") == CP, (_ca.get("path"), out))
check("C2 the Save actually landed", open(CP, encoding="utf-8").read() == "NEW")

# ---- D. the writer is truncation-safe ---------------------------------------
P = os.path.join(WS, "t.txt")
with open(P, "w", encoding="utf-8") as f:
    f.write("ORIGINAL")
_real_replace = os.replace


def _boom(src, dst):
    raise OSError("simulated crash between write and replace")


os.replace = _boom
try:
    try:
        fswrite.write_text(P, "NEW")
    except Exception:  # noqa: BLE001
        pass
finally:
    os.replace = _real_replace
check("D1 a failed replace leaves the original intact",
      open(P, encoding="utf-8").read() == "ORIGINAL")

# ---- E. the atomic writer keeps the target's mode (regression: 383b95642f8b) --------
# `os.replace` lands the TEMP file's mode, so routing an in-place write through
# `write_text` reset the target: a 0755 script became 0664, and worse a 0600
# secret became 0664 (group/other-readable). The agent doors hand-patched the
# mode; the ONE writer must own the contract so the editor Save / undo / rewind
# / pre-image restore all keep it too (v1446).
def _mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


M1 = os.path.join(WS, "m1.sh")
with open(M1, "w", encoding="utf-8") as f:
    f.write("OLD")
os.chmod(M1, 0o755)
fswrite.write_text(M1, "NEW")
check("E1 write_text keeps a 0755 executable's mode", _mode(M1) == 0o755, oct(_mode(M1)))

M2 = os.path.join(WS, "m2.secret")
with open(M2, "w", encoding="utf-8") as f:
    f.write("OLD")
os.chmod(M2, 0o600)
fswrite.write_text(M2, "NEW")
check("E2 write_text keeps a 0600 secret's mode (no world-readable window)",
      _mode(M2) == 0o600, oct(_mode(M2)))

MJ = os.path.join(WS, "m.json")
fswrite.write_json(MJ, {"a": 1})
os.chmod(MJ, 0o640)
fswrite.write_json(MJ, {"a": 2})
check("E3 write_json keeps the mode too", _mode(MJ) == 0o640, oct(_mode(MJ)))

M3 = os.path.join(WS, "m3.sh")
with open(M3, "w", encoding="utf-8") as f:
    f.write("ORIGINAL")
os.chmod(M3, 0o755)
api_v02._fs_allowed_roots = lambda qs=None: [WS]
api_v02._fs_deny = lambda p, tool: None
api_v02._journal_save = lambda *a, **k: None
api_v02._publish = lambda *a, **k: None
try:
    api_v02.fs_write({"path": M3, "content": "SAVED"})
finally:
    api_v02._fs_allowed_roots = _va
    api_v02._fs_deny = _vd
    api_v02._journal_save = _vj
    api_v02._publish = _vp
check("E4 the editor Save keeps the file's 0755 mode",
      _mode(M3) == 0o755 and open(M3, encoding="utf-8").read() == "SAVED", oct(_mode(M3)))

MN = os.path.join(WS, "mnew.txt")
REF = os.path.join(WS, "m_ref.txt")
with open(REF, "w", encoding="utf-8") as f:
    f.write("x")
fswrite.write_text(MN, "x")
check("E5 a NEW file still gets the ordinary umask default mode (nothing to preserve)",
      _mode(MN) == _mode(REF), (oct(_mode(MN)), oct(_mode(REF))))

MF = os.path.join(WS, "mforced.env")
fswrite.write_text(MF, "SECRET", mode=0o600)
check("E6 an explicit mode still forces 0600", _mode(MF) == 0o600, oct(_mode(MF)))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
