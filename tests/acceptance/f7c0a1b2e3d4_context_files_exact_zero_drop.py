#!/usr/bin/env python3
"""f7c0a1b2e3d4 — context panel lists EXACTLY what is in context (no 0-token items).

WHY: the operator's screenshot (2026-12-16, live session at 262k tokens)
showed the Files tab listing `001_grep.search.txt` … `005_grep.search.txt`
at `0 tok · 0%` under a "Files 49" badge. Root cause, measured on the live
session (c3481bce7b5c: 69 zero-token items across all categories):

  * Item DISCOVERY in `httpapi.context_items` is mention-based: it scans
    the retained transcript for path-like strings that exist on disk
    (`_RX_PATH` + `_record_file`), URLs (`_RX_URL`), skill names and tool
    calls. A mention is enough to be listed.
  * Item ATTRIBUTION (`core/context_breakdown.attribute_items`) is
    observation-based: a file earns tokens only from an fs.read/write/edit
    observation paired to its path.
  * `agent.offload_observation` deliberately keeps big tool outputs OUT
    of context: a grep.search dump is written to
    data/offload/<session>/NNN_grep.search.txt and the transcript carries
    only a compact reference ("FULL OUTPUT FILE: <path>" + preview). The
    mention scan registers that path as a File; attribution is 0 because
    the content is NOT in context (only the reference is, and its tokens
    belong to grep.search under Other). Same for badge URLs inside a read
    file, and tools whose observation a compaction already dropped.

FIX (operator's spec: the panel shows exactly what is in context):
`enrich_categories` drops every item that attributes 0 tokens, before the
lists are capped and counted — so the tab badges (the list lengths /
`counts`) equal the number of listed items, and every listed item carries
tokens > 0. `context_items` recomputes from the retained transcript on
every call, so after a compaction the dropped content vanishes from the
lists too — this pin proves it with the REAL compactor
(`context_engine.compact`) and with a summary that still MENTIONS the
dropped file/tool (a mention must not resurrect an item).

Deterministic, no live server, no network.
Run: python3 tests/acceptance/f7c0a1b2e3d4_context_files_exact_zero_drop.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxexact-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.model import context_engine as CE  # noqa: E402
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}

os.makedirs(S.SESSIONS_DIR, exist_ok=True)

REAL = os.path.join(TMP, "notes.md")
with open(REAL, "w", encoding="utf-8") as f:
    f.write("a real note\n")
OFFLOAD = os.path.join(TMP, "offload", "001_grep.search.txt")
os.makedirs(os.path.dirname(OFFLOAD), exist_ok=True)
with open(OFFLOAD, "w", encoding="utf-8") as f:
    f.write("G" * 9000 + "\n")   # the offloaded dump EXISTS on disk…

BADGE = "https://img.shields.io/badge/tests-blue.svg"
OBS_READ = ("Observation for tool fs.read:\n" + "F" * 4000 +
            "\nsee " + BADGE + " for status\n")          # …badge rides INSIDE a read
OBS_OFFLOAD_REF = (
    "Observation for tool grep.search: output is LARGE (9001 chars, 40 lines) "
    "and was saved to a file so it does not flood your context.\n"
    "FULL OUTPUT FILE: %s\n" % OFFLOAD + "G" * 300)      # …but only a REFERENCE is carried
OBS_WEB = ("Observation for tool web.search:\n"
           "1. Foo Bar\nhttps://example.com/a\n" + "W" * 2000)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def _no_zeros(r):
    return all((it.get("tokens") or 0) > 0
               for items in r["categories"].values() for it in items)


def _counts_match(r):
    return all(r["counts"].get(k) == len(v) for k, v in r["categories"].items())


# ---------------------------------------------------------------- session A
sid = "ctxexact1"
S.save_session({"id": sid, "title": sid, "messages": [
    {"role": "user", "content": "hi"},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % REAL},
    {"role": "user", "content": OBS_READ},
    {"role": "assistant", "content": '{"tool":"grep.search","args":{"pattern":"x"}}'},
    {"role": "user", "content": OBS_OFFLOAD_REF},
    {"role": "assistant", "content": '{"tool":"web.search","args":{"query":"foo"}}'},
    {"role": "user", "content": OBS_WEB},
    # a tool CALL whose observation never landed / was dropped:
    {"role": "assistant", "content": '{"tool":"python.run","args":{"code":"pass"}}'},
]})

r = S.context_items(sid)
check("A: session available", r["available"] is True)
check("A: no zero-token item in ANY category", _no_zeros(r),
      str({k: [(i.get("label"), i.get("tokens")) for i in v if not i.get("tokens")]
           for k, v in r["categories"].items()}))
check("A: badge counts == listed items in every category", _counts_match(r),
      str(r["counts"]))

files = {it["path"]: it for it in r["categories"]["files"]}
check("A: genuinely read file listed with its real tokens",
      files.get(REAL, {}).get("tokens") == CE.count_tokens(OBS_READ),
      str(files))
check("A: offloaded grep dump NOT listed as a file (content not in context)",
      OFFLOAD not in files, str(list(files)))
other = {it["label"]: it for it in r["categories"]["other"]}
check("A: grep.search itself IS listed under Other (its reference rides in context)",
      other.get("grep.search", {}).get("tokens") == CE.count_tokens(OBS_OFFLOAD_REF),
      str(other))
check("A: tool call with no carried observation NOT listed",
      "python.run" not in other, str(list(other)))
web = {it["url"]: it for it in r["categories"]["web"]}
check("A: fetched web result listed with tokens",
      web.get("https://example.com/a", {}).get("tokens", 0) > 0, str(web))
check("A: badge URL merely mentioned inside a read NOT listed as web",
      BADGE not in web, str(list(web)))
check("A: breakdown still sums EXACTLY to tokens_total",
      sum(b["tokens"] for b in r["breakdown"]) == r["tokens_total"],
      "%s vs %s" % (sum(b["tokens"] for b in r["breakdown"]), r["tokens_total"]))

# ------------------------------------------------- session B: REAL compaction
BIG_READ = "Observation for tool fs.read:\n" + "F" * 16000
BIG_SHELL = "Observation for tool shell.exec:\n" + "S" * 12000
msgs_b = [
    {"role": "user", "content": "start"},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % REAL},
    {"role": "user", "content": BIG_READ},
    {"role": "assistant", "content": '{"tool":"shell.exec","args":{"command":"ls"}}'},
    {"role": "user", "content": BIG_SHELL},
    {"role": "user", "content": "thanks"},
    {"role": "assistant", "content": "done"},
]
sid_b = "ctxexact2"
S.save_session({"id": sid_b, "title": sid_b, "messages": msgs_b})
rb = S.context_items(sid_b)
check("B: before compaction the read file and shell.exec are listed",
      any(it["path"] == REAL for it in rb["categories"]["files"])
      and any(it["label"] == "shell.exec" for it in rb["categories"]["other"]),
      str(rb["counts"]))

compacted, stats = CE.compact(msgs_b, budget_tokens=300, keep_recent=2, force=True)
check("B: real compactor shrank the transcript",
      stats["input_tokens"] > 300 and CE._msgs_tokens(compacted) < stats["input_tokens"],
      str(stats))
sid_b2 = "ctxexact2c"
S.save_session({"id": sid_b2, "title": sid_b2, "messages": compacted})
rc = S.context_items(sid_b2)
check("B: after compaction tokens_total shrank accordingly",
      0 < rc["tokens_total"] < rb["tokens_total"],
      "%s -> %s" % (rb["tokens_total"], rc["tokens_total"]))
check("B: after compaction still no zero-token items, counts match",
      _no_zeros(rc) and _counts_match(rc), str(rc["counts"]))
# The extractive summary inlines only a ~200-char head of each old message
# inside a "compacted" system block — the observations no longer exist as
# carried content, so both items must be GONE (not zero-listed, not kept).
check("B: shell.exec observation compacted away -> item GONE from Other",
      not any(it["label"] == "shell.exec" for it in rc["categories"]["other"]),
      str(rc["categories"]["other"]))
check("B: fs.read observation compacted away -> file GONE from Files",
      not any(it["path"] == REAL for it in rc["categories"]["files"]),
      str(rc["categories"]["files"]))

# -------------------------------------- session C: a surviving MENTION is not
# content — a summary/prose text that names the file, the tool and the
# offload path must not resurrect any of them.
sid_c = "ctxexact3"
S.save_session({"id": sid_c, "title": sid_c, "messages": [
    {"role": "user", "content":
     "Summary of earlier work: I read %s, ran shell.exec twice, and a big "
     "grep result was saved to %s for later." % (REAL, OFFLOAD)},
    {"role": "assistant", "content": "Noted."},
]})
rd = S.context_items(sid_c)
check("C: mention-only file NOT listed", not rd["categories"]["files"],
      str(rd["categories"]["files"]))
check("C: mention-only tool NOT listed", not rd["categories"]["other"],
      str(rd["categories"]["other"]))
check("C: counts are zero where nothing is carried",
      rd["counts"].get("files") == 0 and rd["counts"].get("other") == 0,
      str(rd["counts"]))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
