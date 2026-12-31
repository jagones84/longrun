#!/usr/bin/env python3
"""arch_diagram_check v2 — 1:1 completeness gate for the BASE-LINEAGE diagram.

Ground truth = AST import scan of src/longrun at HEAD. The diagram is the
base-lineage Archify page (many-to-many block->subsystem map, layout/style
preserved from 2026-11-30). Coverage contract:
  1. every src/longrun module named in the detail of a block that maps to
     its subsystem (PRIMARY coverage; secondary blocks optional);
  2. every cross-subsystem import edge (s,d) has SOME diagram connection
     whose from-block maps to s and to-block maps to d (block-level edges
     are the diagram's representation of code edges);
  3. every block maps to a real subsystem dir/file (no stale blocks).
Exit 0 = 1:1; exit 1 = gaps printed.

`--refresh` recomputes every PRIMARY block's `detail` module list from the tree
before checking: that list is DERIVED data, and writing it by hand is how it went
24 modules stale. It never invents a missing edge — a block-level edge needs a
route the machine cannot guess, so an undrawn edge stays a reported gap.
Usage: python3 scripts/arch_diagram_check.py [repo-root] [--refresh]
"""
import ast, json, os, sys
from collections import defaultdict

REPO = sys.argv[1] if len(sys.argv) > 1 else "."
CAND = os.path.join(REPO, ".agent/docs/diagrams/longrun-architecture.candidate.json")

# ---- ground truth ----
root = os.path.join(REPO, "src", "longrun")
mods = {}; files = []
for dp, _, fns in os.walk(root):
    for fn in fns:
        if fn.endswith(".py") and fn != "__init__.py":
            p = os.path.join(dp, fn)
            files.append(os.path.relpath(p, REPO))
            mods[os.path.relpath(p[:-3], root).replace(os.sep, ".")] = set()

def resolve(name):
    if not name.startswith("longrun."):
        return None
    cand = name[len("longrun."):]
    while cand:
        if cand in mods:
            return cand
        cand = cand.rsplit(".", 1)[0] if "." in cand else ""
    return None

for rel in files:
    mp = os.path.relpath(os.path.join(REPO, rel)[:-3], root).replace(os.sep, ".")
    tree = ast.parse(open(os.path.join(REPO, rel)).read())
    for node in ast.walk(tree):
        tgts = []
        if isinstance(node, ast.Import):
            tgts = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.module:
                tgts.append(mp.rsplit(".", node.level)[0] + "." + node.module)
            elif node.module:
                tgts.append(node.module)
        for t in tgts:
            r = resolve(t)
            if r:
                mods[mp].add(r)

bysub = defaultdict(list)
for f in files:
    bysub[f.split(os.sep)[2]].append(f.replace("src/longrun/", "").replace(".py", ""))

# ---- block map (the base diagram's own mapping, committed with the diagram) ----
BLOCKMAP = {
 "agentloop":["agent","core"],"clients":["core"],"control":["plan"],"documents":["plan"],
 "evolve":["evolve","plan","util"],"gateway":["core"],"gen":["gen"],"harness":["harness"],
 "hooks":["tools"],"integrations":["integrations"],"knowledge":["memory","model"],
 "market":["core"],"matrix":["core","tools"],"mcp":["interop"],"observe":["model","util"],
 "orbit":["orbit"],"orchestrate":["orchestrate"],"prompt":["core","model"],
 "registries":[],"registry":["tools"],"research":["research"],"router":["model"],
 "sandbox":["tools"],"sourcecontrol":["core"],"store":["memory","plan"],
 "telegram":["core"],"tools":["tools"],"workspace":["memory","util"],"watchdog":["watchdog.py"]}

PRIMARY = {"agent":"agentloop","core":"gateway","plan":"control","util":"observe",
 "memory":"knowledge","model":"router","tools":"tools","harness":"harness",
 "orchestrate":"orchestrate","orbit":"orbit","research":"research","gen":"gen",
 "interop":"mcp","integrations":"integrations","evolve":"evolve","watchdog.py":"watchdog"}

# ---- refresh (--refresh): rewrite the spec's per-block module lists from the tree
# `detail` is a FREE-TEXT field (archify schema >= 3.4.0); the module list inside
# it is DERIVED data, and writing it by hand is how it went 24 modules stale.
# This mode rewrites every list from the tree. It deliberately does NOT invent a
# connection for a missing code edge: a block-level edge needs a route the
# machine cannot guess (archify rejects one that crosses a block), so an
# undrawn edge is REPORTED here and the check below stays red until it is drawn.
if "--refresh" in sys.argv:
    spec = json.load(open(CAND))
    by_id = {c["id"]: c for c in spec.get("components", [])}
    changed = []
    for bid, subs in sorted(BLOCKMAP.items()):
        comp = by_id.get(bid)
        if comp is None or not subs:
            continue
        # A single-FILE subsystem (watchdog) is named by its path, not by a
        # module list: `bysub` keys it under the bare stem.
        detail = " | ".join(
            "Modules \u2014 %s (%d): %s" % (s, len(bysub.get(s, [])),
                                         (s if s.endswith(".py")
                                          else ", ".join(sorted(bysub.get(s, [])))))
            for s in subs)
        if comp.get("detail") != detail:
            comp["detail"] = detail
            changed.append(bid)
    json.dump(spec, open(CAND, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("arch_diagram_check: refreshed %d block detail list(s) from the tree%s"
          % (len(changed), (": " + ", ".join(changed)) if changed else ""))
    sys.exit(0)

d = json.load(open(CAND))
comps = {c["id"]: c for c in d["components"]}
fail = []

# 1. module coverage via PRIMARY blocks
for sub, ml in sorted(bysub.items()):
    bid = PRIMARY.get(sub)
    if bid is None:
        fail.append("subsystem %s has no PRIMARY block" % sub)
        continue
    c = comps.get(bid)
    if c is None:
        fail.append("missing block %s for subsystem %s" % (bid, sub))
        continue
    det = c.get("detail", "")
    for name in ml:
        if name not in det:
            fail.append("module %s missing from block %s" % (name, bid))

# 2. edge coverage: every code edge has a block-level connection
sub_of = {}
for m in mods:
    parts = m.split(".")
    if len(parts) >= 2:
        sub_of[m] = parts[0]
code_edges = set()
for m, deps in mods.items():
    if m not in sub_of:
        continue
    s = sub_of[m]
    for dep in deps:
        if dep in sub_of and sub_of[dep] != s:
            code_edges.add((s, sub_of[dep]))
# invert: block -> subsystems it represents
sub2blocks = defaultdict(list)
for bid, subs in BLOCKMAP.items():
    for s in subs:
        sub2blocks[s].append(bid)
diag_edges = [(c["from"], c["to"]) for c in d["connections"]]
for (s, ds) in sorted(code_edges):
    ok = any(s in BLOCKMAP.get(f, []) and ds in BLOCKMAP.get(t, [])
             for f, t in diag_edges)
    if not ok:
        fail.append("missing dependency edge %s -> %s (no connection maps it)" % (s, ds))

# 3. stale blocks
EXTERNAL = {"clients", "workspace"}
for bid in comps:
    if bid in EXTERNAL:
        continue
    subs = BLOCKMAP.get(bid)
    if subs is None:
        fail.append("block %s not in BLOCKMAP" % bid)
        continue
    for s in subs:
        target = os.path.join(REPO, "src", "longrun", s)
        if not os.path.isdir(target) and not os.path.isfile(target):
            fail.append("stale block %s: no src/longrun/%s" % (bid, s))

if fail:
    print("arch_diagram_check: FAIL (%d gaps)" % len(fail))
    for f in fail[:40]:
        print("  -", f)
    sys.exit(1)
print("arch_diagram_check: OK — %d modules, %d blocks, %d code edges, %d connections — 1:1 via block map"
      % (len(files), len(comps), len(code_edges), len(diag_edges)))
