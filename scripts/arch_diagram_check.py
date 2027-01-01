#!/usr/bin/env python3
"""arch_diagram_check v2 — 1:1 completeness gate for the BASE-LINEAGE diagram.

Ground truth = AST import scan of src/longrun at HEAD. The diagram is the
base-lineage Archify page (many-to-many block->subsystem map, layout/style
preserved from 2026-11-30). Coverage contract:
  1. every subsystem has a PRIMARY block in the spec, AND the module list of
     that block's subsystem is complete in the GENERATED INVENTORY
     (`docs/ARCHITECTURE.md` §Complete module inventory, written by
     `scripts/arch_inventory.py`) — NOT in a `detail` field of the spec.
     MEASURED 2026-12-31: archify PAINTS a component's `detail` string into the
     page as one numbered 13px line per block (28 lines, ~3.9k chars of raw
     module paths on the shipped SVG, 35 lines / 5.1k with the 2026-12-31
     spec). A module list painted into the diagram is the defect; the inventory
     is its one honest home. A spec that carries `detail` FAILS here.
  2. every cross-subsystem import edge (s,d) has SOME diagram connection
     whose from-block maps to s and to-block maps to d (block-level edges
     are the diagram's representation of code edges);
  3. every block maps to a real subsystem dir/file (no stale blocks).
Exit 0 = 1:1; exit 1 = gaps printed.

`--refresh` STRIPS every component `detail` from the spec: archify paints that
string into the page, and the module list's honest home is the generated
inventory (`docs/ARCHITECTURE.md` §Complete module inventory). It never invents
a missing edge — a block-level edge needs a route the machine cannot guess, so
an undrawn edge stays a reported gap.
Usage: python3 scripts/arch_diagram_check.py [repo-root] [--refresh]
"""
import ast, json, os, re, sys
from collections import defaultdict

REPO = sys.argv[1] if len(sys.argv) > 1 else "."
# 2027-01-01 (autodebug 20270101-1540): the spec SHIPS under docs/diagrams/.
# It used to live in the gitignored `.agent/`, so pin a0703591b92c was red on
# every clean checkout and died with FileNotFoundError in any worktree — a gate
# that cannot run from a clone is not a gate.
CAND = os.path.join(REPO, "docs/diagrams/longrun-architecture.candidate.json")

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
# ---- strip (--refresh): drop every component `detail` from the spec
# MEASURED 2026-12-31: archify PAINTS `detail` into the page as one numbered
# 13px line per block — 28 painted lines / 3926 chars on the shipped SVG (35 /
# 5091 with the 2026-12-31 spec). The module list's honest home is the
# generated inventory in `docs/ARCHITECTURE.md`, so the spec must not carry it.
# This mode removes the field (never invents a connection: a block-level edge
# needs a route the machine cannot guess, so an undrawn edge stays a gap).
if "--refresh" in sys.argv:
    spec = json.load(open(CAND))
    stripped = []
    for comp in spec.get("components", []):
        if "detail" in comp:
            comp.pop("detail")
            stripped.append(comp["id"])
    json.dump(spec, open(CAND, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("arch_diagram_check: stripped `detail` from %d component(s)%s"
          % (len(stripped), (": " + ", ".join(stripped)) if stripped else ""))
    sys.exit(0)

d = json.load(open(CAND))
comps = {c["id"]: c for c in d["components"]}
fail = []

#: The generated inventory: the ONE home of the module list (never the spec).
_INV = os.path.join(REPO, "docs", "ARCHITECTURE.md")
inv_text = open(_INV, encoding="utf-8").read() if os.path.exists(_INV) else ""
if not inv_text:
    fail.append("the generated inventory %s is unreadable" % _INV)
inventory = set()
for _m in re.findall(r"`(src/longrun/[A-Za-z0-9_./]+\.py)`", inv_text):
    inventory.add(_m[len("src/longrun/"):-3])
if len(inventory) < 50:
    fail.append("the generated inventory names only %d module(s) — not usable as "
                "the coverage contract" % len(inventory))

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
    if "detail" in c:
        fail.append("block %s carries a `detail` field — archify PAINTS it into the "
                    "page; the module list belongs to the inventory" % bid)
    for name in ml:
        if name not in inventory:
            fail.append("module %s missing from the generated inventory" % name)

# 1b. `detail` is forbidden on EVERY block, not only a PRIMARY one: archify paints
# it into the page whoever the block is (measured with `clients` — a non-primary
# block carrying `detail` used to pass this gate).
for _bid, _c in comps.items():
    if "detail" in _c:
        fail.append("block %s carries a `detail` field — archify PAINTS it into the "
                    "page; the module list belongs to the inventory" % _bid)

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
