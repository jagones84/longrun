#!/usr/bin/env python3
"""07d55ba6d4a4 — a read whose file is now missing is itemized, not folded into the remainder

WHY: `enrich_categories` synthesized a file item from attribution only when
`os.path.isfile(key)`. A file read earlier in the session, then deleted/moved
(e.g. a temp scratch file), still carries its observation tokens in context,
but synthesis skipped it — so its tokens folded into the ONE `unitemized`
files remainder (RESIDUAL_LABELS['files']) and the Files tab could not say
WHICH file carried them. The fix itemizes every token-bearing attributed
file; a missing one is flagged `exists: False` so the UI renders it
non-clickable with a reason instead of a broken `data-open`.

Run: python3 tests/acceptance/07d55ba6d4a4_context_inspector_itemizes_a_read_whose_file_is_now_missing_instead_of_folding_it_into_the_files_remainder.py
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
GONE = os.path.join(TMP, "gone.md")  # never created: read, then vanished
KEPT = os.path.join(TMP, "kept.md")
with open(KEPT, "w", encoding="utf-8") as f:
    f.write("kept\n")
OBS_GONE = "Observation for tool fs.read:\n" + "G" * 3000
OBS_KEPT = "Observation for tool fs.read:\n" + "K" * 2000
sid = "ctxmissing1"
S.save_session({"id": sid, "title": sid, "workspace": WS, "messages": [
    {"role": "assistant", "content": '{"tool":"fs.read","args":{"path":"%s"}}' % GONE},
    {"role": "user", "content": OBS_GONE},
    {"role": "assistant", "content": '{"tool":"fs.read","args":{"path":"%s"}}' % KEPT},
    {"role": "user", "content": OBS_KEPT},
    {"role": "user", "content": "thanks"},
]})
results = []
def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))

r = S.context_items(sid)
cats = r["categories"]; tok = r["tokens"]
files = {it.get("path"): it for it in cats.get("files") or [] if it.get("path")}
check("missing file itemized with its observation tokens",
      (files.get(GONE) or {}).get("tokens") == CE.count_tokens(OBS_GONE), str(files))
check("missing file flagged exists=False",
      (files.get(GONE) or {}).get("exists") is False, str(files.get(GONE)))
check("existing file itemized and exists=True",
      (files.get(KEPT) or {}).get("tokens") == CE.count_tokens(OBS_KEPT)
      and (files.get(KEPT) or {}).get("exists") is True, str(files.get(KEPT)))
check("files items still sum EXACTLY to slice",
      sum(it.get("tokens") or 0 for it in cats.get("files") or []) == (tok.get("files") or 0),
      "%s vs %s" % (sum(it.get("tokens") or 0 for it in cats.get("files") or []), tok.get("files")))
check("no unitemized files remainder when every read is named",
      not [it for it in cats.get("files") or [] if it.get("unitemized")], str(cats.get("files")))
# WebUI: missing file renders non-clickable with a reason, never data-open
with open(os.path.join(REPO, "webui", "assets", "app", "11-context-costs.js"), encoding="utf-8") as f:
    js = f.read()
check("WebUI: exists===false branch renders a non-clickable missing row",
      "exists === false" in js and "no longer on disk" in js)
check("WebUI: missing branch precedes the data-open file branch",
      js.find("exists === false") < js.find('if (it.path) return `<button type="button" class="ctxitem" data-open='))
print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
