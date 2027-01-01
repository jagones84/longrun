#!/usr/bin/env python3
"""5ef1d8c394d2 visual_gate union verdict pin (autodebug 20260101-0015)."""
import os,sys,tempfile,time
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","..","src"))
from longrun.harness import visual_gate as VG
fails=[]
def check(n,c):
 print(("PASS " if c else "FAIL ")+n)
 if not c: fails.append(n)
now=time.time()
with tempfile.TemporaryDirectory() as d:
 VG.record(["docs/a.html"],"v",data_dir=d,ts=now); VG.record(["docs/b.svg"],"v",data_dir=d,ts=now)
 ok,why=VG.verdict(["docs/a.html","docs/b.svg"],data_dir=d,now=now); check("A union covers",ok)
with tempfile.TemporaryDirectory() as d:
 VG.record(["docs/a.html"],"",data_dir=d,ts=now); VG.record(["docs/b.svg"],"",data_dir=d,ts=now)
 ok,why=VG.verdict(["docs/a.html","docs/b.svg"],data_dir=d,now=now); check("B viewerless refused",not ok)
with tempfile.TemporaryDirectory() as d:
 VG.record(["docs/a.html"],"v",data_dir=d,ts=now-7200); VG.record(["docs/b.svg"],"v",data_dir=d,ts=now)
 ok,why=VG.verdict(["docs/a.html","docs/b.svg"],data_dir=d,now=now); check("C expired excluded",not ok)
print("FAILURES %s"%fails if fails else "3/3 PASS")
sys.exit(1 if fails else 0)
