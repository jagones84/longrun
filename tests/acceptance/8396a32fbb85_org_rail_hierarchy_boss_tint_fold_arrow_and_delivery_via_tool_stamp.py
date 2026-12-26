#!/usr/bin/env python3
"""org rail hierarchy boss tint fold arrow and delivery via tool stamp — 8396a32fbb85

WHY: operator phone screenshots 2026-12-26 — (1) the sessions rail listed a
team's agents FLAT, so who reports to whom was invisible; (2) a steer from
another agent showed only "[message from session <id>]", never which tool
sent it. This pin locks: depth indent + boss tint + always-visible right-side
fold arrow before the context ring in the rail, and `via <tool>` stamped into
the delivery envelope by both senders (sessions.send, agentcall.steer).

Run: python3 tests/acceptance/8396a32fbb85_org_rail_hierarchy_boss_tint_fold_arrow_and_delivery_via_tool_stamp.py
"""
import inspect
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


js = _read("webui/assets/app/09-sessions.js")
css = _read("webui/assets/app.css")
delivery_src = _read("src/longrun/util/delivery.py")
tools_src = _read("src/longrun/tools/tools.py")
agentcall_src = _read("src/longrun/tools/promoted/agentcall.py")

# --- Rail: hierarchy derived from reports_to, rendered per row ---
check("rail derives org info from reports_to (_orgInfo + ancestors chain)",
      "function _orgInfo(ag)" in js and "reports_to" in js
      and "ancestors.push" in js)
check("rail row carries depth + ancestors dataset (indent + fold hiding)",
      'd.dataset.orgDepth = String(_org.depth)' in js
      and 'd.dataset.orgAncestors = _org.ancestors.join(",")' in js)
check("boss rows get the boss class (direct reports present)",
      '(_isBoss ? " boss" : "")' in js and "_org.kids.length > 0" in js)
check("fold arrow is LEFT of the agent name (operator 2026-12-26 follow-up)",
      "`${_orgFold}<span class=\"t\">" in js
      and "${jid}${_ctxRingHtml(s)}" in js)
check("fold arrow click folds/unfolds the boss's reports (local paint)",
      'e.target.closest(".orgfold")' in js and "function _toggleOrgBoss" in js
      and "sf_org_collapsed_bosses" in js)
check("fold owns its tap (own handler, stopPropagation before row link)",
      '_foldEl.onclick' in js and "stopPropagation" in js
      and 'querySelector(".orgfold")' in js)
check("CSS indents by depth, tints bosses, fold arrow always visible",
      '.sess[data-org-depth="1"]' in css and ".sess.boss .t" in css
      and ".sess .orgfold" in css and "opacity: 1" in css
      and "width: 18px; height: 18px" in css and ".orgfold-slot" in css
      and ".sess.orghidden { display: none; }" in css)
check("fold arrow is team-chevron size, plain (no chip box)",
      "width: 18px; height: 18px" in css and "border-radius: 6px" in css)
check("depth indent minimal and capped (deep orgs never push names right)",
      '.sess[data-org-depth="1"] { padding-left: 12px; }' in css
      and '.sess[data-org-depth="2"] { padding-left: 16px; }' in css
      and '.sess[data-org-depth="6"] { padding-left: 20px; }' in css
      and "padding-left: 80px" not in css)

# --- Delivery: via tool stamped into the envelope ---
check("delivery.send accepts a via tool name",
      "via" in inspect.signature(
          __import__("longrun.util.delivery", fromlist=["send"]).send).parameters)
check("envelope stamps 'via <tool>' after the sender session",
      '"[message from session %s%s]\\n%s\\n\\n"' in delivery_src
      and '(" via " + _via) if _via else ""' in delivery_src)
check("sessions.send passes via=sessions.send",
      'via="sessions.send"' in tools_src)
check("agentcall.steer passes via=agentcall.steer",
      'via="agentcall.steer"' in agentcall_src)

# Functional: the captured payload really carries the tool name.
from longrun.core import events as _events
from longrun.util import delivery as _delivery
from longrun.util import inbox as _inbox

_captured = {}
_orig_deliver = _inbox.deliver
_orig_active = _events.active_info


def _fake_deliver(target, payload, from_session=None):
    _captured["payload"] = payload
    return {"ok": True, "mode": "steer", "queue_depth": 1, "messages": 3}


try:
    _inbox.deliver = _fake_deliver
    _events.active_info = lambda sid: None
    _res = _delivery.send("peer-1", "hello peer", from_session="me-9",
                          via="sessions.send")
    check("functional: payload names the sending tool",
          _res.get("ok") is True
          and "[message from session me-9 via sessions.send]" in _captured.get("payload", ""),
          str(_captured.get("payload"))[:200])
    _res2 = _delivery.send("peer-1", "again", from_session="me-9")
    check("functional: no via -> plain envelope (back-compat)",
          "[message from session me-9]\n" in _captured.get("payload", ""),
          str(_captured.get("payload"))[:200])
finally:
    _inbox.deliver = _orig_deliver
    _events.active_info = _orig_active

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
