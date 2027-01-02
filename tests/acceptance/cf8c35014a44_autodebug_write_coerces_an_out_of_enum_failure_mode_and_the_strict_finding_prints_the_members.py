#!/usr/bin/env python3
"""cf8c35014a44 failure_mode enum pin (autodebug 20270101-0122)."""
import os,sys,tempfile,pathlib
_TMPHOME=tempfile.mkdtemp(prefix="lr-cf8c-")
os.environ["LONGRUN_DATA_HOME"]=_TMPHOME
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","..","src"))
fails=[]
def check(n,c):
 print(("PASS " if c else "FAIL ")+n)
 if not c: fails.append(n)
from longrun.harness.checks import autodebug_register as R
from longrun.util import paths as P
from longrun.agent import agent as A
check("A other in enum", "other" in R.FAILURE_MODES)
root=pathlib.Path(os.path.join(os.path.dirname(os.path.abspath(__file__)),"..",".."))
forge_src=(root/"src/longrun/core/forge.py").read_text()
check("B strict prints members", "use one of:" in forge_src and "FAILURE_MODES" in forge_src)
reg_src=pathlib.Path(R.__file__).read_text()
check("C register finding prints members", "must be one of:" in reg_src)
with tempfile.TemporaryDirectory() as d:
 orig=P.HOME_DIR; P.HOME_DIR=pathlib.Path(d)
 try:
  A._register_autodebug_crossing("pin3","pin3-bogus-mode",1,"h","s","e","i","c","f","ctx",failure_mode="silent-empty-state")
  files=list((pathlib.Path(d)/"autodebug").glob("*.md"))
  txt=files[0].read_text() if files else ""
  check("D coerced to other", "failure_mode: other" in txt)
  check("E bogus not stored", "silent-empty-state" not in txt)
 finally:
  P.HOME_DIR=orig
print("FAILURES %s"%fails if fails else "5/5 PASS")
sys.exit(1 if fails else 0)
