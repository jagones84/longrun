#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (Source Control: AI review passes can be DELETED, one by one and in bulk.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""c65798fe57f5 — Source Control: AI review passes can be DELETED, one by one and in bulk.

Operator (2026-12-16): *"questi messaggi che vedi nel review panel sono rimasti hard
coded… l'AI review la fa ma quelli vecchi sono rimasti… non si possono più cancellare.
Ogni volta che c'è un problema mi devo tenere gli errori per sempre nella web UI."*

Measured on the real store the same day: the persisted analysis for the longrun repo
held 8 stacked AI passes — 1 succeeded (openrouter:z-ai/glm-5.3) and 7 were frozen
`HTTPError: HTTP Error 401: Unauthorized` from the revoked-key hours. The blob
(`git_analysis.live_*`, `blob.reviewRuns`, newest first) could be saved whole or
cleared whole — NO path removed ONE pass, and no path removed only the failed ones.

Pinned here:
  * `git_analysis.live_delete_run(repo, when)` removes exactly the pass whose
    `when` matches (the run's stable id — the ms timestamp it was stacked with);
    a `when` that does not exist is an honest miss (`ok` False, `missing` True),
    never a silent success;
  * `git_analysis.live_clear_failed_runs(repo)` removes every pass carrying an
    `ai_error` and leaves the succeeded ones untouched, reporting the count;
  * both ride the SAME API the panel uses: `POST /api/git/live` with
    `{run_delete: <when>}` / `{runs_clear_failed: true}` (`git_live_save`), and the
    HTTP route maps a missing pass to a real 404;
  * the rest of the blob (review, compare, plan, marks) is untouched by a run edit,
    and `saved_at` is bumped so another device hydrates the edited copy;
  * the panel draws a per-pass delete (✕) and a "Clear failed" action, wired to
    those verbs (SPA source).

Deterministic, no server, no network. Run:
python3 tests/acceptance/c65798fe57f5_git_ai_review_passes_delete_one_pass_and_clear_failed_passes_from_the_persisted_analysis.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMP = tempfile.mkdtemp(prefix="sf-runsdel-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A          # noqa: E402
from longrun.core import git_analysis as GA    # noqa: E402

# The panel target is THIS checkout: the workspace fence in `_git_target` admits
# the harness checkout, and DATA_DIR is redirected to TMP above, so the persisted
# store the pin writes is a throwaway one — never the operator's real analysis.
TARGET = REPO

OK_RUN = {"msgs": ["is harmonized in codebase?"], "model": "openrouter:z-ai/glm-5.3",
          "overview": "a real review", "focus": ["Docs"], "ai_error": "", "when": 111111}
BAD_RUN = {"msgs": ["is harmonized in codebase?"], "model": "",
           "overview": "", "focus": [],
           "ai_error": "HTTPError: HTTP Error 401: Unauthorized", "when": 222222}
BAD_RUN2 = dict(BAD_RUN, when=333333)

blob = {"review": {"ok": True, "repo": TARGET}, "compare": None,
        "reviewRuns": [dict(OK_RUN), dict(BAD_RUN), dict(BAD_RUN2)],
        "plan": None, "readPath": "", "reviewView": True,
        "viewed": {}, "excluded": {}, "instr": "", "cmpInstr": "", "saved_at": 1}

r = A.git_live_save({"repo": TARGET, "blob": blob})
check("seed save ok", r.get("ok") is True, r)
r = A.git_live({"repo": TARGET})
runs = (r.get("blob") or {}).get("reviewRuns") or []
check("seed lists 3 passes", len(runs) == 3, runs)

# 1) Clear-failed: both 401 passes go, the succeeded one stays.
r = A.git_live_save({"repo": TARGET, "runs_clear_failed": True})
check("clear-failed ok", r.get("ok") is True, r)
check("clear-failed removed 2", r.get("removed") == 2, r)
r = A.git_live({"repo": TARGET})
runs = (r.get("blob") or {}).get("reviewRuns") or []
check("one pass left", len(runs) == 1, runs)
check("the survivor is the succeeded pass",
      bool(runs) and runs[0].get("when") == 111111 and not runs[0].get("ai_error"), runs)
check("the rest of the blob survived the edit",
      ((r.get("blob") or {}).get("review") or {}).get("ok") is True, r.get("blob"))
check("saved_at bumped so other devices hydrate the edit",
      (r.get("blob") or {}).get("saved_at", 0) > 1, (r.get("blob") or {}).get("saved_at"))

# 2) Delete the last pass by its stable id.
r = A.git_live_save({"repo": TARGET, "run_delete": 111111})
check("delete-one ok", r.get("ok") is True and r.get("removed") == 1, r)
r = A.git_live({"repo": TARGET})
runs = (r.get("blob") or {}).get("reviewRuns") or []
check("no passes left", runs == [], runs)

# 3) Deleting what does not exist is an honest miss, not a silent success.
r = A.git_live_save({"repo": TARGET, "run_delete": 999999})
check("delete-missing is not ok", r.get("ok") is False, r)
check("delete-missing is flagged missing (route maps it to 404)",
      r.get("missing") is True, r)

# 4) The storage functions answer the same way when called directly.
# Tombstones (cef6eac277ec): a plain re-save of the SAME `when` ids is
# filtered as a stale resurrection. This section used to re-seed the deleted
# ids after live_clear, relying on the clear dropping the tombstones with
# the file; since 2026-12-21 (35434e002a95 (d)) live_clear PRESERVES the
# tombstones — a deletion survives itself — so the re-seed uses FRESH ids
# (555555/666666): the section still tests the storage verbs directly,
# and the old ids staying dead is exactly the new contract.
GA.live_clear(TARGET)
GA.live_save(TARGET, dict(blob, reviewRuns=[dict(OK_RUN, when=555555),
                                            dict(BAD_RUN, when=666666)]))
r = GA.live_clear_failed_runs(TARGET)
check("storage clear-failed removes 1", r.get("ok") is True and r.get("removed") == 1, r)
r = GA.live_delete_run(TARGET, 555555)
check("storage delete-one removes it", r.get("ok") is True and r.get("removed") == 1, r)
r = GA.live_delete_run(TARGET, 424242)
check("storage delete-missing is a miss", r.get("ok") is False and r.get("missing") is True, r)

# 5) The HTTP route turns a missing pass into a real 404, and the panel offers both
#    actions wired to the verbs above (SPA source).
api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
check("route maps a missing pass to 404",
      'res.get("missing")' in api_src and "404" in api_src, "api_v02 route")
spa = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
           encoding="utf-8").read()
check("panel draws a per-pass delete", "data-git-run-del" in spa, "20-git.js")
check("panel draws a clear-failed action", "data-git-runs-clear-failed" in spa, "20-git.js")
check("panel posts run_delete", "run_delete" in spa, "20-git.js")
check("panel posts runs_clear_failed", "runs_clear_failed" in spa, "20-git.js")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
