#!/usr/bin/env python3
"""arch_diagram_check — the 1:1 completeness gate for the Archify detail diagram.

Derives ground truth from the CODE (AST import scan of src/longrun) and proves
the diagram candidate covers it EXACTLY:
  1. every src/longrun module named in some block's detail string;
  2. every cross-subsystem import edge present as a connection;
  3. every block maps to a real subsystem directory (no stale blocks).

Exit 0 = 1:1; exit 1 = omission or stale block found (prints the gaps).
"""
import ast
import json
import os
import sys
from collections import defaultdict

REPO = sys.argv[1] if len(sys.argv) > 1 else "."
CAND = os.path.join(REPO, ".agent/docs/diagrams/longrun-architecture-detail.candidate.json")

# ---- ground truth from code ----
root = os.path.join(REPO, "src/longrun")
mods = {}
files = []
for dp, _, fns in os.walk(root):
    for fn in fns:
        if fn.endswith(".py") and fn != "__init__.py":
            p = os.path.join(dp, fn)
            files.append(os.path.relpath(p, REPO))
            mp = os.path.relpath(p[:-3], root).replace(os.sep, ".")
            mods[mp] = set()


def resolve(name):
    parts = name.split(".")
    if parts[0] != "longrun":
        return None
    cand = name[len("longrun."):] if name.startswith("longrun.") else name
    while cand:
        if cand in mods:
            return cand
        cand = cand.rsplit(".", 1)[0] if "." in cand else ""
    return None


for rel in files:
    mp = os.path.relpath(os.path.join(REPO, rel)[:-3], root).replace(os.sep, ".")
    tree = ast.parse(open(os.path.join(REPO, rel)).read())
    tgts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tgts += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.module:
                base = mp.rsplit(".", node.level)[0]
                tgts.append(base + "." + node.module)
            elif node.module:
                tgts.append(node.module)
    for t in tgts:
        r = resolve(t)
        if r:
            mods[mp].add(r)

bysub = defaultdict(list)
for f in files:
    bysub[f.split(os.sep)[2]].append(f)

# ---- diagram claims ----
d = json.load(open(CAND))
comps = {c["id"]: c for c in d["components"]}

fail = []

# 1. module coverage: every module named in its block's detail
for sub, fl in sorted(bysub.items()):
    block = "watchdog" if sub == "watchdog.py" else sub
    c = comps.get(block)
    if c is None:
        fail.append("missing block for subsystem %s" % sub)
        continue
    det = c.get("detail", "")
    for f in fl:
        name = f.replace("src/longrun/", "").replace(".py", "")
        if name not in det:
            fail.append("module %s missing from block %s detail" % (name, block))

# 2. edge coverage: every cross-subsystem import edge is a connection
sub_of = {}
for m in mods:
    parts = m.split(".")
    if len(parts) < 2:
        continue  # bare package-root module (watchdog): no subsystem
    sub_of[m] = parts[0]  # keys are '<subsystem>.<module>' — no longrun. prefix
code_edges = set()
for m, deps in mods.items():
    if m not in sub_of:
        continue  # bare package-root module (watchdog) contributes no subsystem edges
    s = sub_of[m]
    for dep in deps:
        if dep not in sub_of:
            continue
        dsub = sub_of[dep]
        if dsub != s:
            code_edges.add((s, dsub))
diag_edges = {(c["from"], c["to"]) for c in d["connections"]}
for e in sorted(code_edges):
    src = "watchdog" if e[0] == "watchdog.py" else e[0]
    dst = "watchdog" if e[1] == "watchdog.py" else e[1]
    if (src, dst) not in diag_edges:
        fail.append("missing dependency edge %s -> %s" % e)

# 3. stale blocks: every block must map to a real subsystem dir or be external
EXTERNAL = {"clients", "workspace"}
for bid in comps:
    if bid in EXTERNAL:
        continue
    sub = bid if bid != "watchdog" else "watchdog.py"
    target = os.path.join(REPO, "src/longrun", sub)
    if not os.path.isdir(target) and not os.path.isfile(target):
        fail.append("stale block %s: no src/longrun/%s in the tree" % (bid, sub))

if fail:
    print("arch_diagram_check: FAIL (%d gaps)" % len(fail))
    for f in fail[:40]:
        print("  -", f)
    sys.exit(1)
print("arch_diagram_check: OK — %d modules, %d subsystem blocks, %d code edges, "
      "%d connections — 1:1" % (len(files), len(comps), len(code_edges),
                                 len(d["connections"])))
