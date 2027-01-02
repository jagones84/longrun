#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the routing config is handed out as a copy and saved atomically (DR-N).) — pins wording/structure/call-shape in model; drift reddens it with the behaviour intact
"""5ba48c04a2d5 — the routing config is handed out as a copy and saved atomically (DR-N).

Two defects, one owner:
  * `load_config()` returned the module cache ITSELF, so any caller that mutated
    what it received changed the live routing for every later turn — a writer
    with no save, no audit row, and no way to find it.
  * `save_config()` wrote `config/routing.yaml` in place, so an interrupted save
    (kill, crash, full disk) left a half file the next start cannot parse.

Now the cache is a deep copy in both directions and the write is tmp + os.replace.

2026-12-11: the save target moved — `save_config` writes ONLY the delta vs the
shipped file into a gitignored overlay (`LONGRUN_ROUTING_OVERLAY`, default
`<data>/routing.overlay.yaml`), never the base file. Sections A–D below run
against that layering (base = scratch copy, overlay = scratch); E pins the
stronger guarantee that replaced comment-carrying: the shipped base (and its
comments) is byte-identical after any save.

Deterministic: scratch base + scratch overlay, no model, no network, no server.
"""
import json
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="sf-v921-")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CFG_PATH = os.path.join(_tmp, "routing.yaml")
OVL_PATH = os.path.join(_tmp, "routing.overlay.yaml")
os.environ["LONGRUN_ROUTING_CFG"] = CFG_PATH
os.environ["LONGRUN_ROUTING_OVERLAY"] = OVL_PATH
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import routing  # noqa: E402
from longrun.util import fswrite  # noqa: E402
from longrun.util.dataio import dump_yaml as _dump  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _reset():
    routing._cache = None
    routing._cache_mtime = None


BASE = {"roles": {"chat": {"pattern": "a", "fallbacks": []},
                  "agent": {"pattern": "b", "fallbacks": ["x"]}},
        "default_fallbacks": []}
with open(CFG_PATH, "w", encoding="utf-8") as _f:
    _f.write(_dump(BASE))
_reset()
routing.save_config(dict(BASE))

# ---- A: the returned dict is not the cache -----------------------------------
cfg = routing.load_config()
check("A1 a read returns a copy, not the cache itself",
      cfg is not routing._cache, type(cfg).__name__)
cfg["roles"]["chat"]["pattern"] = "HIJACKED"
cfg["default_fallbacks"].append("evil")
check("A2 a NESTED mutation does not reach the next read",
      routing.load_config()["roles"]["chat"]["pattern"] == "a",
      routing.load_config()["roles"]["chat"]["pattern"])
check("A3 a top-level mutation does not reach the next read",
      routing.load_config()["default_fallbacks"] == [],
      routing.load_config()["default_fallbacks"])
_ok_a4 = "HIJACKED" not in open(CFG_PATH, encoding="utf-8").read()
if os.path.isfile(OVL_PATH):
    _ok_a4 = _ok_a4 and "HIJACKED" not in open(OVL_PATH, encoding="utf-8").read()
check("A4 neither file on disk was touched by a read", _ok_a4, "")

# ---- B: save keeps a copy of what it was given --------------------------------
given = routing.load_config()
given["roles"]["agent"]["pattern"] = "c"
routing.save_config(given)
given["roles"]["agent"]["pattern"] = "MUTATED-AFTER-SAVE"
check("B1 the save persisted the value at save time",
      routing.load_config()["roles"]["agent"]["pattern"] == "c",
      routing.load_config()["roles"]["agent"]["pattern"])
check("B2 mutating the caller's dict after the save cannot change the cache",
      routing._cache["roles"]["agent"]["pattern"] == "c",
      routing._cache["roles"]["agent"]["pattern"])
check("B3 a reload reads the same value back from disk",
      routing.load_config(reload=True)["roles"]["agent"]["pattern"] == "c",
      routing.load_config(reload=True)["roles"]["agent"]["pattern"])

# ---- C: an interrupted save leaves the previous file intact -------------------
# The save target is the overlay (the base is never written); both must be
# byte-identical after the interrupted write.
_base_before = open(CFG_PATH, encoding="utf-8").read()
_before = open(OVL_PATH, encoding="utf-8").read()
_orig_replace = fswrite.os.replace


def _boom(src, dst):
    raise OSError("interrupted")


fswrite.os.replace = _boom
try:
    try:
        routing.save_config({"roles": {"chat": {"pattern": "NEW"}},
                             "default_fallbacks": ["x"]})
        _raised = False
    except OSError:
        _raised = True
finally:
    fswrite.os.replace = _orig_replace
_after = open(OVL_PATH, encoding="utf-8").read()
check("C1 the failure is surfaced, not swallowed", _raised is True, _raised)
check("C2 the previous overlay is byte-identical (no half-written YAML)",
      _after == _before, (_before[:40], _after[:40]))
check("C2b and the base was never rewritten",
      open(CFG_PATH, encoding="utf-8").read() == _base_before, "")
check("C3 the file still parses as the old config",
      routing.load_config(reload=True)["roles"]["chat"]["pattern"] == "a",
      routing.load_config(reload=True)["roles"]["chat"]["pattern"])

# ---- D: no temp file is left behind in the config directory -------------------
_leftovers = [n for n in os.listdir(_tmp) if ".tmp" in n]
check("D1 no .tmp file is left next to the config", not _leftovers, _leftovers)

# ---- E: the shipped base (and its comments) is never rewritten ---------------
# 2026-12-11: comment-carrying is obsolete — the base is read-only, so a
# comment in it survives by construction. What E pins is stronger: a save
# leaves the base byte-identical AND the new value is live via the overlay.
with open(CFG_PATH, "w", encoding="utf-8") as f:
    f.write("# operator note: keep me\nroles:\n  chat:\n    pattern: a\n")
_base_e = open(CFG_PATH, encoding="utf-8").read()
_reset()
cfg = routing.load_config()
cfg["roles"]["chat"]["fallbacks"] = ["y"]
routing.save_config(cfg)
_saved = open(CFG_PATH, encoding="utf-8").read()
check("E1 a settings save leaves the shipped base byte-identical",
      _saved == _base_e, _saved[:80])
check("E2 the operator's comment is still in the base",
      "# operator note: keep me" in _saved, _saved[:80])
check("E3 and the new value is live via the overlay",
      routing.load_config(reload=True)["roles"]["chat"]["fallbacks"] == ["y"],
      routing.load_config(reload=True)["roles"]["chat"]["fallbacks"])

# ---- F: the single write path is the atomic overlay one ----------------------
_src = open(os.path.join(REPO, "src", "longrun", "model", "routing.py"),
            encoding="utf-8").read()
check("F1 routing.py no longer opens the config for writing directly",
      'open(CONFIG_PATH, "w"' not in _src, "")
check("F2 it writes through fswrite.write_text",
      "write_text(lpath" in _src, "")
check("F3 and the save target is the live local file, never the shipped base",
      "def _overlay_path" in _src
      and "write_text(CONFIG_PATH" not in _src, "")

print("\n---\nv921: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
