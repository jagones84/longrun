#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (context inspector itemized lists sum exactly to their category slice for web rules files skills) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""1c3b254d6191 — context inspector itemized lists sum exactly to their category slice for web rules files skills other

WHY: the operator's screenshot (2026-12-20, session architect, total 164k)
showed the breakdown slices summing to the total (fixed by 3051400a3313) but
the ITEMIZED tab lists telling a different story than their slice:

  * slice "Web / search" = 47k, tab "Web Search 1" itemized ONE source
    (http://127.0.0.1:8790/) at 163 tok — ~46.8k of web tokens with no
    source explaining them. Measured cause: the live web.search observation
    format is "[w1] Title\\n   URL\\n   body" while
    `context_breakdown._WEB_ENTRY` only parses the numbered "1. Title\\nURL"
    format, so EVERY entry of 25 real searches attributed 0; the slice
    (whole-observation accounting in `httpapi.context_items`) carried the
    full 46,603. The 163-tok item was a bare URL line in an assistant
    message — counted into the web ITEMS but into the CONVERSATION slice.
  * slice "Rules" = 2,321 vs items 3,497 (AGENTS.md 1,409 + Project_rules.md
    1,203 + Subagent_rules.md 885): the slice counts the rendered rules
    INDEX block ("these are the FILES to open… not a second copy of the
    text") while the items counted each rule file's FULL TEXT — text that
    is not in context at all.
  * Files tab EMPTY on the live session while the slice carried 23,473:
    attribution keyed files by the raw call arg ("docs/ARCHITECTURE.md")
    while discovery resolved the item to the absolute path, so the lookup
    missed and every file item was dropped as a phantom.
  * "Other" only LOOKED off (25k vs 24.2k of displayed rows): the data was
    already exact; the WebUI `_fmtTok` renders >=10k with toFixed(0), so
    11,438 displays as "11k" and the displayed rows cannot sum to the
    displayed slice.

THE RULE LOCKED HERE (single source: `httpapi.context_items` +
`core/context_breakdown.py`): for EVERY category with an itemized tab
(rules / web / files / skills / other), sum(item.tokens) == the category
slice, EXACTLY, on one partition of the context — every token counted once,
in one category; an item is the sum over the content it actually carries;
whatever a category carries that no named item explains appears as ONE
explicit `unitemized` remainder item, never as a silent gap. The WebUI
renders that remainder as its own row and formats item/slice token counts
with one decimal so the displayed numbers reconcile too.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/1c3b254d6191_context_inspector_itemized_lists_sum_exactly_to_their_category_slice_for_web_rules_files_skills_other.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxsum-items-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.model import context_engine as CE  # noqa: E402
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

os.makedirs(S.SESSIONS_DIR, exist_ok=True)

WS = os.path.join(TMP, "ws")
os.makedirs(WS, exist_ok=True)
REL = os.path.join(WS, "note2.md")
with open(REL, "w", encoding="utf-8") as f:
    f.write("relative note\n")
REAL = os.path.join(TMP, "abs.md")
with open(REAL, "w", encoding="utf-8") as f:
    f.write("absolute note\n")
ATT = os.path.join(TMP, "attach.pdf")
with open(ATT, "w", encoding="utf-8") as f:
    f.write("fake pdf bytes\n")

# project rule files for the session workspace: the rendered rules block
# INLINES their bodies and names both on ONE "- loaded:" line.
RULES_DIR = os.path.join(WS, ".longrun", "rules")
os.makedirs(RULES_DIR, exist_ok=True)
PROJA_BODY = "# ProjA heading\n\n" + "Alpha rule body line. " * 40
PROJB_BODY = "# ProjB heading\n\n" + "Beta rule body line. " * 25
PROJA = os.path.join(RULES_DIR, "ProjA.md")
PROJB = os.path.join(RULES_DIR, "ProjB.md")
with open(PROJA, "w", encoding="utf-8") as f:
    f.write(PROJA_BODY)
with open(PROJB, "w", encoding="utf-8") as f:
    f.write(PROJB_BODY)

OBS_READ_ABS = "Observation for tool fs.read:\n" + "F" * 4000
OBS_READ_REL = "Observation for tool fs.read:\n" + "G" * 2000
OBS_WEB_W = ("[harness] Observation for tool web.search:\n"
             "[web.search] exit=0 ok=True backend=host(web) sandboxed=False\n"
             "stdout: [w1] Alpha Title\n   https://alpha.example/x\n   "
             + "A" * 3000 + "\n[w2] Beta Title\n   https://beta.example/y\n   "
             + "B" * 1200 + "\n")
OBS_WEB_NUM = ("Observation for tool web.search:\n"
               "1. Foo Bar\nhttps://example.com/a\n" + "W" * 2000 + "\n"
               "2. Baz Qux\nhttps://example.org/b\n" + "W" * 200)
OBS_FETCH = "Observation for tool web.fetch:\n[web.fetch] exit=0\n" + "P" * 2400
OBS_SKILL_READ = "Observation for tool skills.read:\n" + "K" * 2000
OBS_SKILL_LIST = ("Observation for tool skills:\n2 skill(s):\n"
                  "  tdd :: Test-driven development\n"
                  "  gitevolve :: Git evolve workflow\n")
OBS_SHELL = "Observation for tool shell.exec:\n" + "S" * 3600
OBS_PY_ORPHAN = "Observation for tool python.run:\n" + "R" * 1600
# batch: two fs.read calls in ONE message, observations in call order.
# A single pending slot per tool overwrote the first arg, so both
# observations credited the LAST file and the first vanished from Files.
BATCHA = os.path.join(WS, "batch_a.md")
BATCHB = os.path.join(WS, "batch_b.md")
for _p in (BATCHA, BATCHB):
    with open(_p, "w", encoding="utf-8") as f:
        f.write("batch note\n")
OBS_BATCH_A = "Observation for tool fs.read:\n" + "H" * 4000
OBS_BATCH_B = "Observation for tool fs.read:\n" + "I" * 2000
PROSE_URL = "Done. The local UI is at\nhttp://127.0.0.1:8790/ — open it\n" + "D" * 800

sid = "ctxitemsum1"
S.save_session({"id": sid, "title": sid, "workspace": WS, "messages": [
    {"role": "user",
     "content": "The user attached the following — read/consider them FIRST:\n"
                "- file: %s\n\nSummarize it." % ATT},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % REAL},
    {"role": "user", "content": OBS_READ_ABS},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"note2.md"}}'},
    {"role": "user", "content": OBS_READ_REL},
    {"role": "assistant",
     "content": '{"tool":"web.search","args":{"query":"dummy"}}'},
    {"role": "user", "content": OBS_WEB_W},
    {"role": "assistant",
     "content": '{"tool":"web.search","args":{"query":"foo"}}'},
    {"role": "user", "content": OBS_WEB_NUM},
    {"role": "assistant",
     "content": '{"tool":"web.fetch","args":{"url":"https://fetch.example/page"}}'},
    {"role": "user", "content": OBS_FETCH},
    {"role": "assistant",
     "content": '{"tool":"skills.read","args":{"name":"tdd"}}'},
    {"role": "user", "content": OBS_SKILL_READ},
    {"role": "assistant",
     "content": '{"tool":"skills","args":{"action":"list"}}'},
    {"role": "user", "content": OBS_SKILL_LIST},
    {"role": "assistant",
     "content": '{"tool":"shell.exec","args":{"command":"ls"}}'},
    {"role": "user", "content": OBS_SHELL},
    {"role": "user", "content": OBS_PY_ORPHAN},
    {"role": "assistant",
     "content": ('{"action":"batch","calls":['
                 '{"tool":"fs.read","args":{"path":"%s"}},'
                 '{"tool":"fs.read","args":{"path":"%s"}}]}'
                 % (BATCHA, BATCHB))},
    {"role": "user", "content": OBS_BATCH_A},
    {"role": "user", "content": OBS_BATCH_B},
    {"role": "assistant", "content": PROSE_URL},
    {"role": "user", "content": "thanks"},
]})

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


r = S.context_items(sid)
check("session available", r["available"] is True)
cats = r["categories"]
tok = r["tokens"]

# ---- THE rule: every itemized category's items sum EXACTLY to its slice ----
for kind in ("rules", "web", "files", "skills", "other"):
    ssum = sum(it.get("tokens") or 0 for it in cats.get(kind) or [])
    check("%s: items sum EXACTLY to the slice" % kind,
          ssum == (tok.get(kind) or 0),
          "items=%s slice=%s items=%s" % (
              ssum, tok.get(kind),
              [(i.get("label") or i.get("path") or i.get("url"), i.get("tokens"))
               for i in cats.get(kind) or []]))
check("breakdown still sums EXACTLY to tokens_total",
      sum(b["tokens"] for b in r["breakdown"]) == r["tokens_total"],
      "%s vs %s" % (sum(b["tokens"] for b in r["breakdown"]), r["tokens_total"]))
check("no zero-token item anywhere (remainder only when it carries tokens)",
      all((it.get("tokens") or 0) > 0
          for items in cats.values() for it in items),
      str({k: [(i.get("label"), i.get("tokens")) for i in v if not i.get("tokens")]
           for k, v in cats.items()}))

# ---- web: every real source itemized, wrapper carried by the remainder ------
web = {it.get("url"): it for it in cats["web"] if it.get("url")}
for u in ("https://alpha.example/x", "https://beta.example/y",
          "https://example.com/a", "https://example.org/b",
          "https://fetch.example/page", "http://127.0.0.1:8790/"):
    check("web: source itemized with tokens: %s" % u,
          (web.get(u) or {}).get("tokens", 0) > 0, str(list(web)))
check("web: [wN] entries carry the bulk (not lost to a format mismatch)",
      (web.get("https://alpha.example/x") or {}).get("tokens", 0) > 500,
      str(web.get("https://alpha.example/x")))
check("web: fetch observation attributed whole to its URL",
      (web.get("https://fetch.example/page") or {}).get("tokens")
      == CE.count_tokens(OBS_FETCH),
      "%s vs %s" % ((web.get("https://fetch.example/page") or {}).get("tokens"),
                    CE.count_tokens(OBS_FETCH)))
rem_web = [it for it in cats["web"] if it.get("unitemized")]
check("web: exactly one explicit unitemized remainder (search wrappers)",
      len(rem_web) == 1 and rem_web[0]["tokens"] > 0, str(cats["web"]))

# ---- files: absolute, relative-canonicalized and attachment items -----------
files = {it.get("path"): it for it in cats["files"] if it.get("path")}
check("files: absolute read item tokens == its observation",
      (files.get(REAL) or {}).get("tokens") == CE.count_tokens(OBS_READ_ABS),
      str(files))
check("files: RELATIVE read arg canonicalized to the resolved item path",
      (files.get(REL) or {}).get("tokens") == CE.count_tokens(OBS_READ_REL),
      str(files))
check("files: attachment itemized from its preamble line",
      (files.get(ATT) or {}).get("tokens", 0) > 0, str(files))
check("files: batch first fs.read itemized with its own observation",
      (files.get(BATCHA) or {}).get("tokens") == CE.count_tokens(OBS_BATCH_A),
      str(files))
check("files: batch second fs.read itemized with its own observation",
      (files.get(BATCHB) or {}).get("tokens") == CE.count_tokens(OBS_BATCH_B),
      str(files))

# ---- skills: arg-paired read + list lines, section in the remainder ---------
skills = {it.get("label"): it for it in cats["skills"] if it.get("label")}
check("skills: read skill carries its observation",
      (skills.get("tdd") or {}).get("tokens", 0) >= CE.count_tokens(OBS_SKILL_READ),
      str(skills))
check("skills: listed skill itemized from its line",
      (skills.get("gitevolve") or {}).get("tokens", 0) > 0, str(skills))

# ---- other: named tools exact; an undiscovered tool lands in the remainder --
other = {it.get("label"): it for it in cats["other"] if it.get("label")}
check("other: shell.exec tokens == counter over its observation",
      (other.get("shell.exec") or {}).get("tokens") == CE.count_tokens(OBS_SHELL),
      str(other))
check("other: observation without a discoverable call is NOT a named item",
      "python.run" not in other, str(list(other)))
rem_other = [it for it in cats["other"] if it.get("unitemized")]
check("other: the orphan observation is carried by the remainder item",
      len(rem_other) == 1
      and rem_other[0]["tokens"] == CE.count_tokens(OBS_PY_ORPHAN),
      str(cats["other"]))

# ---- rules: items are shares of the rendered block, never the file texts ----
rules_items = [it for it in cats["rules"] if it.get("path")]
for it in rules_items:
    check("rules: item carries tokens and never exceeds its slice (%s)"
          % os.path.basename(it["path"]),
          0 < it["tokens"] <= tok["rules"],
          "item=%s slice=%s" % (it["tokens"], tok["rules"]))
# A PROJECT rule file's body is INLINED in the rendered block: its item
# must carry the body (plus its share of the index lines) — not leave it
# in the remainder. And the index line naming BOTH files must credit
# both: first-match crediting gave the whole "- loaded:" line to ProjA
# and dropped ProjB entirely (live: the same line names Project_rules.md
# and Subagent_rules.md; both bodies, 1,203 + 885 of the 2,321 slice,
# sat in the remainder).
by_path = {it["path"]: it for it in rules_items}
for pth, body in ((PROJA, PROJA_BODY), (PROJB, PROJB_BODY)):
    check("rules: inlined project body credited to its file (%s)"
          % os.path.basename(pth),
          (by_path.get(pth) or {}).get("tokens", 0) >= CE.count_tokens(body),
          "item=%s body=%s" % ((by_path.get(pth) or {}).get("tokens"),
                               CE.count_tokens(body)))
agents = [it for it in rules_items if it["path"].endswith("AGENTS.md")]
if agents:
    with open(agents[0]["path"], encoding="utf-8", errors="replace") as f:
        full = CE.count_tokens(f.read())
    check("rules: AGENTS.md item is its block share, NOT the whole file text",
          agents[0]["tokens"] < full,
          "item=%s full=%s" % (agents[0]["tokens"], full))

# ---- WebUI: remainder row renders as its own kind; numbers keep a decimal ---
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"),
          encoding="utf-8") as f:
    js = f.read()
check("WebUI: unitemized remainder renders as its own row kind",
      "it.unitemized" in js)
check("WebUI: _fmtTok keeps one decimal at >=10k (rows can sum to the slice)",
      "toFixed(n >= 10000 ? 0 : 1)" not in js and "_fmtTok" in js)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
