#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (self-evolution via isolated git worktrees (real RSI, deterministic).) — pins wording/structure/call-shape in m.py; drift reddens it with the behaviour intact
"""e29550d6b75a — self-evolution via isolated git worktrees (real RSI, deterministic).

Pins the operator decision of 2026-12-03:

  * the `allow_nucleous_write` switch is the SELF-EVOLUTION switch: OFF => every
    write verb of the `evolve` tool refuses; the read verbs still work;
  * ON => the agent builds an evolutionary tree: `create` makes an experiment
    worktree on branch `evo/<name>` off a TAGGED base commit, the agent edits the
    harness INSIDE that tree, and `merge` lands it on the integration branch,
    tearing a restore tag FIRST;
  * the merge is refused on a protected branch (`master` is operator-only);
  * `merge` REFUSES a `src/longrun/` change that carries NO test change (the automated
    verification rule made deterministic), and a `commit`ed change that DOES carry one
    merges; an EMPTY change (a pure revert that restores the integration branch's own
    tree) merges without a test — there is nothing new to verify;
  * the restore tag really restores the previous configuration;
  * the agent can READ the switch in the prompt (SELF-EVOLUTION MODE: ON/OFF).

A throwaway git repository is used (`LONGRUN_EVO_REPO` + `LONGRUN_EVO_ROOT`), so the
checkout is never touched. No model, no network, no server.
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# 2026-12-29: isolate the DATA DIR before importing the registry — the live
# `data/tools.overlay.yaml` can set `evo.remote` (the operator's fork), which
# would make G1 push instead of hitting the no-remote fork rule.
import tempfile as _tf
_DATA_TMP = _tf.mkdtemp(prefix="sf-e29550d6b75a-data-")
os.environ["LONGRUN_DATA_DIR"] = _DATA_TMP
# also isolate the bootstrap config dir: `_heal_overlay` copies the live
# overlay mirror from `<config_dir>/tools.overlay.yaml.bak`.
os.environ["LONGRUN_CONFIG_DIR"] = _tf.mkdtemp(prefix="sf-e29550d6b75a-cfg-")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "webui"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "src", "longrun", "m.py"), "w") as f:
        f.write("v=1\n")
    with open(os.path.join(repo, "tests", "acceptance", "t.py"), "w") as f:
        f.write("x=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"

    from longrun.core import evolution as ev  # noqa: E402
    from longrun.tools import tools  # noqa: E402

    def call(**kw):
        kw.setdefault("action", "status")
        kw.setdefault("self", True)          # this test pins the SELF target
        return tools._evolve(kw, "e29550d6b75a")

    # ── A · the switch OFF refuses every write verb ──────────────────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "0"
    a_create = call(action="create", name="x")
    a_merge = call(action="merge", name="x")
    a_abandon = call(action="abandon", name="x")
    check("A1 with the switch OFF create/merge/abandon refuse (SELF_EVOLUTION_OFF)",
          not a_create.get("ok") and "SELF_EVOLUTION_OFF" in a_create.get("error", "")
          and not a_merge.get("ok") and "SELF_EVOLUTION_OFF" in a_merge.get("error", "")
          and not a_abandon.get("ok") and "SELF_EVOLUTION_OFF" in a_abandon.get("error", ""),
          "%s | %s" % (a_create.get("error"), a_merge.get("error")))
    a_status = call(action="status")
    check("A2 status reads the real state regardless of the switch",
          a_status.get("ok") is True and a_status.get("enabled") is False
          and a_status.get("switch") == "approvals.allow_nucleous_write")

    # ── B · the switch ON builds the evolutionary tree ───────────────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    b = call(action="create", name="probe")
    check("B1 create makes branch evo/probe + the worktree + the base tag",
          b.get("ok") and os.path.isdir(b.get("path", "")) and b.get("branch") == "evo/probe"
          and b.get("base_tag") == "evo/base-probe", b)
    check("B2 the base tag points at the recorded base commit",
          bool(b.get("base")) and _git(repo, "rev-parse", "--verify",
                                       "refs/tags/evo/base-probe").returncode == 0)
    dup = call(action="create", name="probe")
    check("B3 re-creating an existing experiment is an idempotent reuse (2026-12-29)",
          dup.get("ok") and dup.get("reused") is True and "already exists" in dup.get("stdout", ""), dup)

    with open(os.path.join(b["path"], "src", "longrun", "m.py"), "w") as f:
        f.write("v=2\n")
    with open(os.path.join(b["path"], "tests", "acceptance", "t.py"), "w") as f:
        f.write("x=2\n")
    cm = call(action="commit", name="probe", summary="bump m.py to v=2",
              changes=["src/longrun/m.py: v=1 -> v=2", "tests/acceptance/t.py: x=1 -> x=2"],
              why="prove the self-evolution loop")
    check("B4a commit writes the RECOGNISABLE structured subject evo(probe): …",
          cm.get("ok") and str(cm.get("subject", "")).startswith("evo(probe):"),
          cm.get("subject"))
    lst = call(action="list")
    check("B4 list shows the experiment with its divergence",
          any(e["name"] == "probe" and e["ahead"] == 1 for e in lst.get("experiments", [])),
          lst)
    df = call(action="diff", name="probe")
    check("B5 diff shows the change vs the base tag",
          df.get("ok") and "v=2" in df.get("diff", ""), df)
    rv = call(action="review", name="probe")
    check("B5b review reports history + files + no bad tip signal",
          rv.get("ok") and rv.get("commits") and rv.get("files_total", 0) >= 1
          and not any("tip is not" in s for s in rv.get("signals", [])), rv.get("signals"))

    # ── C · merge into the integration branch + the restore guarantee ────────
    m = call(action="merge", name="probe")
    check("C1 merge lands on the integration branch and tears a restore tag",
          m.get("ok") and str(m.get("restore", "")).startswith("evo/restore-")
          and m.get("branch") == "Experimental-Refactor", m)
    with open(os.path.join(repo, "src", "longrun", "m.py")) as f:
        merged = f.read().strip()
    check("C2 the merged code is in the integration (main) tree", merged == "v=2", merged)
    _git(repo, "reset", "--hard", m["restore"])
    with open(os.path.join(repo, "src", "longrun", "m.py")) as f:
        restored = f.read().strip()
    check("C3 the restore tag restores the PREVIOUS configuration", restored == "v=1", restored)

    ab = call(action="abandon", name="probe")
    # 2027-01-01: C3's `reset --hard` ROLLED THE MERGE BACK, so `evo/probe` has an
    # unmerged commit again — and the fail-closed abandon guard (janitor round
    # 663e606f, pin 27ad9b4700d3 §A/B) exists to refuse exactly that. Assert the
    # refusal, then land the merge and prove abandon really removes the tree.
    check("C4a abandon REFUSES a branch with unmerged commits (fail-closed)",
          not ab.get("ok") and "unmerged commit" in str(ab.get("error", "")), ab)
    call(action="merge", name="probe")
    ab = call(action="abandon", name="probe")
    check("C4 abandon removes the worktree (base tag kept as a record)",
          ab.get("ok") and not os.path.isdir(b.get("path", "")), ab)
    # F1 below defines the pre-rb configuration as v=1 — rewind this throwaway repo
    # to probe's base commit so the re-merge done for C4 does not shift it to v=2.
    _git(repo, "reset", "--hard", b["base"])

    # ── F · rollback reverts a landed merge without rewriting history ─────────
    fr = call(action="create", name="rb")
    with open(os.path.join(fr["path"], "src", "longrun", "m.py"), "w") as fh:
        fh.write("v=3\n")
    with open(os.path.join(fr["path"], "tests", "acceptance", "t.py"), "w") as fh:
        fh.write("x=3\n")
    call(action="commit", name="rb", summary="bump m.py to v=3",
         changes=["src/longrun/m.py: v=1 -> v=3", "tests/acceptance/t.py: x -> x3"],
         why="rollback proof")
    call(action="merge", name="rb")
    with open(os.path.join(repo, "src", "longrun", "m.py")) as fh:
        after_merge = fh.read().strip()
    rb = call(action="rollback", name="rb")
    with open(os.path.join(repo, "src", "longrun", "m.py")) as fh:
        after_rb = fh.read().strip()
    check("F1 rollback reverts the landed merge (previous configuration returns)",
          fr.get("ok") and after_merge == "v=3" and rb.get("ok") and after_rb == "v=1",
          "%s -> %s | %s" % (after_merge, after_rb, rb.get("error")))
    call(action="abandon", name="rb")

    # ── D · master is operator-only ──────────────────────────────────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    c2 = call(action="create", name="probe2")
    _git(repo, "checkout", "-q", "master")
    dm = call(action="merge", name="probe2")
    check("D1 the agent never merges onto master (operator-only)",
          not dm.get("ok") and "operator-only" in dm.get("error", ""), dm)
    _git(repo, "checkout", "-q", "Experimental-Refactor")
    call(action="abandon", name="probe2")
    check("D2 the experiment branch exists after create", bool(c2.get("ok")))

    # ── G · push is LOCAL by default (this repo is cloneable by anyone) ───────
    gp = call(action="create", name="pushy")
    with open(os.path.join(gp["path"], "src", "longrun", "m.py"), "w") as fh:
        fh.write("v=4\n")
    with open(os.path.join(gp["path"], "tests", "acceptance", "t.py"), "w") as fh:
        fh.write("x=4\n")
    call(action="commit", name="pushy", summary="bump m.py to v=4",
         changes=["src/longrun/m.py: v=3 -> v=4", "tests/acceptance/t.py: x -> x4"],
         why="push-rule proof")
    mp = call(action="merge", name="pushy", push=True)
    check("G1 merge+push with NO remote keeps the merge but refuses the push (fork rule)",
          mp.get("ok") and mp.get("pushed") is False
          and "fork" in str(mp.get("push_error", "")).lower(), mp.get("push_error"))
    call(action="abandon", name="pushy")

    # ── H · a NON-convention tip MERGES (2026-12-15 operator order: the evo()
    # prefix is the evolve-commit contract, not a merge requirement; a foreign
    # tip merges under the same gates) ─────────────────────────────────────
    hp = call(action="create", name="rawmsg")
    with open(os.path.join(hp["path"], "src", "longrun", "m.py"), "w") as fh:
        fh.write("v=5\n")
    with open(os.path.join(hp["path"], "tests", "acceptance", "rawmsg_test.py"), "w") as fh:
        fh.write("z=1\n")
    _git(hp["path"], "add", "tests/acceptance/rawmsg_test.py")
    _git(hp["path"], "commit", "-aqm", "hand-written message")   # NOT evo(rawmsg): …
    hm = call(action="merge", name="rawmsg")
    check("H1 merge accepts a non-evolve tip (same gates, no prefix required)",
          bool(hm.get("ok")) and bool(hm.get("merge_commit")), hm.get("error") or hm)
    call(action="abandon", name="rawmsg")

    # ── I · merge REFUSES a source change with NO test change (verify gate) ───
    ip = call(action="create", name="srconly")
    with open(os.path.join(ip["path"], "src", "longrun", "m.py"), "w") as fh:
        fh.write("v=6\n")
    call(action="commit", name="srconly", summary="bump m.py with no test",
         changes=["src/longrun/m.py: v=4 -> v=6"], why="pin the verification gate")
    im = call(action="merge", name="srconly")
    check("I1 merge refuses a src change that carries NO test change",
          not im.get("ok") and "NO test change" in im.get("error", ""), im.get("error"))
    call(action="abandon", name="srconly")

    # ── I2 · an EMPTY change (a pure revert) merges: nothing new to verify ───
    ip2 = call(action="create", name="empty")
    with open(os.path.join(ip2["path"], "src", "longrun", "m.py"), "w") as fh:
        fh.write("v=7\n")
    call(action="commit", name="empty", summary="bump m.py, then restore it",
         changes=["src/longrun/m.py: v=6 -> v=7"], why="pin the empty-change allowance")
    _git(ip2["path"], "checkout", "HEAD~1", "--", "src/longrun/m.py")
    _git(ip2["path"], "commit", "-aqm",
         "evo(empty): restore the tree — a repair that is a pure revert")
    im2 = call(action="merge", name="empty")
    check("I2 an EMPTY change (pure revert of the broken commit) merges",
          bool(im2.get("ok")) and bool(im2.get("merge_commit")),
          im2.get("error") or im2)
    call(action="abandon", name="empty")

    # ── E · the switch is READABLE in the prompt ─────────────────────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    on = ev.prompt_section_text()
    os.environ["LONGRUN_EVO_ENABLED"] = "0"
    off = ev.prompt_section_text()
    check("E1 the prompt states MODE: ON when the switch is on",
          "MODE: ON" in on and "MODE: OFF" not in on, on[:120])
    check("E2 the prompt states MODE: OFF and that the operator owns the switch",
          "MODE: OFF" in off and "operator" in off.lower(), off[:120])
    # E4 pins the 2026-12-04 fix: with MODE ON the switch IS the authorization, so the
    # agent STARTS the worktree loop itself instead of asking the operator to unblock.
    check("E4 MODE: ON states the switch is the authorization to act, not to ask",
          "operator's authorization" in on and "YOURSELF" in on, on[:400])
    from longrun.tools import registry as _reg
    check("E3 the `evo:` config block is LOADED (not dropped by the section whitelist)",
          isinstance((_reg.load_config() or {}).get("evo"), dict))

    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_ENABLED",
              "LONGRUN_EVO_BASE", "LONGRUN_EVO_MERGE"):
        os.environ.pop(k, None)

print("\n---\nv1504: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
