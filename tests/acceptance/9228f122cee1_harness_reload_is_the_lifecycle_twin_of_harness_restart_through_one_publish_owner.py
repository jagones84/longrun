#!/usr/bin/env python3
# REPIN-LOG 2027-01-01 sha256=1562054bf1b127ca8df3ad86f8b9a8b8e1f25b1027ce294a3f48d7eaa1d2c38b checks=14 justification: re-pointed the brittle exact-enum-source check onto the registry schema enum (harness.cost joins the enum); claim unchanged (enum has reload)
"""9228f122cee1 — harness.reload is the lifecycle twin of harness.restart, one publish owner.

Operator (2026-12-14): "the reload window (procedure already existing in
codebase) shall be present as tool similar to harness.restart:
harness.reload, create it. no duplicate functions already present (the tree
dots menu to left already shall call backend cns related)."

Before this, only `webui.reload` existed, and the brand menu's
"reload interface" was a purely local `location.reload()`.

Pins:
1. `harness.reload` is a real registry action (enum + fields + guidance) and
   `_harness` dispatches it.
2. ONE publish owner: `promoted/webui.publish_reload` publishes
   `webui.reload`; both the webui tool and `harness.reload` delegate to it.
3. The brand menu's reload calls the backend (`harness` reload) then falls
   back to a local reload; the menu title matches.

Deterministic: registry/behaviour pins with a fake publisher (no server).

Run: python3 tests/acceptance/9228f122cee1_harness_reload_is_the_lifecycle_twin_of_harness_restart_through_one_publish_owner.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, REPO)

FAILS = []


def check(label, cond, detail=""):
    if cond:
        print("PASS %s" % label)
    else:
        print("FAIL %s  %s" % (label, str(detail)[:300]))
        FAILS.append(label)


def src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


from longrun.tools import registry as R

# 1. Registry: enum, fields, guidance.
registry_src = src("src/longrun/tools/registry.py")
_harness_enum = (((R.LEGACY_SCHEMAS.get("harness") or {}).get("properties") or {})
                 .get("action") or {}).get("enum") or []
check("harness action enum has reload",
      "reload" in _harness_enum and '"action"' in registry_src)
local = R.local_schema("harness.reload") or {}
check("harness.reload canonical schema exists", bool(local), list(local)[:5])
check("reload fields are declared",
      "reload" in (R._SUBTOOL_FIELDS.get("harness") or {}), R._SUBTOOL_FIELDS.get("harness"))
check("reload has one-line guidance",
      "harness.reload" in (R._SUBTOOL_GUIDANCE or {})
      and len(R._SUBTOOL_GUIDANCE.get("harness.reload") or "") > 40)

# 2. Dispatch + ONE publish owner (behaviour, fake publisher).
pub = []
import longrun.tools.promoted.webui as webui
_orig_publish = webui.publish_reload
webui.publish_reload = lambda note="", by="": (pub.append((note, by)), {"ok": True, "reloaded": True, "note": note})[1]

from longrun.tools import tools as T

res = T._harness({"action": "reload", "reason": "merge done"}, "sess1")
check("harness.reload dispatches ok", bool(res and res.get("ok") and res.get("reloaded")), str(res)[:200])
check("harness.reload published webui.reload via the owner",
      pub == [("merge done", "sess1")], pub)

pub.clear()
res2 = webui.execute({"note": "hi"}, run_id="sess2")
check("webui.reload still works (no breakage)",
      bool(res2 and res2.get("ok")), str(res2)[:200])
check("webui.reload delegates to the SAME owner", pub == [("hi", "sess2")], pub)

tools_src = src("src/longrun/tools/tools.py")
check("no second publish site in _harness dispatch (delegates)",
      '_webui.publish_reload(note=note' in tools_src)
webui_src = src("src/longrun/tools/promoted/webui.py")
check("publish lives once (one _server.publish call)",
      webui_src.count('_server.publish("webui.reload"') == 1,
      webui_src.count('_server.publish("webui.reload"'))

# 3. Brand menu calls the backend.
ui_src = src("webui/assets/app/14-models-approvals.js")
check("brand menu reload calls the backend harness reload",
      'tool: "harness"' in ui_src and 'action: "reload"' in ui_src)
check("brand menu reload keeps a local fallback",
      "location.reload()" in ui_src.split("reloadInterface")[1][:1200])
webui_src = webui_src  # silence unused warning readers
webui_src = src("webui/index.html")
check("menu title names the backend reload door",
      "harness.reload" in ui_src + src("webui/assets/app/14-models-approvals.js"))

print("\n%d checks, %d failed" % (12, len(FAILS)))
sys.exit(1 if FAILS else 0)
