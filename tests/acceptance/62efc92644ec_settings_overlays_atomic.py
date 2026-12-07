#!/usr/bin/env python3
"""62efc92644ec — the two SETTINGS overlays are written atomically too.

3f58c896aa8e fixed the `.env`, b973c5e3d4ca the state/config writes, 383b95642f8b the editor Save and
the pre-image restores, 9edf9047f49e the two gate baselines. This closes the class for
the two remaining SETTINGS OVERLAYS the operator edits from the WebUI (b973c5e3d4ca
fixed `subagents.yaml` for exactly this reason and left the analogous pair):

  * `memory/indexcfg.save_config` -> `data/index.overlay.yaml`, the code-index /
    knowledge-base SETTINGS delta. A truncated in-place write makes `load_config`
    fall back to the defaults, silently reverting the operator's index settings.
  * `model/compaction_config.save` -> `config/compaction.local.yaml`, the
    compaction policy SETTINGS. Same failure: a truncated write silently reverts
    them to the shipped defaults on the next load.

Each now routes through the ONE atomic writer `util.fswrite.write_text` (unique
temp + `os.replace`) instead of a truncating in-place `open(..., "w")`.

Deterministic: temp paths, the writer recorded. No model, server or network.
Run: python3 tests/acceptance/62efc92644ec_settings_overlays_atomic.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1441-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite                    # noqa: E402
from longrun.memory import indexcfg as IC           # noqa: E402
from longrun.model import compaction_config as CC   # noqa: E402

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


# ---- A. memory/indexcfg.save_config -----------------------------------------
_ic, _ric = _patch(IC)
try:
    IC.save_config({"enabled": False, "max_file_kb": 999})
finally:
    _ric()
check("A1 indexcfg.save_config routes through the atomic writer",
      _ic.get("path") == IC.OVERLAY_PATH, _ic.get("path"))
check("A2 the index overlay round-trips through load_config",
      IC.load_config().get("max_file_kb") == 999, IC.load_config().get("max_file_kb"))

# ---- B. model/compaction_config.save ----------------------------------------
# Never touch the real repo config in a test: point the overlay at the temp dir.
CC._LOCAL_PATH = os.path.join(TMP, "compaction.local.yaml")
_cc, _rcc = _patch(CC)
try:
    CC.save(trigger_pct=55)
finally:
    _rcc()
check("B1 compaction_config.save routes through the atomic writer",
      _cc.get("path") == CC._LOCAL_PATH, _cc.get("path"))
check("B2 the compaction overlay round-trips through load",
      CC.load(force=True).get("trigger_pct") == 55, CC.load(force=True).get("trigger_pct"))

# ---- C. truncation safety: a failed replace leaves the overlay intact --------
P = os.path.join(TMP, "overlay.json")
with open(P, "w", encoding="utf-8") as f:
    f.write("OLD")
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
check("C1 a failed replace leaves the original overlay intact",
      open(P, encoding="utf-8").read() == "OLD", open(P, encoding="utf-8").read())

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
