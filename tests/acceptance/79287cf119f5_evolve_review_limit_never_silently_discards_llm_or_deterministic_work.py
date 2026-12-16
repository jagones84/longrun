#!/usr/bin/env python3
"""79287cf119f5 — evolve.review: `limit` never silently discards work.

Operator (2026-12-16): "what is limit, will it risk to throw away all that the
LLM has done if not set correctly? if yes please take precautions."

`limit` in `evolution.review` caps the returned `files` list. The risk is not
only the cap itself but every cap around it that drops work without saying so:

  * a non-numeric / negative `limit` must never crash the review — it is
    validated and clamped, and the value used is declared;
  * the `files` list IS cut at `limit`, so the answer must declare
    `files_truncated` (and `files_total` already does);
  * the AI prompt's own caps (commits, files, added/removed lines) must be
    DECLARED to the model and back to the caller (`ai_truncated`), never a
    silently clipped diff;
  * the reader's `AI_REVIEW_MAX_FINDINGS` cap must DECLARE how many findings
    were dropped (`dropped_findings`) instead of silently discarding them;
  * a capped `limit` must never cap the AI pass itself — the model always sees
    the whole (declared) diff, so the LLM's work is never thrown away by the
    caller's `limit`.

Deterministic: a fixture repo + a mocked `improve.single_shot` (no network, no
model). Run: python3 tests/acceptance/79287cf119f5_*.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv), capture_output=True, text=True)


def _write(path, rel, text):
    p = os.path.join(path, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


MODEL = "openrouter:meta/muse-ember"

with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/helper.py", "v=1\n")
    _write(repo, "tests/acceptance/t.py", "x=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402
    from longrun.core import git_analysis as ga  # noqa: E402
    from longrun.util import improve as imp  # noqa: E402

    r = ev.create("lim")
    assert r.get("ok"), "create failed: %s" % r.get("error")
    # A change with several files, so a small `limit` really cuts `files`.
    for i in range(5):
        _write(r["path"], "src/longrun/mod%d.py" % i, "v=%d\n" % i)
    _write(r["path"], "tests/acceptance/t_lim.py", "1\n")
    c = ev.commit("lim", "add modules", changes=["add modules"])
    assert c.get("ok"), "commit failed: %s" % c.get("error")

    seen = {}


    def _fake(messages, model=None, role=None, timeout=None, max_tokens=None):
        seen["messages"] = messages
        return json.dumps({"overview": "o", "focus_areas": []}), MODEL


    _orig = imp.single_shot
    imp.single_shot = _fake

    # --- 1. a valid limit caps `files` and DECLARES the cut -----------------
    out = ev.review("lim", limit=2)
    check("limit: ok with a small limit", out.get("ok") is True, str(out)[:200])
    check("limit: `files` is capped at the limit",
          len(out.get("files") or []) == 2, str(len(out.get("files") or [])))
    check("limit: the cut is DECLARED (files_truncated + files_total)",
          out.get("files_truncated") is True and out.get("files_total") == 6,
          "files_truncated=%r files_total=%r" % (out.get("files_truncated"),
                                                 out.get("files_total")))
    check("limit: the value used is declared", out.get("limit_used") == 2,
          str(out.get("limit_used")))
    check("limit: the deterministic signals are NOT capped by `limit`",
          isinstance(out.get("signals"), list) and out.get("files_total") == 6,
          str(out.get("signals"))[:160])

    # --- 2. a limit that covers everything declares NO cut ------------------
    full = ev.review("lim", limit=400)
    check("limit: a covering limit declares files_truncated False",
          full.get("files_truncated") is False and len(full.get("files") or []) == 6,
          "files_truncated=%r n=%d" % (full.get("files_truncated"),
                                       len(full.get("files") or [])))

    # --- 3. a bad limit never crashes the review ----------------------------
    for bad in ("abc", -3, 0, None, 2.9, float("inf"), float("nan")):
        try:
            res = ev.review("lim", limit=bad)
            ok = res.get("ok") is True and isinstance(res.get("files"), list)
            detail = "ok=%r files=%r" % (res.get("ok"), len(res.get("files") or []))
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        check("limit: limit=%r never crashes and still answers" % (bad,), ok, detail)
    check("limit: a non-numeric limit falls back to the default and declares it",
          ev.review("lim", limit="abc").get("limit_used") == 200,
          str(ev.review("lim", limit="abc").get("limit_used")))
    check("limit: a negative limit is clamped to 1 and declares it",
          ev.review("lim", limit=-3).get("limit_used") == 1,
          str(ev.review("lim", limit=-3).get("limit_used")))
    check("limit: an infinite limit never crashes (OverflowError caught)",
          ev.review("lim", limit=float("inf")).get("limit_used") == 200,
          str(ev.review("lim", limit=float("inf")).get("limit_used")))

    # --- 4. `limit` never caps the AI pass ----------------------------------
    seen["messages"] = None
    ev.review("lim", limit=1)
    user_msg = ""
    for m in (seen.get("messages") or []):
        if isinstance(m, dict) and m.get("role") == "user":
            user_msg = str(m.get("content") or "")
    check("limit: the AI prompt still carries EVERY changed file (limit=1)",
          all(("mod%d.py" % i) in user_msg for i in range(5)),
          user_msg[:300])
    check("limit: the AI pass declares ai_truncated False on a small diff",
          ev.review("lim", limit=1).get("ai_truncated") is False,
          str(ev.review("lim", limit=1).get("ai_truncated")))

    # --- 4b. the diff-line cap declares ai_truncated True -------------------
    _cap_orig = ev._AI_REVIEW_MAX_LINES
    ev._AI_REVIEW_MAX_LINES = 3
    try:
        capped_diff = ev.review("lim")
    finally:
        ev._AI_REVIEW_MAX_LINES = _cap_orig
    check("limit: a capped diff declares ai_truncated True",
          capped_diff.get("ai_truncated") is True,
          "ai_truncated=%r" % (capped_diff.get("ai_truncated"),))
    check("limit: the truncated diff still answered ok with the AI pass",
          capped_diff.get("ok") is True and capped_diff.get("mode") == "ai",
          str(capped_diff)[:160])

    # --- 5. the reader's finding cap DECLARES the drop ----------------------
    big = {"overview": "o", "focus_areas": [{"name": "A", "findings": [
        {"severity": "warning", "path": "p", "line": 1, "message": "m%d" % i}
        for i in range(ga.AI_REVIEW_MAX_FINDINGS + 25)]}]}
    _ov, areas = ga.findings_from_json(big)
    kept = sum(len(a["findings"]) for a in areas)
    check("reader: the cap still bounds the findings", kept == ga.AI_REVIEW_MAX_FINDINGS,
          str(kept))
    # The reader must now also report how many it dropped, so the caller can
    # declare it instead of silently discarding the LLM's extra findings.
    _ov2, areas2, dropped = ga.findings_from_json(big, with_dropped=True)
    check("reader: the drop is COUNTED (with_dropped)",
          dropped == 25 and sum(len(a["findings"]) for a in areas2) == kept,
          "dropped=%r kept=%d" % (dropped, kept))

    imp.single_shot = lambda *a, **k: (json.dumps(big), MODEL)
    capped = ev.review("lim")
    imp.single_shot = _orig
    check("review: an over-reporting model has its drop DECLARED",
          capped.get("dropped_findings") == 25
          and len(capped.get("findings") or []) == ga.AI_REVIEW_MAX_FINDINGS,
          "dropped_findings=%r findings=%d" % (capped.get("dropped_findings"),
                                               len(capped.get("findings") or [])))
    check("review: a normal model declares dropped_findings 0",
          ev.review("lim").get("dropped_findings") == 0,
          str(ev.review("lim").get("dropped_findings")))

    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
              "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---")
print("79287cf119f5: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
