#!/usr/bin/env python3
# PIN-LANE: quarantine (enumeration-ratchet) — config-leaf coverage: every new config leaf reddens it until registered in the settings metadata (run 2027-01-01_030636Z)
"""d41e6865221b — every config knob is settable from the WebUI, and a save survives
a reload/restart (the "1:1" contract).

WHY: the operator asked for 1:1 — "all config files and all parameters selectable
by webui, synced real time, survive restart and reload". Measured 2026-12-12:
  * `market.yaml` (7 knobs) and `market_taxonomy.yaml` had NO form at all;
  * `tools.yaml ▸ shell/limits/loop_detection/evo/llm/telegram` were labelled
    "raw YAML only" in `settings.DEDICATED`.
Both are forms now (Settings ▸ Harness / Tools / Sandbox / Channels), and the
readers merge a gitignored overlay so the value is live and persistent.

Pinned here:
  A  COVERAGE  every leaf of every shipped `config/*.yaml` is a form field, a
     documented dedicated-panel control, or a documented server-side value whose
     reader names it — no silent fourth category;
  B  PERSIST   a WebUI save of the NEW files (market, taxonomy, tools blocks) lands
     in a gitignored overlay, the SHIPPED base is byte-identical, and the reader
     returns the new value after a cache reset (the restart stand-in);
  C  IGNORE    the three overlay files are covered by `.gitignore`.

Deterministic: all writable paths are scratch; the shipped config/ is only READ.
Run: python3 tests/acceptance/d41e6865221b_every_config_knob_is_webui_settable_and_survives_restart.py
"""
import hashlib
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-1to1-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import settings  # noqa: E402
from longrun.core import market, market_taxonomy  # noqa: E402
from longrun.tools import registry  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover — PyYAML is a dependency
    yaml = None

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _leaves(doc, pre=""):
    out = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            out += _leaves(v, "%s%s." % (pre, k))
    else:
        out.append(pre[:-1])
    return out


# ---- A: coverage, no silent gap ----------------------------------------------
# A value that is genuinely server-side must say where it is documented AND that
# the module reading it names the leaf (same rule as f523e771060d).
SERVER_ONLY = {
    "market.yaml": {"doc": "config/market.yaml",
                    "anchor": "# How many `featured: true` items",
                    "reader": "src/longrun/core/market.py"},
    # 2026-12-19 (spec points 4/3): file-only configs, one writer = the file.
    "docs.yaml": {"doc": "config/docs.yaml",
                  "anchor": "# Documentation freshness",
                  "reader": "scripts/arch_staleness.py"},
    "preship.yaml": {"doc": "config/preship.yaml",
                     "anchor": "# Pre-ship gate config",
                     "reader": "scripts/preship_gate.py"},
}
WRAP = {"compaction.yaml": "compaction.", "jobs.yaml": "jobs."}
missing, walked = [], 0
for name in sorted(os.listdir(os.path.join(REPO, "config"))):
    if not name.endswith((".yaml", ".yml")) or ".local." in name:
        continue
    with open(os.path.join(REPO, "config", name), encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    lv = _leaves(doc)
    wrap = WRAP.get(name)
    if wrap:
        lv = [x[len(wrap):] if x.startswith(wrap) else x for x in lv]
    known = {fld["path"] for s in settings.sections() if s["file"] == name
             for fld in s["fields"]}
    ded = list((settings.DEDICATED.get(name) or {}).keys())
    for leaf in lv:
        walked += 1
        if leaf in known:
            continue
        if any(leaf == d or leaf.startswith(d + ".") or d == "*" for d in ded):
            continue
        so = SERVER_ONLY.get(name)
        if so:
            with open(os.path.join(REPO, so["doc"]), encoding="utf-8") as f:
                _doc = f.read()
            with open(os.path.join(REPO, so["reader"]), encoding="utf-8") as f:
                _reader = f.read()
            if so["anchor"] in _doc and leaf.split(".")[0] in _reader:
                continue
        missing.append("%s:%s" % (name, leaf))
check("A1 every config leaf is settable from the WebUI or documented", not missing, missing)
check("A2 the audit really walked the store", walked >= 500, walked)

# ---- B: persist a save of each NEW family, base untouched --------------------
CFG = os.path.join(TMP, "config")
os.makedirs(CFG, exist_ok=True)
MARKET_BASE = os.path.join(CFG, "market.yaml")
TAX_BASE = os.path.join(CFG, "market_taxonomy.yaml")
MARKET_LOCAL = os.path.join(CFG, "market.local.yaml")
TAX_LOCAL = os.path.join(CFG, "market_taxonomy.local.yaml")
with open(MARKET_BASE, "w", encoding="utf-8") as f:
    f.write("allow_hosts:\n  - old.example\ncache_ttl: 3600\nfeatured_limit: 6\n")
with open(TAX_BASE, "w", encoding="utf-8") as f:
    f.write("fallback: Other\nareas:\n  - name: Tools\n    keywords: [tool, cli]\n")
market.CONFIG_PATH, market.CONFIG_LOCAL_PATH = MARKET_BASE, MARKET_LOCAL
market_taxonomy.TAXONOMY_PATH = TAX_BASE
market_taxonomy.TAXONOMY_LOCAL_PATH = TAX_LOCAL
settings.MARKET_OVERLAY, settings.TAXONOMY_OVERLAY = MARKET_LOCAL, TAX_LOCAL
_market_sha, _tax_sha = _sha(MARKET_BASE), _sha(TAX_BASE)

res = settings.update({"file": "market.yaml",
                       "values": {"featured_limit": 9,
                                  "allow_hosts": ["new.example"],
                                  "cache_ttl": 120}})
check("B1 a marketplace save is accepted", res.get("ok"), res)

# "restart": drop every cache the reader keeps, then read again.
market.reload()
cfg = market.config()
check("B2 the value survives a cache reset (restart stand-in)",
      cfg["featured_limit"] == 9 and cfg["cache_ttl"] == 120
      and cfg["allow_hosts"] == ["new.example"], market.config_view())
check("B3 the SHIPPED marketplace file is byte-identical", _sha(MARKET_BASE) == _market_sha)
check("B4 the save landed in the gitignored overlay", os.path.isfile(MARKET_LOCAL))

res = settings.update({"file": "market_taxonomy.yaml",
                       "values": {"fallback": "Misc",
                                  "areas": [{"name": "Tools", "keywords": ["tool", "cli"]},
                                            {"name": "Data", "keywords": ["sql"]}]}})
check("B5 a taxonomy save is accepted", res.get("ok"), res)
market_taxonomy.reload()
check("B6 the taxonomy survives a cache reset and classifies with the new area",
      market_taxonomy.fallback() == "Misc"
      and market_taxonomy.areas() == ["Tools", "Data"]
      and market_taxonomy.classify("a sql query") == "Data",
      (market_taxonomy.fallback(), market_taxonomy.areas()))
check("B7 the SHIPPED taxonomy file is byte-identical", _sha(TAX_BASE) == _tax_sha)

# tools.yaml: one leaf per formerly raw-only block.
TOOLS_OVERLAY = os.path.join(TMP, "tools.overlay.yaml")
registry.OVERLAY_YAML = TOOLS_OVERLAY
registry.OVERLAY_JSON = os.path.join(TMP, "tools.overlay.json")
_tools_sha = _sha(os.path.join(REPO, "config", "tools.yaml"))
res = settings.update({"file": "tools.yaml",
                       "values": {"shell.max_shells": 3,
                                  "loop_detection.warn": 7,
                                  "llm.native_tools_max": 5,
                                  "evo.base_branch": "Experimental-Refactor",
                                  "telegram.models_page_size": 4,
                                  "limits.router_retries": 2}})
check("B8 a tools.yaml save of formerly raw-only blocks is accepted", res.get("ok"), res)
registry._cfg = None
registry.load_config(reload=True)
live = {
    "shell.max_shells": registry.section_config("shell", {}).get("max_shells"),
    "loop_detection.warn": registry.section_config("loop_detection", {}).get("warn"),
    "llm.native_tools_max": registry.section_config("llm", {}).get("native_tools_max"),
    "evo.base_branch": registry.section_config("evo", {}).get("base_branch"),
    "telegram.models_page_size": registry.section_config("telegram", {}).get(
        "models_page_size"),
    "limits.router_retries": registry.section_config("limits", {}).get("router_retries"),
}
check("B9 every saved tools.yaml value survives a reload",
      live == {"shell.max_shells": 3, "loop_detection.warn": 7,
               "llm.native_tools_max": 5,
               "evo.base_branch": "Experimental-Refactor",
               "telegram.models_page_size": 4,
               "limits.router_retries": 2}, live)
check("B10 the SHIPPED tools.yaml is byte-identical after the save",
      _sha(os.path.join(REPO, "config", "tools.yaml")) == _tools_sha)

# ---- C: the overlays never become tracked files ----------------------------
with open(os.path.join(REPO, ".gitignore"), encoding="utf-8") as f:
    _ignore = f.read()
check("C1 every WebUI overlay is gitignored",
      all(n in _ignore for n in ("config/editor_context.local.yaml",
                                 "config/market.local.yaml",
                                 "config/market_taxonomy.local.yaml")),
      [n for n in ("config/editor_context.local.yaml", "config/market.local.yaml",
                   "config/market_taxonomy.local.yaml") if n not in _ignore])

shutil.rmtree(TMP, ignore_errors=True)
print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
