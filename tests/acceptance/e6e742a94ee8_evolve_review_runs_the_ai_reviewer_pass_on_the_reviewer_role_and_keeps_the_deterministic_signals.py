#!/usr/bin/env python3
"""e6e742a94ee8 — evolve.review is now an AI review on the reviewer role.

Operator (2026-12-16): evolve.review was a model-free GitLens-level review; it
must now be the AI review subroutine producing the relevant FINDINGS, using the
currently selected model in the WebUI (i.e. the `reviewer` role in
config/routing.local.yaml — the same seam the Source panel uses), and any
error shall be declared by the tool.

Pinned here:

  * `evolution.review(name)` by default runs ONE `reviewer`-role call through
    the existing `git_analysis.ask_reviewer` seam (which resolves
    `routing.role_model("reviewer")` in `improve.single_shot`) and returns
    `overview` + `focus_areas` + `findings` (each `source="ai"`, carrying its
    `focus` area) alongside the deterministic `signals`/`blame`/`impact`;
  * the model that ran is reported (`model`); a model failure is DATA —
    `ok` stays True, `ai_error` is set, and the deterministic signals still
    answer (never a hidden crash, never an empty review);
  * `review(name, ai=False)` makes NO model call — the internal merge gate
    stays deterministic and cheap;
  * a bad severity / empty message from the model is dropped (the same
    tolerant reader the Source panel uses).

Deterministic: a fixture repo + a mocked `improve.single_shot` (no network,
no model). Run: python3 tests/acceptance/e6e742a94ee8_*.py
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
FAKE = {
    "overview": "The change adds a helper. Risk: no error handling on the new path.",
    "focus_areas": [
        {"name": "Correctness", "findings": [
            {"severity": "warning", "path": "src/longrun/helper.py", "line": 2,
             "message": "the new helper swallows errors", "suggestion": "raise instead",
             "snippet": "return None"},
            {"severity": "bogus", "path": "x", "line": 1,
             "message": "bad severity — must be dropped"},
            {"severity": "warning", "path": "", "line": 0, "message": ""},
        ]},
    ],
}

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
    from longrun.util import improve as imp  # noqa: E402

    r = ev.create("ai")
    assert r.get("ok"), "create failed: %s" % r.get("error")
    _write(r["path"], "src/longrun/helper.py", "v=1\ndef helper():\n    return None\n")
    _write(r["path"], "tests/acceptance/t_ai.py", "1\n")
    c = ev.commit("ai", "add helper", changes=["add helper"])
    assert c.get("ok"), "commit failed: %s" % c.get("error")

    seen = {}


    def _fake(messages, model=None, role=None, timeout=None, max_tokens=None):
        seen["role"] = role
        seen["model"] = model
        seen["messages"] = messages
        return json.dumps(FAKE), MODEL


    _orig = imp.single_shot
    imp.single_shot = _fake

    # --- 1. the AI pass runs on the reviewer role ---------------------------
    out = ev.review("ai")
    check("review: ok with the AI pass in `ai` mode",
          out.get("ok") is True and out.get("mode") == "ai", str(out)[:200])
    check("review: the call ran on the `reviewer` role",
          seen.get("role") == "reviewer", str(seen.get("role")))
    check("review: no explicit model override (the WebUI-selected reviewer pin resolves)",
          seen.get("model") is None, str(seen.get("model")))
    check("review: the model that ran is reported",
          out.get("model") == MODEL, str(out.get("model")))
    check("review: the model's OVERVIEW is carried",
          "helper" in (out.get("overview") or ""), str(out.get("overview"))[:120])
    check("review: the focus areas are carried",
          [a["name"] for a in (out.get("focus_areas") or [])] == ["Correctness"],
          str(out.get("focus_areas")))
    finds = out.get("findings") or []
    ai_f = [f for f in finds if f.get("source") == "ai"]
    check("review: the model's findings are tagged `ai` with their FOCUS area",
          ai_f and all(f.get("focus") == "Correctness" for f in ai_f), str(finds))
    check("review: an AI finding carries its suggested fix",
          any(f.get("suggestion") == "raise instead" for f in ai_f))
    check("review: a bad severity and an empty message are DROPPED",
          all(f.get("severity") in ("critical", "warning", "suggestion") for f in finds)
          and all(f.get("message") for f in finds), str(finds))
    user_msg = ""
    for m in (seen.get("messages") or []):
        if isinstance(m, dict) and m.get("role") == "user":
            user_msg = str(m.get("content") or "")
    check("review: the prompt carries the changed file",
          "src/longrun/helper.py" in user_msg, user_msg[:200])

    # --- 2. the deterministic half still answers ----------------------------
    check("review: the deterministic signals still answer",
          isinstance(out.get("signals"), list) and "files" in out and "blame" in out
          and "impact" in out, str(sorted(out.keys())))
    check("review: the verdict still comes from the deterministic signals",
          out.get("verdict") in ("ok", "attention"), str(out.get("verdict")))
    check("review: ai_error is empty on success", out.get("ai_error") == "",
          str(out.get("ai_error")))

    # --- 3. a model failure is DATA, the signals still answer ---------------
    def _boom(*a, **k):
        raise RuntimeError("no api key")

    imp.single_shot = _boom
    fail = ev.review("ai")
    check("review: a model EXCEPTION sets ai_error and keeps ok True",
          fail.get("ok") is True and fail.get("ai_error"),
          str(fail.get("ai_error"))[:120])
    check("review: on a model failure the deterministic signals still answer",
          isinstance(fail.get("signals"), list) and "files" in fail,
          str(sorted(fail.keys())))
    check("review: on a model failure there are no AI findings",
          not [f for f in (fail.get("findings") or []) if f.get("source") == "ai"],
          str(fail.get("findings")))

    # --- 4. ai=False makes NO model call (the merge gate stays cheap) -------
    calls = {"n": 0}

    def _count(*a, **k):
        calls["n"] += 1
        return json.dumps(FAKE), MODEL

    imp.single_shot = _count
    det = ev.review("ai", ai=False)
    check("review(ai=False): makes NO model call", calls["n"] == 0,
          "calls=%d" % calls["n"])
    check("review(ai=False): the deterministic review still answers",
          det.get("ok") is True and isinstance(det.get("signals"), list)
          and det.get("mode") != "ai", str(det)[:200])

    # --- 5. anything raising inside the AI pass is DECLARED, never a crash --
    out_ga = sys.modules.get("longrun.core.git_analysis")
    import longrun.core.git_analysis as _ga_mod  # noqa: E402

    def _ga_boom(*a, **k):
        raise ValueError("boom in the reader")

    _ask_orig = _ga_mod.ask_reviewer
    _ga_mod.ask_reviewer = _ga_boom
    try:
        crash = ev.review("ai")
    finally:
        _ga_mod.ask_reviewer = _ask_orig
        imp.single_shot = _orig
    check("review: an exception in the AI pass is DECLARED as ai_error, ok stays True",
          crash.get("ok") is True and "ValueError" in str(crash.get("ai_error") or ""),
          str(crash.get("ai_error"))[:160])
    check("review: on that exception the AI findings are empty and signals intact",
          not crash.get("findings") and isinstance(crash.get("signals"), list),
          str(crash.get("findings"))[:120])

    # --- 6. malformed model output is DATA (ai_error), never a crash --------
    imp.single_shot = lambda *a, **k: ("prose, no json at all", MODEL)
    bad = ev.review("ai")
    imp.single_shot = _orig
    check("review: an unparseable model answer sets ai_error and keeps ok True",
          bad.get("ok") is True and bad.get("ai_error")
          and not bad.get("findings"), str(bad.get("ai_error"))[:160])

    # --- 7. the diff parser: `++` content, multi-hunk line numbers ----------
    _write(r["path"], "src/longrun/helper.py",
           "v=1\ndef helper():\n    return None\n")
    _write(r["path"], "src/longrun/plus.py",
           "a = 1\nb = 2\n++counter\n# unchanged\nc = 3\nd = 4\n++other\n")
    cc = ev.commit("ai", "add plus file", changes=["add plus file"])
    assert cc.get("ok"), "commit failed: %s" % cc.get("error")
    added, removed, truncated = ev._evo_diff_lines("evo/base-ai..evo/ai")
    texts = [t for _p, _l, t in added]
    check("diff parse: a line starting with `++` is KEPT as content",
          "++counter" in texts and "++other" in texts, str(texts)[:200])
    check("diff parse: the line numbers track the real file order",
          [ln for p, ln, t in added if t == "++counter"] == [3]
          and [ln for p, ln, t in added if t == "++other"] == [7],
          str([(ln, t) for _p, ln, t in added])[:200])
    check("diff parse: nothing was truncated on a small change", truncated is False)

    # --- 8. an empty diff does NOT spend a model call -----------------------
    res_empty = ev.create("empty")
    assert res_empty.get("ok"), "create empty failed"
    _write(res_empty["path"], "notes.md", "one line\n")
    ce = ev.commit("empty", "add prose only", changes=["add prose only"])
    assert ce.get("ok"), "commit empty failed: %s" % ce.get("error")
    spent = {"n": 0}
    imp.single_shot = lambda *a, **k: (spent.__setitem__("n", spent["n"] + 1)
                                       or json.dumps(FAKE), MODEL)
    # notes.md HAS an added line, so the AI pass runs; force the empty case by
    # pointing at a branch whose diff adds no TEXT line (binary only).
    _write(res_empty["path"], "blob.bin", "\x00\x01\x02")
    _git(res_empty["path"], "add", "-A")
    _git(res_empty["path"], "commit", "-qm", "evo(empty): binary only")
    _git(res_empty["path"], "tag", "evo/base-empty2", "HEAD~1")
    _git(res_empty["path"], "branch", "evo/empty2", "HEAD")
    import longrun.core.evolution as _evo_mod  # noqa: E402
    _tag_before = _evo_mod._branch_exists("evo/empty2")
    spent["n"] = 0
    res2 = _evo_mod.review("empty2") if _tag_before else {"ok": False}
    imp.single_shot = _orig
    check("review: a diff with no TEXT lines makes NO model call",
          spent["n"] == 0 and (res2.get("ai_error") or ""),
          "calls=%d ai_error=%r" % (spent["n"], res2.get("ai_error")))

    imp.single_shot = _orig
    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
              "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---")
print("e6e742a94ee8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
