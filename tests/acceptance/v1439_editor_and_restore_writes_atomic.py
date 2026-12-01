#!/usr/bin/env python3
"""v1439 — the editor Save and the two pre-image RESTORES are atomic too.

Closing the v1437/v1438 durability class for the remaining places that write a
file the harness or the operator depends on with a truncating in-place
`open(..., "w")`:

  * `api_v02.fs_write` — `POST /api/fs/write`, the WebUI editor's SAVE of the
    operator's own file. A crash mid-save corrupts that file.
  * `tools.edits.undo` — restores a file's FIRST pre-image.
  * `rewind.restore_workspace` — restores the workspace files a rewind reverts.

Each now routes through the ONE atomic writer `util.fswrite.write_text`
(unique temp + `os.replace`).

Deterministic: temp data dir / workspace, the writer recorded. No model/server/network.
Run: python3 tests/acceptance/v1439_editor_and_restore_writes_atomic.py
"""

import os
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
EK = "s-v1439"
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

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
