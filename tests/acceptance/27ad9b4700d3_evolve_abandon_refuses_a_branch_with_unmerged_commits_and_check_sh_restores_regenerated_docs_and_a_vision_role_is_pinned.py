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
import yaml
cfg=yaml.safe_load((root/"config/routing.yaml").read_text())
vis=(cfg.get("roles") or {}).get("vision") or {}
check("D vision role pinned", bool(vis.get("model")))
check("E vision model gemini", "gemini" in str(vis.get("model","")))
print("FAILURES %s"%fails if fails else "5/5 PASS")
sys.exit(1 if fails else 0)
