#!/usr/bin/env python3
"""3f58c896aa8e — the `.env` (ALL credentials) is written ATOMICALLY, 0600 from birth.

`keys._env_file_upsert` wrote the repo `.env` — every provider key plus
`LONGRUN_TOKEN` — with a direct `open(ENV_FILE, "w")`. That TRUNCATES in place:
a crash / kill / disk error between the truncate and the flush leaves the
credentials file empty or half-written, and the service cannot authenticate on
the next restart. It is also created world-readable until a later `chmod`.

Fix: route the write through the ONE atomic writer `util.fswrite.write_text`,
which gains an optional `mode` so the temp is created `0600` and `os.replace`
lands those permissions from birth (no truncation window, no readable window).

Deterministic: temp `.env`, `os.replace` stubbed to fail. No model/server/network.
Run: python3 tests/acceptance/3f58c896aa8e_env_write_is_atomic.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1437-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite                # noqa: E402
from longrun.model import keys as K             # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _wt(path, text, mode):
    """Call the writer with `mode`; tolerate the pre-fix signature (no `mode`)."""
    try:
        return fswrite.write_text(path, text, mode=mode)
    except TypeError:
        return fswrite.write_text(path, text)


ENVDIR = tempfile.mkdtemp(prefix="sf-v1437-env-")
ENVP = os.path.join(ENVDIR, ".env")
with open(ENVP, "w", encoding="utf-8") as f:
    f.write("OPENROUTER_API_KEY=old\nOTHER=keep\n")

# ---- A. the .env upsert routes through the atomic writer, asking 0600 --------
K.ENV_FILE = ENVP
_seen = {}
_real_wt = getattr(K, "write_text", _wt)


def _rec(path, text, **kw):
    _seen["path"] = path
    _seen["kw"] = kw
    return _real_wt(path, text, **kw)


K.write_text = _rec
try:
    K._env_file_upsert("OPENROUTER_API_KEY", "new-secret")
finally:
    if hasattr(K, "write_text"):
        K.write_text = _real_wt

check("A1 the .env upsert routes through the atomic writer",
      _seen.get("path") == ENVP, _seen.get("path"))
check("A2 it asks for mode 0600 (secrets from birth)",
      _seen.get("kw", {}).get("mode") == 0o600, _seen.get("kw"))
_body = open(ENVP, encoding="utf-8").read()
check("A3 the update landed and preserved the other line",
      "OPENROUTER_API_KEY=new-secret" in _body and "OTHER=keep" in _body, _body)

# ---- B. a failing replace leaves the ORIGINAL intact (true atomicity) --------
P = os.path.join(ENVDIR, "target.txt")
with open(P, "w", encoding="utf-8") as f:
    f.write("ORIGINAL")
_real_replace = os.replace


def _boom(src, dst):
    raise OSError("simulated crash between write and replace")


os.replace = _boom
try:
    try:
        _wt(P, "NEW", 0o600)
    except Exception:  # noqa: BLE001 — the crash propagates; the file must be untouched
        pass
finally:
    os.replace = _real_replace
check("B1 a failed replace leaves the original intact",
      open(P, encoding="utf-8").read() == "ORIGINAL", open(P, encoding="utf-8").read())
check("B2 a failed replace leaves no .tmp behind",
      not [n for n in os.listdir(ENVDIR) if n.endswith(".tmp")], os.listdir(ENVDIR))

# ---- C. a normal write lands the content AND 0600 ---------------------------
_wt(P, "FRESH", 0o600)
check("C1 the write landed", open(P, encoding="utf-8").read() == "FRESH", open(P, encoding="utf-8").read())
check("C2 the file mode is 0600", (os.stat(P).st_mode & 0o777) == 0o600,
      oct(os.stat(P).st_mode & 0o777))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
