#!/usr/bin/env python3
"""a75436e05000 — ONE `evolve` tool, two targets; a conflict is HARMONISED in the worktree.

Operator decision 2026-12-05: the worktree controller was `selfevolve` (harness-only).
It is now the GENERIC `evolve`: by DEFAULT it evolves the ACTIVE WORKSPACE repo (any
codebase), and `self:true` selects the harness ITSELF (gated by the operator switch).
A merge conflict is no longer a dead end — `rebase{resolve:true}` leaves it OPEN in the
worktree, `continue` finishes it once the files are harmonised, `abort` gives up.

Pins:
  A  the tool is registered as `evolve` (and the old `selfevolve` name is gone);
  B  `resolve_target` : SELF is switch-gated, GENERIC targets a workspace repo and is not;
  C  a generic cycle END-TO-END (create -> commit -> merge) lands on the repo's own branch;
  D  a CONFLICT: rebase{resolve:true} leaves it open + names the file; `continue` refuses
     while a marker remains; after harmonising it finishes and TAGS `merged/<name>`; `abort` restores;
  E  the built-in prompt carries the GENERAL `## Git workflow` rule (operator's point 1)
     and the `evolve` section still renders MODE: ON/OFF.

Throwaway git repos under a temp data home; no model, no network, no server.
Run: python3 tests/acceptance/a75436e05000_evolve_generic_self_conflict.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-1638-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
# A NON-git workspace so the default (no `repo`) generic target is exercised as refused
# and the resolver never falls back to the real checkout.
os.environ["LONGRUN_WORKSPACE"] = os.path.join(_TMP, "data")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _mk_repo(path):
    os.makedirs(path, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    with open(os.path.join(path, "f.txt"), "w") as f:
        f.write("base\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "base")
    return path


from longrun.core import evolution as ev          # noqa: E402
from longrun.tools import registry as reg         # noqa: E402
from longrun.core import server as _server        # noqa: E402,F401
from longrun.model import prompt as P             # noqa: E402

try:
    # ── A · the tool is `evolve`; `selfevolve` is gone ────────────────────────
    check("A1 the `evolve` tool schema is registered",
          bool(reg.tool_spec("evolve")))
    check("A2 the retired `selfevolve` name is no longer a tool",
          not any(str(t.get("name", "")).startswith("selfevolve") for t in reg.catalog()))
    sub = {t.get("name") for t in reg.catalog()}
    check("A3 continue + abort are advertised subtools",
          {"evolve.continue", "evolve.abort"} <= sub)

    # ── B · resolve_target: SELF gated, GENERIC not ──────────────────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "0"
    t_self_off = ev.resolve_target(True)
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    t_self_on = ev.resolve_target(True)
    check("B1 SELF target is gated by the operator switch",
          t_self_off.get("self") is True and t_self_off.get("enabled") is False
          and t_self_on.get("enabled") is True)
    os.environ.pop("LONGRUN_EVO_ENABLED", None)

    repo = _mk_repo(os.path.join(_TMP, "ws"))
    t_gen = ev.resolve_target(False, repo=repo)
    check("B2 GENERIC target = the workspace repo, ungated",
          t_gen.get("self") is False and t_gen.get("repo") == repo
          and t_gen.get("enabled") is True and t_gen.get("merge_branch") == "main",
          t_gen)
    check("B3 a non-git workspace is refused with a clear reason",
          ev.resolve_target(False, repo=os.path.join(_TMP, "data")).get("error"))

    # the AGENT-FACING path: the handler honours an explicit `repo` (ANY checkout, even
    # outside the current workspace) and the CALLING SESSION's own workspace.
    from longrun.tools import tools as _tt           # noqa: E402
    from longrun.memory import stores as _stores     # noqa: E402
    h = _tt._evolve({"action": "status", "repo": repo, "self": False}, "sess-x")
    check("B4 the handler targets an explicit `repo` (any checkout)",
          h.get("ok") and h.get("repo") == repo, h)
    ws2 = _mk_repo(os.path.join(_TMP, "ws2"))
    _stores.save_session({"id": "sess-ws2", "workspace": ws2, "messages": []})
    h2 = _tt._evolve({"action": "status", "self": False}, "sess-ws2")
    check("B5 the handler targets the CALLING SESSION's workspace",
          h2.get("ok") and h2.get("repo") == ws2, h2)

    # ── C · a generic cycle end-to-end (create -> commit -> merge) ───────────
    c = ev.create("gen", self_flag=False, repo=repo)
    check("C1 create makes the worktree + base tag on the workspace repo",
          c.get("ok") and os.path.isdir(c.get("path", ""))
          and c.get("branch") == "evo/gen" and c.get("base_tag") == "evo/base-gen", c)
    with open(os.path.join(c["path"], "f.txt"), "w") as f:
        f.write("changed by the experiment\n")
    cm = ev.commit("gen", "change f.txt", changes=["f.txt"], why="generic cycle",
                   self_flag=False, repo=repo)
    check("C2 commit writes the recognisable evo(gen): subject",
          cm.get("ok") and str(cm.get("subject", "")).startswith("evo(gen):"), cm)
    m = ev.merge("gen", self_flag=False, repo=repo)
    with open(os.path.join(repo, "f.txt")) as f:
        landed = f.read()
    check("C3 merge lands on the workspace branch (no SELF test gate)",
          m.get("ok") and landed == "changed by the experiment\n", m.get("error") or landed)
    ev.abandon("gen", self_flag=False, repo=repo)

    # ── D · a CONFLICT is harmonised in the worktree, never abandoned ────────
    d = ev.create("cf", self_flag=False, repo=repo)
    with open(os.path.join(d["path"], "f.txt"), "w") as f:
        f.write("experiment side\n")
    ev.commit("cf", "experiment edit", changes=["f.txt"], why="conflict setup",
              self_flag=False, repo=repo)
    # advance the target branch so the experiment is behind + conflicts on f.txt
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("mainline side\n")
    _git(repo, "commit", "-aqm", "mainline edit")
    # Operator 2026-12-08: a `merge` conflict must send the agent to the DEFAULT remedy —
    # merge the target INTO the branch — with REBASE as the EXCEPTION, never "rebase first".
    mc = ev.merge("cf", self_flag=False, repo=repo)
    _h = mc.get("hint") or ""
    check("D0 a merge conflict hint sends you to MERGE the target in (rebase is the exception)",
          mc.get("ok") is False and "MERGING the target INTO it" in _h
          and "REBASE is the EXCEPTION" in _h, mc.get("error") or _h)
    rb = ev.rebase("cf", resolve=True, self_flag=False, repo=repo)
    check("D1 rebase{resolve:true} leaves the conflict OPEN and names the file",
          rb.get("ok") is False and rb.get("pending") is True
          and "f.txt" in (rb.get("conflicts") or []), rb)
    # a marker still present -> `continue` must REFUSE
    with open(os.path.join(d["path"], "f.txt"), "w") as f:
        f.write("<<<<<<< HEAD\nmainline side\n=======\nexperiment side\n>>>>>>> evo\n")
    cont0 = ev.continue_op("cf", self_flag=False, repo=repo)
    check("D2 continue refuses while a conflict marker remains",
          cont0.get("ok") is False and cont0.get("pending") is True, cont0)
    # harmonise BOTH intents (keep both lines) -> continue finishes
    with open(os.path.join(d["path"], "f.txt"), "w") as f:
        f.write("mainline side\nexperiment side\n")
    cont = ev.continue_op("cf", self_flag=False, repo=repo)
    check("D3 continue finishes the rebase once harmonised",
          cont.get("ok") is True and cont.get("head"), cont)
    # Operator 2026-12-08: a rebase linearises and HIDES the branch, so `evolve rebase`
    # MUST leave a `merged/<name>` tag at the new tip — provenance never vanishes.
    tag_sha = _git(repo, "rev-parse", "refs/tags/merged/cf").stdout.strip()
    check("D6 the rebase auto-tags `merged/<name>` at the new tip",
          bool(cont.get("head")) and tag_sha.startswith(str(cont.get("head"))), tag_sha)
    ev.merge("cf", self_flag=False, repo=repo)
    with open(os.path.join(repo, "f.txt")) as f:
        merged = f.read()
    check("D4 the harmonised file reached the branch (both intents kept)",
          merged == "mainline side\nexperiment side\n", merged)
    ev.abandon("cf", self_flag=False, repo=repo)

    # ── D5 · abort restores the pre-operation state ──────────────────────────
    e = ev.create("ab", self_flag=False, repo=repo)
    with open(os.path.join(e["path"], "f.txt"), "w") as f:
        f.write("ab side\n")
    ev.commit("ab", "ab edit", changes=["f.txt"], why="abort setup",
              self_flag=False, repo=repo)
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("main moved\n")
    _git(repo, "commit", "-aqm", "move main for abort")
    ev.rebase("ab", resolve=True, self_flag=False, repo=repo)
    ab = ev.abort_op("ab", self_flag=False, repo=repo)
    check("D5 abort clears the open conflict (nothing to continue)",
          ab.get("ok") is True and ab.get("aborted") == "rebase"
          and ev.continue_op("ab", self_flag=False, repo=repo).get("ok") is False, ab)
    ev.abandon("ab", self_flag=False, repo=repo)

    # ── E · the prompt carries the GENERAL git-workflow rule + the section ────
    rendered = P.render_sections() or ""
    # 2026-12-29: the mandatory gitevolve skill is a REFERENCE now, not an embedded
    # body (see 01e1125f766f) — read the skill file too, so E5 still measures the
    # rule the model receives (same pattern as 164f062b5106).
    try:
        with open(os.path.join(REPO, "skills", "core", "gitevolve", "SKILL.md"),
                  encoding="utf-8") as _f:
            rendered = rendered + "\n" + _f.read()
    except OSError:
        pass
    check("E1 the built-in prompt carries the general `## Git workflow` rule",
          "## Git workflow" in rendered and "HARMONISE" in rendered)
    # 2026-12-08 (operator: the NORM is an AUDITED controlled merge, not fy: "se vedere i
    # rami mi costa inefficienza … la norma sarebbe il merge controllato da audit"): the
    # prompt now states an audited `--no-ff` merge as the default and REBASE as the
    # exception (tag `merged/<branch>`), replacing the old "rebase onto the target" wording.
    check("E2 the prompt states the audited-merge / isolate discipline (--no-ff, rebase exception)",
          "Integrate ONE branch at a time" in rendered and "git merge --no-ff" in rendered
          and "REBASE is the EXCEPTION" in rendered)
    check("E5 the built-in rule states the one-writer / dirty-tree discipline",
          "ONE writer per checkout" in rendered and "another writer" in rendered
          and "ISOLATE in a linked worktree" in rendered)
    sec = ev.prompt_section_text()
    check("E3 the evolve section renders the SELF switch (MODE: ON/OFF) + self:true",
          ("MODE: ON" in sec or "MODE: OFF" in sec) and "self:true" in sec, sec[:200])
    check("E4 the section states conflicts are HARMONISED + the continue/abort flow",
          "HARMONISED" in sec and "continue{name}" in sec and "abort{name}" in sec)
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n---\nv1638: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
