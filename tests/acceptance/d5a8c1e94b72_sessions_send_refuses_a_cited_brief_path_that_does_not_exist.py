#!/usr/bin/env python3
"""d5a8c1e94b72 — sessions.send refuses a cited brief path that does not exist.

WHY (autodebug 20261229-2310): A25's delegation said "Read the full brief at
.longrun/scratch/J45.1-fanout-hint-brief.md" and NO such file existed anywhere
(scratch is gitignored, so a brief written in one checkout never travels to a
linked worktree). The engineer rebuilt the spec from the short message.

Pin: _missing_brief_paths names cited-but-absent brief paths; sessions.send
refuses BEFORE delivery with the cause named; an existing path and a plain
message pass; a file the peer is asked to CREATE is not a citation.

Run: python3 tests/acceptance/d5a8c1e94b72_sessions_send_refuses_a_cited_brief_path_that_does_not_exist.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
_tmp = tempfile.mkdtemp(prefix="sf-brief2310-")
os.environ["LONGRUN_DATA_DIR"] = _tmp
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")

from longrun.tools import tools as T  # noqa: E402

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail and not ok else ""))

# helper: cited-but-absent is named
miss = T._missing_brief_paths("Read the full brief at .longrun/scratch/J45.1-fanout-hint-brief.md now")
check("a cited scratch brief that is absent is named missing", any("J45.1" in m for m in miss), miss)
miss2 = T._missing_brief_paths("the brief at docs/nope-2310.md has the details")
check("a 'brief at <path>' citation that is absent is named", any("nope-2310" in m for m in miss2), miss2)

# helper: existing path passes
os.makedirs(os.path.join(_tmp, ".longrun", "scratch"), exist_ok=True)
real = os.path.join(_tmp, ".longrun", "scratch", "real-brief.md")
open(real, "w").write("brief\n")
check("an existing cited brief is not reported missing",
      T._missing_brief_paths("Read .longrun/scratch/real-brief.md", workspace=_tmp) == [])

# helper: no citation -> nothing
check("a plain message cites nothing", T._missing_brief_paths("please fix the parser") == [])
check("an empty message cites nothing", T._missing_brief_paths("") == [])

# the send door refuses BEFORE delivery, cause named
src = open(os.path.join(REPO, "src/longrun/tools/tools.py"), encoding="utf-8").read()
check("the send branch guards on _missing_brief_paths before delivery",
      "_miss = _missing_brief_paths(_text)" in src
      and "missing_brief_paths" in src
      and src.index("_missing_brief_paths(_text)") < src.index("_delivery.send(_tgt"))
check("the refusal names the fix (fix the path or inline the brief)",
      "carry the brief INLINE" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
