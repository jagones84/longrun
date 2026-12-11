#!/usr/bin/env python3
"""e4fec2011224 — webuiconfig sync survives restart.

WHY: two WebUI writers rewrote TRACKED base files (`routing.save_config` ->
`config/routing.yaml`, `subagent.save_cfg` -> `config/subagents.yaml`), so a
restart/pull/worktree-merge could wipe the operator's edit; and the compaction
form silently dropped `overflow_note` (the form said "saved", the reload showed
the old value). Measured 2026-12-11 from the operator's report ("changed the
compaction trigger in the WebUI, gone after restart").

Pins the 100% contract (docs/ARCHITECTURE.md "WebUI <-> config sync"): every
structured Settings save lands in a gitignored overlay over a read-only base,
the base file is byte-identical after the save, and a cache reset (the restart
stand-in) returns the same effective values.

Deterministic: no network, no model, no live config write (all paths point at
a scratch dir).

Run: python3 tests/acceptance/e4fec2011224_webuiconfig_sync_survives_restart.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="cfg-sync-")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ["LONGRUN_DATA_DIR"] = DATA
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
# Point the two base files + all three overlays at scratch copies, so the test
# never touches the real checkout or the operator's live overlays.
SCRATCH_CFG = os.path.join(TMP, "config")
os.makedirs(SCRATCH_CFG, exist_ok=True)
import shutil as _shutil
for _name in ("routing.yaml", "subagents.yaml"):
    _shutil.copy2(os.path.join(REPO, "config", _name),
                   os.path.join(SCRATCH_CFG, _name))
os.environ["LONGRUN_ROUTING_CFG"] = os.path.join(SCRATCH_CFG, "routing.yaml")
os.environ["LONGRUN_ROUTING_OVERLAY"] = os.path.join(DATA, "routing.overlay.yaml")
os.environ["LONGRUN_SUBAGENTS_CFG"] = os.path.join(SCRATCH_CFG, "subagents.yaml")
os.environ["LONGRUN_SUBAGENTS_OVERLAY"] = os.path.join(DATA, "subagents.overlay.yaml")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


import subprocess as _sp


def _dirty():
    return _sp.run(["git", "status", "--porcelain", "--", "config", "src"],
                   cwd=REPO, capture_output=True, text=True).stdout.strip()


DIRTY_BEFORE = _dirty()

from longrun.model import routing  # noqa: E402
from longrun.agent import subagent  # noqa: E402
from longrun.model import compaction_config  # noqa: E402
from longrun.core import settings  # noqa: E402

# The compaction overlay is a module constant off REPO_ROOT: repoint it at the
# scratch dir for this run (config/compaction.local.yaml is gitignored, but the
# test must not depend on — or pollute — the operator's live overlay).
compaction_config._LOCAL_PATH = os.path.join(TMP, "compaction.local.yaml")

# --- A. routing: a WebUI-shaped save never dirties the tracked base ---------
routing.load_config(reload=True)
base_before = _read(os.environ["LONGRUN_ROUTING_CFG"])
res = settings.update({"file": "routing.yaml", "values": {
    "roles.chat.pattern": "e4fec-probe",
    "allowed_models": ["openrouter:probe/model"],
    "default_fallbacks": [],
    "quota_cooldown": True,
}})
check("routing settings.update ok", res.get("ok") is True, str(res)[:200])
check("routing base file untouched",
      _read(os.environ["LONGRUN_ROUTING_CFG"]) == base_before)
check("routing overlay written",
      os.path.isfile(os.environ["LONGRUN_ROUTING_OVERLAY"]))
eff = settings.effective("routing.yaml")
check("routing effective carries the pattern",
      ((eff.get("roles") or {}).get("chat") or {}).get("pattern") == "e4fec-probe")
check("routing effective carries the cost lock",
      eff.get("allowed_models") == ["openrouter:probe/model"])

# --- B. restart stand-in: drop every cache, read again -----------------------
routing._cache = None
if hasattr(subagent.load_cfg, "_cache"):
    delattr(subagent.load_cfg, "_cache")
compaction_config.reset_cache()
eff2 = settings.effective("routing.yaml")
check("routing values survive a restart",
      ((eff2.get("roles") or {}).get("chat") or {}).get("pattern") == "e4fec-probe"
      and eff2.get("allowed_models") == ["openrouter:probe/model"])

# --- C. subagents: same contract ---------------------------------------------
sub_base_before = _read(os.environ["LONGRUN_SUBAGENTS_CFG"])
cfg = dict(subagent.load_cfg(reload=True))
cfg["max_parallel"] = 13
cfg["roles"] = dict(cfg.get("roles") or {})
cfg["roles"]["e4fec"] = "probe brief"
subagent.save_cfg(cfg)
check("subagents base file untouched",
      _read(os.environ["LONGRUN_SUBAGENTS_CFG"]) == sub_base_before)
check("subagents overlay written",
      os.path.isfile(os.environ["LONGRUN_SUBAGENTS_OVERLAY"]))
if hasattr(subagent.load_cfg, "_cache"):
    delattr(subagent.load_cfg, "_cache")
cfg2 = subagent.load_cfg()
check("subagents values survive a restart",
      cfg2.get("max_parallel") == 13
      and (cfg2.get("roles") or {}).get("e4fec") == "probe brief")

# --- D. compaction: overflow_note rides along (was silently dropped) ---------
cres = settings.update({"file": "compaction.yaml", "values": {
    "trigger_pct": 71, "target_pct": 32, "keep_recent": 5,
    "overflow_note": False,
    "summarizer.mode": "llm",
    "summarizer.input_max_chars": 40000,
    "summarizer.output_max_chars": 6000,
    "summarizer.max_parts": 24,
    "summarizer.instruction": "e4fec probe instruction",
}})
check("compaction settings.update ok", cres.get("ok") is True, str(cres)[:200])
compaction_config.reset_cache()
ceff = settings.effective("compaction.yaml")
check("compaction overflow_note persisted", ceff.get("overflow_note") is False,
      "got %r" % (ceff.get("overflow_note"),))
check("compaction trigger persisted", ceff.get("trigger_pct") == 71)

# --- E. the overlays are gitignored state, never tracked files ---------------
tracked = _sp.run(["git", "ls-files", "config", "data"], cwd=REPO,
                  capture_output=True, text=True).stdout.split()
check("routing overlay not tracked",
      os.path.relpath(os.environ["LONGRUN_ROUTING_OVERLAY"], REPO) not in tracked
      and DATA != os.path.join(REPO, "data"))
check("the saves dirtied no tracked file",
      _dirty() == DIRTY_BEFORE, _dirty()[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
