#!/usr/bin/env python3
"""22ea0dea4610 — mining has a brake, and the agent can read the harness health.

WHY (measured 2026-12-10): the draft store held 192 entries against 2 archived
skills — mining added material on every high-signal turn and nothing stopped it.
And the panel's self-monitoring (gate yield, register, stores, ledger) had no
agent-facing read: `self.trace`/`harness.status` are per-session and the cycle is
operator-only, so the loop could not consult its own state before improving.

  A  `mine_once` writes nothing at/above the cap and records why in the ledger
  B  below the cap it still mines (the brake is a threshold, not a kill switch)
  C  `harness.health` answers one read with gates/cycle/register/stores/ledger
  D  the register rows it returns carry the owner
  E  the schema declares the action and its (empty) field list
  F  the panel states the cap the backend enforces

Deterministic: temp data/session dirs, no model, no network, no server.
Run: python3 tests/acceptance/22ea0dea4610_draft_store_cap_and_harness_health_read.py
"""
import io
import json
import os
import re
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1210h-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_HARNESS_DIR"] = os.path.join(_tmp, "harness")
for _d in (os.environ["LONGRUN_CONFIG_DIR"], os.environ["LONGRUN_SESSIONS_DIR"],
           os.path.join(os.environ["LONGRUN_HARNESS_DIR"], "runs")):
    os.makedirs(_d, exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.util import improve  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read_spa(root):
    with io.open(os.path.join(root, "webui", "index.html"), encoding="utf-8") as f:
        html = f.read()
    parts = [html]
    for rel in re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', html):
        if not (rel.endswith(".css") or "/assets/app/" in rel):
            continue
        p = os.path.join(root, "webui", rel.lstrip("/"))
        if os.path.exists(p):
            with io.open(p, encoding="utf-8") as f:
                body = f.read()
            parts.append("<%s>\n%s</%s>" % ("script" if rel.endswith(".js") else "style",
                                            body, "script" if rel.endswith(".js") else "style"))
    return "\n".join(parts)


def draft(name):
    d = os.path.join(improve.DRAFT_DIR, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "proposal.json"), "w", encoding="utf-8") as f:
        json.dump({"name": name, "status": "verified", "support": 3, "length": 3,
                   "pattern": ["fs.read", "fs.edit", "shell.exec"],
                   "created": time.time()}, f)
    return d


# --------------------------------------------------------- A: the brake ------
improve.DRAFT_CAP = 2
draft("cap-a")
draft("cap-b")
mined = improve.mine_once(note="cap-test")
check("A1 at the cap, a draft-only pass writes nothing", mined == [], mined)
tail = improve.ledger_tail(20)
check("A2 the ledger says WHY (one `mine_capped` row with the numbers)",
      any(e.get("kind") == "mine_capped" and e.get("drafts") == 2
          and e.get("cap") == 2 for e in tail), tail[:3])

# ----------------------------------------------------- B: below it, it mines --
improve.DRAFT_CAP = 10
# A real mined pattern: the store must contain a repeat across sessions to draft.
SESS = os.environ["LONGRUN_SESSIONS_DIR"]
for i in range(3):
    p = os.path.join(SESS, "s_mine_%d.json" % i)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"id": "s_mine_%d" % i, "messages": [], "tool_cards": [
            {"tool": "fs.read", "ok": True, "args": {"path": "a"}},
            {"tool": "fs.edit", "ok": True, "args": {"path": "a"}},
            {"tool": "shell.exec", "ok": True, "args": {"command": "ls"}},
        ]}, f)
    os.utime(p, (time.time(), time.time()))
_cap_before = sum(1 for e in improve.ledger_tail(50) if e.get("kind") == "mine_capped")
below = improve.mine_once(note="below-cap-test")
_cap_after = sum(1 for e in improve.ledger_tail(50) if e.get("kind") == "mine_capped")
check("B1 below the cap the brake does not fire (no new `mine_capped` row)",
      isinstance(below, list) and _cap_after == _cap_before, (below, _cap_before, _cap_after))

# --------------------------------------------- C/D: the harness health read --
health = T.execute("harness", {"action": "health"})
check("C1 the tool answers ok with one read",
      health.get("ok") is True and health.get("stdout", "").startswith("health:"),
      health)
check("C2 it carries the gate yield and the cycle's readiness",
      isinstance(health.get("gates"), dict)
      and set(("enabled", "ready", "reason")) <= set(health.get("cycle") or {}),
      health.get("cycle"))
check("C3 it carries the register, both stores and the ledger verdict",
      isinstance((health.get("failures") or {}).get("issues"), list)
      and set(("total", "open", "policy", "stale")) <= set(health.get("repairs") or {})
      and health.get("drafts", {}).get("cap") == 10
      and isinstance(health.get("ledger"), str),
      {k: health.get(k) for k in ("failures", "repairs", "drafts", "ledger")})
check("D1 the register rows it returns name the owner",
      all(i.get("owner") in ("harness", "model", "policy")
          for i in (health.get("failures") or {}).get("issues") or []),
      (health.get("failures") or {}).get("issues"))

# ------------------------------------------------------------ E: the schema --
check("E1 the harness schema advertises `health`",
      "health" in ((((registry.TOOL_SCHEMAS.get("harness") or {}).get("properties") or {})
                    .get("action") or {}).get("enum") or []), "")
check("E2 `health` reads no field (an absent row would inherit a sibling's)",
      registry._SUBTOOL_FIELDS["harness"].get("health") == [],
      registry._SUBTOOL_FIELDS["harness"].get("health"))

# -------------------------------------------------------------- F: the panel --
UI = _read_spa(REPO)
check("F1 the panel says the cap the backend enforces",
      'id="impDraftCap"' in UI and "mining pauses at" in UI and "draft_cap" in UI, "")

print("\n---\nsf-1210h: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
