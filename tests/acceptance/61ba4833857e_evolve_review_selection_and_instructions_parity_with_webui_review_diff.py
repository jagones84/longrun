#!/usr/bin/env python3
"""evolve-review-parity — evolve.review reaches parity with the WebUI Review Diff.

Operator (2026-12-19): the WebUI Source panel can (a) select SEVERAL commits and
run "Review Diff" over their union/range, and (b) attach a free-form MESSAGE
(instructions) that reaches the reviewer LLM's prompt. `git.review` and
POST /api/git/review already expose both; `evolve.review` did NOT — it only
reviewed ONE named experiment (`name`) and had no `shas`, no
`instructions`/`messages` field anywhere in its schema, handler or core.

Pinned here (deterministic, mocked `improve.single_shot`, NO network):

  * `evolve` action=review with `shas` (a LIST of commits, non-adjacent)
    reviews exactly that selection through the SAME `repogit.review_ai` path
    the panel uses: the unselected commit's lines never reach the prompt;
  * `messages` (list) and `instructions` (string) both reach the reviewer
    prompt under the operator-instructions header;
  * the experiment path keeps working AND also threads `instructions` into
    its reviewer prompt;
  * neither `name` nor `shas` is a declared usage error, never a crash;
  * the registry advertises `shas`/`instructions`/`messages`/`mode` on
    `evolve.review` (fields row + namespace properties).

Run: python3 tests/acceptance/<this file>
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
          + (((" :: " + str(detail)[:300])) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _sha(root, ref="HEAD"):
    return _git(root, "rev-parse", ref).stdout.strip()


def _write(path, rel, text):
    p = os.path.join(path, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


MODEL = "openrouter:meta/muse-ember"
FAKE = {
    "overview": "Selection reviewed.",
    "focus_areas": [
        {"name": "Correctness", "findings": [
            {"severity": "warning", "path": "src/longrun/alpha.py", "line": 2,
             "message": "alpha does a thing", "suggestion": "guard it",
             "snippet": "v=2"},
        ]},
    ],
}

with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/alpha.py", "v=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c1 alpha v1")
    c1 = _sha(repo)
    _write(repo, "src/longrun/beta.py", "SECRET_BETA_LINE=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c2 beta (NOT selected)")
    c2 = _sha(repo)
    _write(repo, "src/longrun/alpha.py", "v=2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c3 alpha v2")
    c3 = _sha(repo)

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402
    from longrun.tools import tools as T  # noqa: E402
    from longrun.tools import registry as R  # noqa: E402
    from longrun.util import improve as imp  # noqa: E402

    seen = {}

    def _fake(messages, model=None, role=None, timeout=None, max_tokens=None):
        seen["role"] = role
        seen["model"] = model
        seen["messages"] = messages
        return json.dumps(FAKE), MODEL

    _orig = imp.single_shot
    imp.single_shot = _fake

    def _prompt():
        for m in (seen.get("messages") or []):
            if isinstance(m, dict) and m.get("role") == "user":
                return str(m.get("content") or "")
        return ""

    # --- 1. selection (union of commits) via the evolve tool ----------------
    out = T._evolve({"action": "review", "shas": [c1, c3],
                     "messages": ["FOCUS_MARKER_XYZ"],
                     "model": MODEL, "repo": repo}, "pin-session")
    check("selection: ok, AI mode, model reported",
          out.get("ok") is True and out.get("mode") == "ai"
          and out.get("model") == MODEL, str(out)[:250])
    got = {c.get("sha") for c in (out.get("commits") or [])}
    check("selection: exactly the selected commits are reviewed",
          got == {c1, c3}, str(got))
    p = _prompt()
    check("selection: the free MESSAGE reaches the reviewer prompt",
          "FOCUS_MARKER_XYZ" in p and "Extra instructions from the operator" in p,
          p[:250])
    check("selection: the UNSELECTED commit's lines never reach the prompt",
          "SECRET_BETA_LINE" not in p and "beta.py" not in p, p[:250])
    check("selection: AI findings are carried, tagged ai",
          any(f.get("source") == "ai" for f in (out.get("findings") or [])),
          str(out.get("findings"))[:200])

    # --- 2. `instructions` (string) is accepted too ---------------------------
    out2 = T._evolve({"action": "review", "shas": c3,
                      "instructions": "INSTR_STRING_MARKER",
                      "model": MODEL, "repo": repo}, "pin-session")
    check("selection: `instructions` string reaches the prompt",
          out2.get("ok") is True and "INSTR_STRING_MARKER" in _prompt(),
          str(out2)[:200])

    # --- 3. deterministic selection (ai:false) makes NO model call ----------
    calls = {"n": 0}

    def _count(*a, **k):
        calls["n"] += 1
        return json.dumps(FAKE), MODEL

    imp.single_shot = _count
    out3 = T._evolve({"action": "review", "shas": [c1, c3], "ai": False,
                      "repo": repo}, "pin-session")
    check("selection ai:false: deterministic review, no model call",
          out3.get("ok") is True and calls["n"] == 0
          and {c.get("sha") for c in (out3.get("commits") or [])} == {c1, c3},
          str(out3)[:200])
    imp.single_shot = _fake

    # --- 4. the experiment path also threads instructions -------------------
    r = ev.create("parity")
    check("experiment: create ok", r.get("ok") is True, str(r)[:200])
    if r.get("ok"):
        _write(r["path"], "src/longrun/alpha.py", "v=3\n")
        _write(r["path"], "tests/acceptance/t_parity.py", "1\n")
        cc = ev.commit("parity", "alpha v3", changes=["alpha v3"])
        check("experiment: commit ok", cc.get("ok") is True, str(cc)[:200])
        out4 = T._evolve({"action": "review", "name": "parity",
                          "instructions": "EVO_INSTR_MARKER",
                          "repo": repo}, "pin-session")
        check("experiment: review ok and instructions reach its prompt",
              out4.get("ok") is True and "EVO_INSTR_MARKER" in _prompt(),
              str(out4)[:200] + " || " + _prompt()[:200])
        ev.abandon("parity")

    # --- 5. neither name nor shas: declared usage error ---------------------
    out5 = T._evolve({"action": "review", "repo": repo}, "pin-session")
    check("no name, no shas: ok False with an error naming both",
          out5.get("ok") is False and "shas" in str(out5.get("error") or "")
          and "name" in str(out5.get("error") or ""), str(out5)[:200])

    imp.single_shot = _orig

    # --- 6. the registry advertises the new fields ---------------------------
    row = (R._SUBTOOL_FIELDS.get("evolve") or {}).get("review") or []
    check("registry: evolve.review fields carry shas/instructions/messages/mode",
          all(f in row for f in ("shas", "instructions", "messages", "mode")),
          str(row))
    props = ((R.TOOL_SCHEMAS if hasattr(R, "TOOL_SCHEMAS") else {})
             .get("evolve", {}).get("properties") or {})
    if not props:
        # fall back to the module-level schema dict that defines `evolve`
        import longrun.tools.registry as _reg
        src = open(_reg.__file__, encoding="utf-8").read()
        props = {k: 1 for k in ("shas", "instructions", "messages", "mode")
                 if ('"%s"' % k) in src}
    check("registry: evolve namespace properties declare the new fields",
          all(f in props for f in ("shas", "instructions", "messages", "mode")),
          str(sorted(props)))

print()
print("RESULT: %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) and results else 1)
