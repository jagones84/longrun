#!/usr/bin/env python3
"""27ad9b4700d3 abandon/check.sh/vision pin (autodebug 20261231-1822, 20270101-0055, vision x5)."""
import os,sys,pathlib
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","..","src"))
fails=[]
def check(n,c):
 print(("PASS " if c else "FAIL ")+n)
 if not c: fails.append(n)
root=pathlib.Path(os.path.join(os.path.dirname(os.path.abspath(__file__)),"..",".."))
evo=(root/"src/longrun/core/evolution.py").read_text()
check("A abandon refuses before -D", "abandon refused" in evo and evo.index("abandon refused") < evo.index('"branch", "-D"'))
check("B rev-list count guard", "rev-list" in evo and "--count" in evo)
sh=(root/"scripts/check.sh").read_text()
check("C check.sh restores docs", "clean paths restored" in sh and "git checkout --" in sh and "pre-existing local edits" in sh)
# 2027-01-01 janitor (autodebug 20270101-0521): this pin used to read the SHIPPED
# example `config/routing.yaml` with yaml.safe_load. That file is INERT once a
# live `config/routing.local.yaml` exists (routing.load_config: DEFAULT_CONFIG <- the
# local file, the example is read ONLY on a fresh install), so the pin stayed green
# while the RUNNING config had no `vision` role at all and every image attachment
# fell through to 'no vision surrogate configured'. It also hardcoded one vendor
# string. Ask the RESOLVER instead: skill="the effective config carries a vision role".
sys.path.insert(0, os.path.join(str(root), "src"))
from longrun.model import routing as _routing
_eff = _routing.load_config()
_vis = (((_eff.get("roles") or {}).get("vision")) or {}).get("model") or ""
check("D the EFFECTIVE routing config carries a vision role pin", bool(_vis))
check("E the resolver answers a vision model ref", bool(_routing.vision_model()))
print("FAILURES %s"%fails if fails else "5/5 PASS")
sys.exit(1 if fails else 0)
