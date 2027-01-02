#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (context breakdown per-item tokens, sorted by impact.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""e6cce48e8631 — context breakdown per-item tokens, sorted by impact.

WHY: the operator's screenshot (2026-12-16) showed the WebUI Context panel
listing items as `self.tools ×9`, `grep.search ×6` — an occurrence count
and NO token number — and the category breakdown arrived in a fixed
order, not by impact. The agent's own `context` tool (action=status)
returned only meter totals, no breakdown at all, so the harness could
not answer "what is filling my context, by type and by item".

This pin locks the fix, whose single source of truth is
`httpapi.context_items` + `core/context_breakdown.py`:
  * every item in every category carries {kind, count, tokens, pct};
  * per-item tokens come from the SAME counter
    (`context_engine.count_tokens`) over the item's carried content;
  * the breakdown AND every category list are sorted strictly by tokens
    descending (ties: label ascending);
  * breakdown tokens sum EXACTLY to `tokens_total` (the existing
    accounting: categories + the explicit overhead bucket == total);
  * the `context` tool's status returns the SAME breakdown object and
    its stdout digest lists categories and items with tokens;
  * the WebUI rows render the token number on the right of every item.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/e6cce48e8631_context_breakdown_per_item_tokens_sorted.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxbd-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.model import context_engine as CE  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as TL  # noqa: E402

registry._external_tools = lambda: {}

os.makedirs(S.SESSIONS_DIR, exist_ok=True)
REAL = os.path.join(TMP, "notes.md")
with open(REAL, "w", encoding="utf-8") as f:
    f.write("a real note\n")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def _sorted_desc(items):
    keys = [(-(it.get("tokens") or 0), str(it.get("label") or "")) for it in items]
    return keys == sorted(keys)


OBS_READ = "Observation for tool fs.read:\n" + "F" * 4000
OBS_SHELL = ["Observation for tool shell.exec:\n" + "S" * 2000,
             "Observation for tool shell.exec:\n" + "S" * 1200,
             "Observation for tool shell.exec:\n" + "S" * 400]
OBS_GREP = "Observation for tool grep.search:\n" + "G" * 400
OBS_SKILL = "Observation for tool skills:\n" + "K" * 2000
OBS_WEB = ("Observation for tool web.search:\n"
           "1. Foo Bar\nhttps://example.com/a\n" + "W" * 2000 + "\n"
           "2. Baz Qux\nhttps://example.org/b\n" + "W" * 200)

sid = "ctxbd1"
S.save_session({"id": sid, "title": sid, "messages": [
    {"role": "user", "content": "hi"},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % REAL},
    {"role": "user", "content": OBS_READ},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"ls"}}'},
    {"role": "user", "content": OBS_SHELL[0]},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"pwd"}}'},
    {"role": "user", "content": OBS_SHELL[1]},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"id"}}'},
    {"role": "user", "content": OBS_SHELL[2]},
    {"role": "assistant", "content": '{"tool":"grep.search","args":{"pattern":"x"}}'},
    {"role": "user", "content": OBS_GREP},
    {"role": "assistant",
     "content": '{"tool":"skills","args":{"name":"tdd"}}'},
    {"role": "user", "content": OBS_SKILL},
    {"role": "assistant", "content": '{"tool":"web.search","args":{"query":"foo"}}'},
    {"role": "user", "content": OBS_WEB},
]})

r = S.context_items(sid)
check("session available", r["available"] is True)
cats = r["categories"]

# ---- breakdown: sorted, stamped, sums exactly to the total -----------------
bd = r["breakdown"]
check("breakdown sorted strictly by tokens desc", _sorted_desc(bd), str(bd)[:200])
check("breakdown entries carry pct",
      all("pct" in b for b in bd), str(bd)[:200])
check("breakdown sums EXACTLY to tokens_total (existing accounting)",
      sum(b["tokens"] for b in bd) == r["tokens_total"],
      "%s vs %s" % (sum(b["tokens"] for b in bd), r["tokens_total"]))
# 2026-12-18 (operator): a part's pct is a share of the TOTAL ACHIEVABLE — the
# model's context WINDOW — the SAME base as the meter's own `pct`, so the parts
# sum to that headline and no part can read larger than the total. (Before, a
# pct was the share of the USED slice: they summed to 100% and contradicted the
# headline — a part at 30% beside a total of 3.6%.)
_bd_pct = sum(b["pct"] for b in bd)
if r["budget_tokens"]:
    check("breakdown pcts sum to the meter's pct (share of the window)",
          abs(_bd_pct - r["pct"]) < 2.0, "%s vs %s" % (_bd_pct, r["pct"]))
    check("no part's pct exceeds the total pct",
          all(b["pct"] <= r["pct"] + 0.2 for b in bd),
          str([(b.get("key"), b["pct"]) for b in bd])[:200])
else:
    check("breakdown pcts sum to ~100 (no window read: base = used)",
          abs(_bd_pct - 100.0) < 2.0, str(_bd_pct))

# ---- every item, every category: kind/count/tokens/pct + sorted ------------
for kind, items in cats.items():
    check("category %s: every item stamped kind/count/tokens/pct" % kind,
          all(it.get("kind") == kind and "count" in it and "tokens" in it
              and "pct" in it for it in items), str(items)[:200])
    check("category %s: items sorted by tokens desc" % kind,
          _sorted_desc(items), str([(i.get("label"), i.get("tokens")) for i in items]))

# ---- per-item tokens are the SAME counter over the carried content ---------
other = {it["label"]: it for it in cats["other"]}
check("other: shell.exec grouped with count 3",
      other.get("shell.exec", {}).get("count") == 3, str(other))
exp_shell = sum(CE.count_tokens(o) for o in OBS_SHELL)
check("other: shell.exec tokens == counter over its observations",
      other.get("shell.exec", {}).get("tokens") == exp_shell,
      "%s vs %s" % (other.get("shell.exec", {}).get("tokens"), exp_shell))
check("other: grep.search tokens == counter over its observation",
      other.get("grep.search", {}).get("tokens") == CE.count_tokens(OBS_GREP),
      str(other.get("grep.search")))
check("other: bigger tool sorts first",
      cats["other"][0]["label"] == "shell.exec", str(cats["other"])[:120])

files = {it["path"]: it for it in cats["files"]}
check("files: read file tokens == counter over the fs.read observation",
      files.get(REAL, {}).get("tokens") == CE.count_tokens(OBS_READ),
      "%s vs %s" % (files.get(REAL, {}).get("tokens"), CE.count_tokens(OBS_READ)))

skills = {it["label"]: it for it in cats["skills"]}
check("skills: loaded skill tokens == counter over the skills observation",
      skills.get("tdd", {}).get("tokens") == CE.count_tokens(OBS_SKILL),
      str(skills))

web = {it["url"]: it for it in cats["web"]}
check("web: both results carry tokens",
      web.get("https://example.com/a", {}).get("tokens", 0) > 0
      and web.get("https://example.org/b", {}).get("tokens", 0) > 0, str(web))
check("web: bigger result sorts first",
      cats["web"][0]["url"] == "https://example.com/a", str(cats["web"])[:160])

if cats["rules"]:
    check("rules: every rule file counted from its own text",
          all(it["tokens"] > 0 for it in cats["rules"]), str(cats["rules"])[:200])

# ---- the agent's context tool returns the SAME breakdown -------------------
out = TL._context({"action": "status", "session": sid}, sid)
check("context tool status ok", out.get("ok") is True, str(out)[:200])
tb = out.get("breakdown") or {}
check("context tool breakdown == panel data source (same totals)",
      tb.get("tokens_total") == r["tokens_total"]
      and tb.get("breakdown") == r["breakdown"]
      and tb.get("categories", {}).get("other") == cats["other"],
      "tool=%s panel=%s" % (tb.get("tokens_total"), r["tokens_total"]))
check("context tool stdout digest names categories and items with tokens",
      "context breakdown:" in out.get("stdout", "")
      and "shell.exec" in out.get("stdout", "")
      and "tok" in out.get("stdout", ""), out.get("stdout", "")[:300])

# ---- WebUI: every row renders its token number on the right ----------------
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"),
          encoding="utf-8") as f:
    js = f.read()
check("WebUI: _tokSpan renders tokens+pct for an item",
      "function _tokSpan(it)" in js and "_fmtTok(it.tokens)" in js)
check("WebUI: tool-output rows keep ×count AND gain the token number",
      '<span class="cn">×${it.count}</span>${_tokSpan(it)}' in js)
check("WebUI: file/skill/web rows gain the token number too",
      js.count("${_tokSpan(it)}") >= 4, str(js.count("${_tokSpan(it)}")))
with open(os.path.join(REPO, "webui", "assets", "app.css"), encoding="utf-8") as f:
    css = f.read()
check("WebUI: token number sits on the right of the row (.ctok float)",
      ".ctok" in css and "float: right" in css)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
