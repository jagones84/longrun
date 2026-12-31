#!/usr/bin/env python3
"""8029d61c3854 — context files category itemizes reads of files no longer on disk

WHY: measured on session A25 (0f3d55228d16): files slice = 39,615 tok over
11 items, ONE row `File reads — not split by file` = 27,491 tok (69%),
unitemized:true. Root cause: `attribute_items()` attributes 39,390 tok;
27,266 sit on paths that no longer exist on disk (pruned linked worktrees,
a renamed autodebug .md). `enrich_categories()` synthesized a file item
ONLY `if os.path.isfile(key)`, so every vanished path was skipped and its
tokens fell to `reconcile_categories()`'s remainder. That label lies: the
share IS attributed per file — the observation is still in the transcript
and still carried in context; only the file on disk is gone.

THE RULE: attribution is observation-based truth. A files attribution key
with tokens>0 MUST become a real item even when the path no longer exists,
marked `exists: False` (on-disk file items carry `exists: True`). The
unitemized remainder keeps only the TRULY unattributed share. Invariants:
sum(items) == slice for every itemized category, no zero-token item.
WebUI: a missing file must NOT render as a clickable `data-open` button;
it renders as a plain row explaining the file is no longer on disk.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/8029d61c3854_context_files_category_itemizes_reads_of_files_no_longer_on_disk_instead_of_folding_them_into_the_unitemized_remainder.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-ctxmissing-")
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
# A file that EXISTS on disk and is read.
REAL = os.path.join(WS, "real.md")
with open(REAL, "w", encoding="utf-8") as f:
    f.write("real note\n")
# A path that does NOT exist on disk (e.g. a pruned linked worktree).
MISSING = os.path.join(TMP, "gone", "pruned-worktree", "vanished.md")
assert not os.path.isfile(MISSING)

OBS_REAL = "Observation for tool fs.read:\n" + "R" * 2000
OBS_MISSING = "Observation for tool fs.read:\n" + "M" * 4000

sid = "ctxmissing1"
S.save_session({"id": sid, "title": sid, "workspace": WS, "messages": [
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % REAL},
    {"role": "user", "content": OBS_REAL},
    {"role": "assistant",
     "content": '{"action":"tool","tool":"fs.read","args":{"path":"%s"}}' % MISSING},
    {"role": "user", "content": OBS_MISSING},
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

# Invariant: files items sum EXACTLY to the slice.
fsum = sum(it.get("tokens") or 0 for it in cats.get("files") or [])
check("files: items sum EXACTLY to the slice", fsum == (tok.get("files") or 0),
      "items=%s slice=%s items=%s" % (fsum, tok.get("files"),
      [(i.get("label") or i.get("path"), i.get("tokens"), i.get("exists"),
        i.get("unitemized")) for i in cats.get("files") or []]))
check("no zero-token item anywhere",
      all((it.get("tokens") or 0) > 0 for items in cats.values() for it in items))

files = {it.get("path"): it for it in cats["files"] if it.get("path")}
# The missing file MUST be itemized with its tokens, marked exists:False.
miss = files.get(MISSING)
check("files: missing-on-disk read is a real item (not folded to remainder)",
      miss is not None and not miss.get("unitemized"), str(cats["files"]))
check("files: missing item carries its observation tokens",
      (miss or {}).get("tokens") == CE.count_tokens(OBS_MISSING),
      "%s vs %s" % ((miss or {}).get("tokens"), CE.count_tokens(OBS_MISSING)))
check("files: missing item marked exists is False",
      miss is not None and miss.get("exists") is False, str(miss))
# The on-disk file carries exists:True (coherent shape: always present).
real = files.get(REAL)
check("files: on-disk item marked exists is True",
      real is not None and real.get("exists") is True, str(real))
check("files: on-disk item tokens == its observation",
      (real or {}).get("tokens") == CE.count_tokens(OBS_REAL), str(real))
# The truly unattributed share (if any) is the ONLY thing in the remainder:
# its tokens must NOT include the missing file's observation.
rem = [it for it in cats["files"] if it.get("unitemized")]
check("files: remainder does not carry the missing file's tokens",
      all(it.get("tokens") != CE.count_tokens(OBS_MISSING) for it in rem)
      and (not rem or rem[0].get("tokens", 0) < CE.count_tokens(OBS_MISSING)),
      str(rem))

# ---- WebUI: missing-file branch exists and is not a data-open button ----
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"),
          encoding="utf-8") as f:
    js = f.read()
check("WebUI: missing-file branch checks it.exists === False",
      "exists" in js and "=== false" in js)
# The missing branch must explain why (no longer on disk / still in context).
check("WebUI: missing-file row explains the file is no longer on disk",
      "no longer on disk" in js)
check("WebUI: unitemized row behaviour unchanged",
      "it.unitemized" in js)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
