#!/usr/bin/env python3
"""6f117c599d27 batch pre-validation pin (autodebug 20261231-2029)."""
import os,sys,inspect
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","..","src"))
fails=[]
def check(n,c):
 print(("PASS " if c else "FAIL ")+n)
 if not c: fails.append(n)
from longrun.agent import agent as A
src=inspect.getsource(A._apply_chat_batch)
check("A refusal before split", "Batch REFUSED" in src and src.index("Batch REFUSED") < src.index("_split_batch_items(_raw_items)"))
check("B names index and shape", "item %d" in src and "outside `calls`" in src)
check("C todo.update is harness action", "todo.update" in A.HARNESS_ACTION_NAMES)
class FakeReg:
 def tool_names(self): return ["fs.read"]
class FakeAV:
 registry=FakeReg()
try:
 out=A._apply_chat_batch({"id":"pin2"},{"action":"batch","calls":[{"action":"todo.update","steps":[]}]},lambda *a,**k: None,FakeAV())
 check("D functional refusal", isinstance(out,str) and "REFUSED" in out and "item 0" in out)
except Exception as e:
 check("D functional refusal exc %s"%e, False)
print("FAILURES %s"%fails if fails else "4/4 PASS")
sys.exit(1 if fails else 0)
