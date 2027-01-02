#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (context breakdown itemizes every category and system sections are attributed so overhead is the) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""2168f824f2ea — context breakdown itemizes every category and system sections are attributed so overhead is the true router gap

WHY (operator screenshot 2026-12-25, session architect): the Context panel's
big slices each had a lower level ONLY for the five that had a tab
(skills/rules/web/files/other). The large slices — conversation 40.2k,
overhead 32.9k, sys instr — had none, so the operator "could not see the sum"
under them. Worse, the accounting was wrong: `tok["system"]` counted only 9
of the 23 system-prompt sections, so the other 14 sections of REAL prompt
text (self-evolve 6.7k, agent-role 3.1k, engineering-policy 2.1k, …) were
dumped into `overhead` — measured live, of the 14,883 shown as "Measured
overhead" 14,409 were unattributed system text, not a router gap.

THE RULE LOCKED HERE:
  1. EVERY category is itemized with the same EXACT-SUMS discipline as the
     five original tabs: sum(item.tokens) == the category slice, with any
     un-explained share carried by ONE explicit `unitemized` remainder row.
  2. The `system` slice holds EVERY prompt section except the three that own
     a named slice (tools / rules / skills); each section is one item. So
     `overhead` is the true residual (the router's real count minus our
     estimator), never unattributed prompt text.
  3. The lower level is reachable as a harness tool: `context_breakdown.
     format_summary` (used by the agent's `context` action=status) prints the
     items of every category, and the WebUI gives every bar a chip/tab.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/2168f824f2ea_context_breakdown_itemizes_every_category_and_system_sections_are_attributed_so_overhead_is_the_true_router_gap.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxallcats-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S               # noqa: E402
from longrun.core import context_breakdown as CB   # noqa: E402
from longrun.model import context_engine as CE     # noqa: E402
from longrun.model import prompt as P              # noqa: E402
from longrun.tools import registry                 # noqa: E402

registry._external_tools = lambda: {}
os.makedirs(S.SESSIONS_DIR, exist_ok=True)

WS = os.path.join(TMP, "ws")
os.makedirs(WS, exist_ok=True)

OBS_READ = "Observation for tool fs.read:\n" + "F" * 3000
OBS_WEB = ("Observation for tool web.search:\n"
           "stdout: [w1] Alpha\n   https://alpha.example/x\n   " + "A" * 2400 + "\n")
HARNESS_NUDGE = "[harness] nudge: keep going, then stop.\n" + "N" * 900
PROSE_URL = "The local UI is at\nhttps://example.com/ — open it\n" + "D" * 400

msgs = [
    {"role": "user", "content": "hello there " + "u" * 500},
    {"role": "assistant", "content": "working " + "a" * 700},
    {"role": "assistant",
     "content": '{"tool":"fs.read","args":{"path":"%s"}}'
                % os.path.join(WS, "note.md")},
    {"role": "user", "content": OBS_READ},
    {"role": "assistant", "content": '{"tool":"web.search","args":{"query":"x"}}'},
    {"role": "user", "content": OBS_WEB},
    {"role": "user", "content": HARNESS_NUDGE},
    {"role": "assistant", "content": PROSE_URL},
]
sess = {"id": "ctxallcats1", "title": "ctxallcats1", "workspace": WS,
        "messages": msgs}
S.save_session(sess)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


r = S.context_items("ctxallcats1")
check("session available", r["available"] is True)
tok = r["tokens"]
cats = r["categories"]

# ---- THE rule, now for EVERY category --------------------------------------
for kind in sorted(tok):
    ssum = sum(it.get("tokens") or 0 for it in cats.get(kind) or [])
    check("%s: items sum EXACTLY to the slice" % kind, ssum == (tok.get(kind) or 0),
          "items=%s slice=%s rows=%s" % (
              ssum, tok.get(kind),
              [(i.get("label") or i.get("path") or i.get("url"), i.get("tokens"))
               for i in cats.get(kind) or []]))

check("breakdown sums EXACTLY to tokens_total",
      sum(b["tokens"] for b in r["breakdown"]) == r["tokens_total"],
      "%s vs %s" % (sum(b["tokens"] for b in r["breakdown"]), r["tokens_total"]))
check("no zero-token item anywhere",
      all((it.get("tokens") or 0) > 0
          for items in cats.values() for it in items),
      str({k: [(i.get("label"), i.get("tokens")) for i in v if not i.get("tokens")]
           for k, v in cats.items()}))

# ---- (2) the system slice holds EVERY section except tools/rules/skills -----
secs = P.section_texts(sess, ws=WS, tool_ctx=None)
excluded = ("tools", "rules", "skills")
expected_system = sum(CE.count_tokens(secs.get(s, ""))
                      for s in secs if s not in excluded)
check("system slice == sum of EVERY non-(tools/rules/skills) prompt section",
      tok["system"] == expected_system,
      "slice=%s expected=%s" % (tok["system"], expected_system))
sys_labels = {it.get("label") for it in cats["system"]}
for sid, _t in ((s, CE.count_tokens(secs.get(s, ""))) for s in secs
                if s not in excluded):
    if _t:
        check("system: section itemized: %s" % sid, sid in sys_labels,
              str(sorted(sys_labels)))

# the OLD bug: sections this code never attributed (self-evolve, agent-role,
# engineering-policy) must now sit in the system slice, not in overhead.
for sid in ("self-evolve", "agent-role", "engineering-policy"):
    n = CE.count_tokens(secs.get(sid, ""))
    if n:
        check("system: %s no longer leaks into overhead" % sid,
              sid in sys_labels and tok["system"] >= n,
              "label=%s sys=%s n=%s" % (sid in sys_labels, tok["system"], n))

# ---- (1) the new categories exist and carry items ---------------------------
for kind in ("system", "tools", "memory", "plan", "harness", "conversation",
             "overhead", "web", "files", "rules", "skills", "other"):
    check("category present: %s" % kind, kind in cats, str(sorted(cats)))
check("conversation itemized by role (lower level for the big slice)",
      any(it.get("label") == "user" for it in cats["conversation"])
      and any(it.get("label") == "assistant" for it in cats["conversation"]),
      str(cats["conversation"]))
check("harness itemized by kind (lower level)",
      any(it.get("label") == "nudge" for it in cats["harness"]),
      str(cats["harness"]))
check("every breakdown key has a non-empty item list",
      all(cats.get(b["key"]) for b in r["breakdown"]),
      str([b["key"] for b in r["breakdown"] if not cats.get(b["key"])]))

# ---- (3) the lower level is reachable as a harness tool --------------------
summary = CB.format_summary(r)
all_labels = {b["label"] for b in r["breakdown"]}
check("format_summary prints a section per breakdown category",
      all(("[%s]" % lab) in summary for lab in all_labels),
      summary)

# ---- (3) the WebUI gives every bar a chip/tab and a kind tag ----------------
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"),
          encoding="utf-8") as f:
    js = f.read()
for token in ("CTX_CHIP", "CTX_KINDSHORT", "data-k", "it.unitemized"):
    check("WebUI: %s wired" % token, token in js)
check("WebUI: chips are built from the breakdown keys (not a fixed five)",
      "_ctxBreakdown || []" in js and "order.push([k, CTX_CHIP[k]" in js)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
