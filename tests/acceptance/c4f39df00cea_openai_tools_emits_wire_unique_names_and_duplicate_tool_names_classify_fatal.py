#!/usr/bin/env python3
"""c4f39df00cea — openai_tools emits wire-unique names and duplicate tool names classify fatal

WHY: session 93f524b5cafe / job J172 died on a provider rejection
"Tool names must be unique", then stuck retrying the identical envelope.
Two defects: openai_tools() deduped on catalogue spelling but the provider keys
on the WIRE spelling (a.b -> a__b collides with an MCP a__b), and
classify_retry() did not recognise the rejection, so the job loop retried it.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.tools import registry as reg
from longrun.model import rllm

# G1: no duplicate wire names in the real catalogue payload.
tools = reg.openai_tools()
wires = [t.get("function", {}).get("name", "") for t in tools]
check("G1 openai_tools() emits unique wire names",
      len(wires) == len(set(wires)), "dupes=%d/%d" % (len(wires) - len(set(wires)), len(wires)))

# G2: forced collision — a native-style dotted name and an MCP-style
# double-underscore name mapping to the same wire: only the first is sent.
seen = set()
order = ["myprobe.search", "myprobe__search", "myprobe.other"]
out_wires = []
for n in order:
    w = reg._wire_tool_name(n)
    if w in seen:
        continue
    seen.add(w)
    out_wires.append(w)
check("G2 wire-level dedupe keeps first, drops the colliding twin",
      out_wires == ["myprobe__search", "myprobe__other"], repr(out_wires))

# G3: first-wins is priority order — replicate the loop guard on a synthetic pair.
_real_openai_tools = reg.openai_tools
try:
    real_catalog = reg.catalog

    def fake_catalog():
        rows = real_catalog()
        rows = [r for r in rows if r.get("name") not in ("fs.read",)]
        rows.append({"name": "fs__read", "origin": "mcp", "enabled": True,
                     "approval": "auto", "auto_approve": False, "deny": [],
                     "always_ask": [], "allow_hosts": [], "roots": [],
                     "description": "fake twin of fs.read",
                     "inputSchema": {"type": "object", "properties": {}, "required": []}})
        rows.append({"name": "fs.read", "origin": "nucleous", "enabled": True,
                     "approval": "auto", "auto_approve": False, "deny": [],
                     "always_ask": [], "allow_hosts": [], "roots": [],
                     "description": "real fs.read",
                     "inputSchema": {"type": "object", "properties": {}, "required": []}})
        return rows

    reg.catalog = fake_catalog
    got = reg.openai_tools(names=["fs.read", "fs__read"])
    got_wires = [t.get("function", {}).get("name") for t in got]
    check("G3 colliding twin is dropped from a real openai_tools() call",
          got_wires.count("fs__read") == 1, repr(got_wires))
finally:
    reg.catalog = real_catalog

# G4: the provider rejection classifies FATAL (never retried as-is).
r = rllm.classify_retry(Exception("Tool names must be unique"))
check("G4 'Tool names must be unique' is fatal with 0 retries",
      r.get("disposition") == "fatal" and r.get("retries") == 0, repr(r))

# G5: duplicate-tool variant is fatal too.
r = rllm.classify_retry(Exception("400 duplicate tool names: fs__read"))
check("G5 duplicate tool names message is fatal",
      r.get("disposition") == "fatal" and r.get("retries") == 0, repr(r))

# G6: a genuinely unknown error stays unknown (no over-reach).
r = rllm.classify_retry(Exception("something completely different happened"))
check("G6 unrelated errors still classify unknown",
      r.get("disposition") == "unknown", repr(r))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
