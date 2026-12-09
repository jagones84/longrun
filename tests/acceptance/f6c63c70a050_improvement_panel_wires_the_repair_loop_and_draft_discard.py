#!/usr/bin/env python3
"""f6c63c70a050 — the Improvement panel can move BOTH orphaned lanes.

WHY (measured 2026-12-10 on the live store): the panel showed 41 repair drafts
with 0 ever resolved and no operator action at all, and 192 skill drafts with 2
archived and no way to discard one. The tools existed (`improve.repairs`,
`improve.repair-fixed`) but nothing called them; a draft could enter the store
and never leave. This pins the wiring:

  A  the discarded lane: `improve.discard` MOVES a draft under proposals/_discarded
     (never deletes) and `list_drafts` stops counting it
  B  refusals: an archived (installed) draft, a folder outside the store, and a
     folder with no proposal.json are refused, and nothing moves
  C  the repair lane closes: `improve.repairs` drafts an issue and
     `improve.repair-fixed` records the commit; the panel's state agrees
  D  the schema advertises the exit (`improve.discard` reads `path`, not `scope`)
  E  the panel: a real button for drafting repairs, a per-row "mark fixed", a
     per-draft "discard", the dead cycle controls hidden, and the false claim
     ("the register drafts an issue…") is gone

Deterministic: temp data/session dirs, no model, no network, no server.
Run: python3 tests/acceptance/f6c63c70a050_improvement_panel_wires_the_repair_loop_and_draft_discard.py
"""
import io
import json
import os
import re
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1210-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_HARNESS_DIR"] = os.path.join(_tmp, "harness")
for _d in (os.environ["LONGRUN_CONFIG_DIR"], os.environ["LONGRUN_SESSIONS_DIR"],
           os.path.join(os.environ["LONGRUN_HARNESS_DIR"], "runs")):
    os.makedirs(_d, exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import httpapi  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.util import improve  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _read_spa(root):
    """index.html plus the extracted assets as one source string (the same
    reconstruction the panel pins use, so a split cannot hide a claim)."""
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


def draft(name, status="verified", pattern=None):
    d = os.path.join(improve.DRAFT_DIR, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "proposal.json"), "w", encoding="utf-8") as f:
        json.dump({"name": name, "status": status,
                   "pattern": pattern or ["fs.read", "fs.edit", "shell.exec"],
                   "support": 3, "length": 3, "created": time.time()}, f)
    return d


# ------------------------------------------- A: the exit MOVES, never deletes --
one = draft("keep-me-out")
before = improve.list_drafts()
check("A1 the draft is counted before the discard",
      before.get("total") == 1 and before["drafts"][0].get("name") == "keep-me-out", before)
res = T.execute("improve", {"action": "discard", "path": one})
moved = str(res.get("moved_to") or "")
check("A2 the tool answers ok and names where it went",
      res.get("ok") is True and moved.startswith(os.path.realpath(improve.PROPOSAL_DIR)),
      res)
check("A3 the folder is GONE from its old place (a move, not a copy)",
      not os.path.isdir(one), one)
check("A4 the bytes still exist under proposals/_discarded",
      os.path.isfile(os.path.join(moved, "proposal.json")), moved)
after = improve.list_drafts()
check("A5 `list_drafts` no longer counts it", after.get("total") == 0, after)

# ------------------------------------------------------------ B: refusals -----
arch = draft("already-installed", status="archived")
res = T.execute("improve", {"action": "discard", "path": arch})
check("B1 an archived (installed) draft is refused and stays",
      res.get("ok") is False and os.path.isdir(arch), res)
outside = tempfile.mkdtemp(prefix="sf-outside-")
res = T.execute("improve", {"action": "discard", "path": outside})
check("B2 a folder outside the draft store is refused",
      res.get("ok") is False and "must be under" in str(res.get("error") or ""), res)
junk = os.path.join(improve.DRAFT_DIR, "no-json")
os.makedirs(junk, exist_ok=True)
res = T.execute("improve", {"action": "discard", "path": junk})
check("B3 a folder with no proposal.json is refused",
      res.get("ok") is False and os.path.isdir(junk), res)

# ------------------------------------------------- C: the repair lane closes --
SESS = os.environ["LONGRUN_SESSIONS_DIR"]
p = os.path.join(SESS, "s_timeout.json")
with open(p, "w", encoding="utf-8") as f:
    json.dump({"id": "s_timeout", "messages": [],
               "tool_cards": [{"tool": "shell.exec", "ok": False,
                               "error": "timeout — the terminal was reset"}] * 3}, f)
rep = T.execute("improve", {"action": "repairs", "limit": 5, "min_severity": "info"})
made = [str(w.get("issue") or "") for w in rep.get("written") or []]
check("C1 the register becomes a draft (the panel's button calls this)",
      rep.get("ok") is True and "fail-shell-exec-timeout" in made, made)
closed = T.execute("improve", {"action": "repair-fixed",
                               "issue": "fail-shell-exec-timeout", "commit": "abc1234"})
st = (closed.get("state") or {}).get("status")
check("C2 recording the commit answers with the draft's state",
      closed.get("ok") is True and st == "unobserved", closed)
panel = httpapi.improvement_repairs()
row = next((x for x in panel.get("states") or []
            if x.get("issue") == "fail-shell-exec-timeout"), {})
check("C3 the panel's own read agrees: not open, carries the commit",
      panel.get("open") == 0 and row.get("status") == "unobserved"
      and (row.get("fix") or {}).get("commit") == "abc1234", (panel, row))

# ------------------------------------------------------ D: the surface schema --
fields = registry._SUBTOOL_FIELDS["improve"].get("discard")
check("D1 `improve` gives discard its one field (not the inherited `scope`)",
      fields == ["path"], fields)
enum = (((registry.TOOL_SCHEMAS.get("improve") or {}).get("properties") or {})
        .get("action") or {}).get("enum") or []
check("D2 the canonical schema advertises the action", "discard" in enum, enum)

# ------------------------------------------------------------- E: the panel ---
UI = _read_spa(REPO)
check("E1 the repairs card has a real button that calls the tool",
      'data-call="draftRepairsNow"' in UI and 'action: "repairs"' in UI
      and "function draftRepairsNow" in UI, "")
check("E2 a row can close the loop with the commit",
      "function repairMarkFixed" in UI and 'action: "repair-fixed"' in UI
      and "mark fixed" in UI, "")
check("E3 a draft can be discarded from its row",
      "function discardDraft" in UI and 'action: "discard"' in UI
      and "discardDraft(x.path" in UI, "")
check("E4 the dead cycle controls are hidden unless the probe is ready",
      'id="hcDryRun"' in UI and 'id="hcWhy"' in UI
      and 'ctlDry.hidden = !ready' in UI and 'ctlIn.hidden = !ready' in UI, "")
check("E5 the false claim is gone (drafting is an explicit step)",
      "The register drafts an issue at or above warning" not in UI
      and "Drafting is an explicit step" in UI, "")

print("\n---\nsf-1210: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
