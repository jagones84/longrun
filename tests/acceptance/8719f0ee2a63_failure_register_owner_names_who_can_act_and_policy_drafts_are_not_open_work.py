#!/usr/bin/env python3
"""8719f0ee2a63 — a failure row says WHO can act, and a refusal is not open work.

WHY (measured 2026-12-10 on the live store): the register treated every family as
a harness defect, so a "repair" draft asked for a commit even where the remedy is
a hint to the model or the policy answering. The three drafts that DID record a
commit still counted 21/12/7 occurrences of their class in the 191 sessions
written after the fix — a commit cannot prove a model-owned class left.

  A  the register's classes and issues carry `owner` (harness | model | policy)
  B  a policy family (permission) is `policy`; a timeout is `harness`
  C  a repair draft records its owner in proposal.json and in REPAIR.md
  D  the panel's read counts a policy draft apart: it is NOT `open`
  E  `self.failures` returns the same owner on every issue
  F  the panel renders the owner and offers no "mark fixed" on a policy row

Deterministic: temp data/session dirs, no model, no network, no server.
Run: python3 tests/acceptance/8719f0ee2a63_failure_register_owner_names_who_can_act_and_policy_drafts_are_not_open_work.py
"""
import io
import json
import os
import re
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1210o-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_HARNESS_DIR"] = os.path.join(_tmp, "harness")
for _d in (os.environ["LONGRUN_CONFIG_DIR"], os.environ["LONGRUN_SESSIONS_DIR"],
           os.path.join(os.environ["LONGRUN_HARNESS_DIR"], "runs")):
    os.makedirs(_d, exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.util import improve  # noqa: E402
from longrun.util import skills_miner as selfevolve  # noqa: E402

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


SESS = os.environ["LONGRUN_SESSIONS_DIR"]
NOW = time.time()


def session(sid, cards):
    p = os.path.join(SESS, sid + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"id": sid, "messages": [], "tool_cards": cards}, f)
    os.utime(p, (NOW, NOW))


session("s_perm", [{"tool": "shell.exec", "ok": False,
                    "error": "permission denied by policy: <path>"}] * 3)
session("s_time", [{"tool": "shell.exec", "ok": False,
                    "error": "timeout — the terminal was reset"}] * 3)

reg = selfevolve.failure_candidates(limit=10, include_sessions=True)
by_family = {i["family"]: i for i in reg.get("issues") or []}
check("A1 every issue names an owner from the one vocabulary",
      by_family and all(i.get("owner") in selfevolve.OWNERS
                        for i in reg.get("issues") or []),
      [(i.get("family"), i.get("owner")) for i in reg.get("issues") or []])
check("B1 a permission denial is `policy` (a refusal, not a fault)",
      (by_family.get("permission") or {}).get("owner") == "policy", by_family)
check("B2 a timeout is `harness` (the background=true hint is the harness's)",
      (by_family.get("timeout") or {}).get("owner") == "harness", by_family)

OUT = os.path.join(str(improve.PROPOSAL_DIR), "repairs")
made = selfevolve.issue_drafts(OUT, limit=5, min_severity="info")
names = sorted(w.get("issue") for w in made.get("written") or [])
check("C0 both issues became drafts", len(names) == 2, names)
pol_d = os.path.join(OUT, "fail-shell-exec-permission")
prop = json.load(open(os.path.join(pol_d, "proposal.json"), encoding="utf-8"))
md = open(os.path.join(pol_d, "REPAIR.md"), encoding="utf-8").read()
check("C1 proposal.json carries the owner", prop.get("owner") == "policy", prop.get("owner"))
check("C2 REPAIR.md states it, with what it means",
      "**Owner:** policy" in md and "no repair to close" in md, md[:600])

panel = httpapi.improvement_repairs()
check("D1 the policy draft is NOT counted as open work",
      panel.get("open") == 1 and panel.get("policy") == 1, panel)
check("D2 every row carries the owner",
      all(s.get("owner") in selfevolve.OWNERS for s in panel.get("states") or []),
      [(s.get("issue"), s.get("owner")) for s in panel.get("states") or []])

self_rep = T.execute("self", {"action": "failures", "limit": 10})
issues = ((self_rep.get("failures") or {}).get("issues") or [])
check("E1 `self.failures` answers the same owner",
      issues and all(i.get("owner") in selfevolve.OWNERS for i in issues),
      [(i.get("family"), i.get("owner")) for i in issues])

UI = _read_spa(REPO)
check("F1 the register row renders the owner", "i.owner" in UI and "owner " in UI, "")
check("F2 the repairs header counts policy apart", "repD.policy" in UI, "")
check("F3 a policy row says it has no repair to close",
      "no repair to close" in UI and "s.owner" in UI, "")
check("F4 `mark fixed` is not offered on a policy row",
      'st === "proposed" && s.issue && !pol' in UI, "")
check("F5 the card explains harness / model / policy",
      "Owner</b> names who can act" in UI and "no repair to close" in UI, "")

print("\n---\nsf-1210o: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
