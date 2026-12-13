#!/usr/bin/env python3
"""b973c5e3d4ca — the remaining harness STATE writes go through the ONE atomic writer.

3f58c896aa8e fixed the `.env`. This closes the class for the other PERSISTENT writes that
lose REAL state on a crash mid-write:

  * `subagent.save_cfg` — a truncated `subagents.yaml` silently RESETS the
    operator's subagent settings to the defaults on the next load (`load_cfg`
    falls back to `DEFAULT_CFG` on a broken file).
  * `plan.verify.restore` — a partial restore corrupts the very file the pre-image
    is meant to bring back.
  * `automation_log._compact` — a crash mid-compact truncates the automation
    ledger, the only record of what a stateless run wrote.

Each now routes through `util.fswrite.write_text` (atomic: unique temp + os.replace)
instead of a truncating in-place `open(..., "w")`.

Deterministic: temp paths, the writer recorded. No model, server or network.
Run: python3 tests/acceptance/b973c5e3d4ca_state_writes_are_atomic.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1438-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
LED = os.path.join(TMP, "ledger.ndjson")
os.environ["LONGRUN_AUTOMATION_LEDGER"] = LED
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite                 # noqa: E402
from longrun.agent import subagent as SA         # noqa: E402
from longrun.plan import verify as PV            # noqa: E402
from longrun.agent import automation_log as AL   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _patch(mod):
    """Record calls to `mod.write_text`, tolerating the pre-fix (missing) name."""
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


# ---- A. subagent.save_cfg ----------------------------------------------------
SA.CFG_PATH = os.path.join(TMP, "subagents.yaml")
_sa, _rsa = _patch(SA)
try:
    SA.save_cfg({"max_steps": 7})
finally:
    _rsa()
check("A1 subagent.save_cfg routes through the atomic writer",
      # 2026-12-13: saves land in the gitignored OVERLAY (2026-12-11 split) —
      # the shipped config/subagents.yaml is read-only; pin the overlay path.
      _sa.get("path") == SA._overlay_path(), _sa.get("path"))

# ---- B. plan.verify.restore --------------------------------------------------
PVP = os.path.join(TMP, "restore_target.txt")
_pv, _rpv = _patch(PV)
try:
    PV.restore(PVP, {"exists": True, "content": "RESTORED"})
finally:
    _rpv()
check("B1 plan.verify.restore routes through the atomic writer",
      _pv.get("path") == PVP, _pv.get("path"))

# ---- C. automation_log._compact ---------------------------------------------
with open(LED, "w", encoding="utf-8") as f:
    f.write("seed\n")
AL._MAX_BYTES = -1   # force the compact branch (any real size is > -1)
_al, _ral = _patch(AL)
try:
    AL._compact([{"kind": "run", "run_id": "r1"}, {"kind": "write", "tool": "fs.write"}])
finally:
    _ral()
check("C1 automation_log._compact routes through the atomic writer",
      _al.get("path") == AL.LEDGER_FILE, _al.get("path"))

# ---- D. the writer itself is truncation-safe --------------------------------
P = os.path.join(TMP, "t.txt")
with open(P, "w", encoding="utf-8") as f:
    f.write("ORIGINAL")
_real_replace = os.replace


def _boom(src, dst):
    raise OSError("simulated crash between write and replace")


os.replace = _boom
try:
    try:
        fswrite.write_text(P, "NEW")
    except Exception:  # noqa: BLE001 — the crash propagates; the file must survive
        pass
finally:
    os.replace = _real_replace
check("D1 a failed replace leaves the original intact",
      open(P, encoding="utf-8").read() == "ORIGINAL", open(P, encoding="utf-8").read())

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
