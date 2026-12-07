#!/usr/bin/env python3
"""9edf9047f49e — the two self-improvement GATE baselines are written atomically.

3f58c896aa8e fixed the `.env`, b973c5e3d4ca the state/config writes, 383b95642f8b the editor Save and
the pre-image restores. This closes the class for the two files that are GATE
BASELINES, not caches — losing them on a crash silently disables a safety gate:

  * `memory/skills.save_digests` -> `skills.digests.json`, the skill TRUST
    baseline. `load_digests` reads a truncated/half-written file as "never
    recorded" (`{}`), so every baseline skill silently reads as `new` and the
    tamper check disables itself until the next install re-stamps it.
  * `plan/heldout.pin` -> `heldout/manifest.json`, the sealed judge's hash
    baseline. `load_manifest` returns None on a truncated/malformed file, so the
    gate answers `no_manifest` and the canary/before-promotion check silently
    stops refusing.

Each now routes through the ONE atomic writer `util.fswrite.write_json` (unique
temp + `os.replace`) instead of a truncating in-place `open(..., "w")`.

Deterministic: temp paths, the writer recorded. No model, server or network.
Run: python3 tests/acceptance/9edf9047f49e_gate_baselines_atomic.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1440-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_SKILLS_DIGESTS"] = os.path.join(TMP, "skills.digests.json")
os.environ["LONGRUN_HELDOUT_DIR"] = os.path.join(TMP, "heldout")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite                 # noqa: E402
from longrun.memory import skills as SK          # noqa: E402
from longrun.plan import heldout as HO           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _patch(mod):
    """Record calls to `mod.write_json`, tolerating the pre-fix (missing) name."""
    seen = {}
    real = getattr(mod, "write_json", None)

    def rec(path, obj, *a, **kw):
        seen["path"] = path
        if real is not None:
            return real(path, obj, *a, **kw)
        import json
        with open(path, "w", encoding="utf-8") as f:   # pre-fix: emulate a plain write
            json.dump(obj, f)

    mod.write_json = rec

    def restore():
        if real is not None:
            mod.write_json = real
        elif hasattr(mod, "write_json"):
            delattr(mod, "write_json")

    return seen, restore


# ---- A. memory/skills.save_digests ------------------------------------------
_sk, _rsk = _patch(SK)
try:
    ok = SK.save_digests({"alpha": "deadbeef"})
finally:
    _rsk()
check("A1 save_digests routes through the atomic writer",
      _sk.get("path") == SK._digests_path(), _sk.get("path"))
check("A2 save_digests still returns True on success", ok is True, ok)
check("A3 the trust baseline round-trips through load_digests",
      SK.load_digests() == {"alpha": "deadbeef"}, SK.load_digests())

# ---- B. plan/heldout.pin -----------------------------------------------------
HO_DIR = HO.dir()
os.makedirs(HO_DIR, exist_ok=True)
with open(os.path.join(HO_DIR, "SKILL.txt"), "w", encoding="utf-8") as f:
    f.write("sealed judge fixture\n")
_ho, _rho = _patch(HO)
try:
    HO.pin(paths=["SKILL.txt"])
finally:
    _rho()
check("B1 heldout.pin routes through the atomic writer",
      _ho.get("path") == HO.manifest_path(), _ho.get("path"))
m = HO.load_manifest()
check("B2 the held-out manifest round-trips through load_manifest",
      isinstance(m, dict) and "SKILL.txt" in (m.get("files") or {}), m)

# ---- C. truncation safety: a failed replace leaves the baseline intact -------
P = os.path.join(TMP, "baseline.json")
with open(P, "w", encoding="utf-8") as f:
    f.write('{"alpha": "OLD"}')
_real_replace = os.replace


def _boom(src, dst):
    raise OSError("simulated crash between write and replace")


os.replace = _boom
try:
    try:
        fswrite.write_json(P, {"alpha": "NEW"}, indent=1, sort_keys=True)
    except Exception:  # noqa: BLE001 — the crash propagates; the file must survive
        pass
finally:
    os.replace = _real_replace
check("C1 a failed replace leaves the original baseline intact",
      open(P, encoding="utf-8").read() == '{"alpha": "OLD"}',
      open(P, encoding="utf-8").read())

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
