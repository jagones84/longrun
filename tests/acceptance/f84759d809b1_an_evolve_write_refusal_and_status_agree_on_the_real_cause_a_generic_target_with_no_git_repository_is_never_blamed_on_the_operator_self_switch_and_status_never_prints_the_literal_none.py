#!/usr/bin/env python3
"""f84759d809b1 — an `evolve` refusal and `status` must agree on the REAL cause.

THE defect of 2026-12-18, pinned. The operator merged a branch while the
self-evolution switch was ON and was answered:

    SELF_EVOLUTION_OFF: merge needs the operator's self-evolution switch ...

while `evolve{status}` printed `enabled:false` AND the literal string "None" for
every branch/root. The true cause was neither: the call used the DEFAULT target
(`self:false`) = the active workspace, which was not a git checkout, so
`resolve_target` returned `{self:false, repo:"", enabled:false, error:"no git
repository ..."}`. `_refused()` blamed the operator's switch for ANY disabled
target, and `status()` stringified the target's missing values (`str(None)`).

Pins:
  A  a GENERIC target with NO repo: a write verb's refusal names the git-repo
     cause and NEVER says SELF_EVOLUTION_OFF; `status` agrees — enabled:false,
     self:false, a `reason` carrying the SAME cause, and no literal "None";
  B  a SELF target with the switch OFF: the refusal STILL says SELF_EVOLUTION_OFF
     and `status.reason` names the operator switch (the switch wording is kept
     where it is TRUE — this must not be weakened into a generic message);
  C  a SELF target with the switch ON: `status` reports enabled:true and an empty
     `reason` (no false OFF).

Deterministic and offline: env seams only (`LONGRUN_EVO_ENABLED` is the test
switch seam; `LONGRUN_WORKSPACE` points at a NON-git folder). No model, no
network, no server, no real checkout touched.
Run: python3 tests/acceptance/f84759d809b1_..._none.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-evo-truth-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
# A NON-git workspace: the DEFAULT (no `repo`) generic target must resolve to "no repo".
os.environ["LONGRUN_WORKSPACE"] = os.path.join(_TMP, "data")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(_TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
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
from longrun.tools import tools as _tt            # noqa: E402

try:
    # ── A · GENERIC target with NO repo: the REAL cause, never the switch ─────
    os.environ.pop("LONGRUN_EVO_ENABLED", None)
    t_gen = ev.resolve_target(False, repo=os.path.join(_TMP, "data"))
    check("A0 a non-git workspace resolves a generic target with an error",
          t_gen.get("self") is False and t_gen.get("enabled") is False
          and bool(t_gen.get("error")), t_gen)

    refused = _tt._evolve({"action": "merge", "name": "x", "self": False}, "sess")
    check("A1 the write refusal does NOT blame the operator switch",
          refused.get("ok") is False
          and "SELF_EVOLUTION_OFF" not in str(refused.get("error", "")), refused)
    check("A2 it names the git-repository cause instead",
          "git repository" in str(refused.get("error", "")).lower(),
          refused.get("error"))

    st = _tt._evolve({"action": "status", "self": False}, "sess")
    check("A3 status AGREES with the refusal (enabled false, self false, same reason)",
          st.get("ok") is True and st.get("enabled") is False
          and st.get("self") is False
          and str(st.get("reason", "")) == str(t_gen.get("error")), st)
    check("A4 status.reason NEVER says SELF_EVOLUTION_OFF here",
          "SELF_EVOLUTION_OFF" not in str(st.get("reason", "")), st.get("reason"))
    check("A5 status prints NO literal \"None\" for a missing branch/root",
          all(str(st.get(k)) != "None"
              for k in ("merge_branch", "base_branch", "worktrees_root")),
          {k: st.get(k) for k in ("merge_branch", "base_branch", "worktrees_root")})

    # ── B · SELF target, switch OFF: the switch wording is KEPT (it is true) ──
    repo = _mk_repo(os.path.join(_TMP, "ws"))
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ENABLED"] = "0"
    r_self_off = _tt._evolve({"action": "merge", "name": "x", "self": True}, "sess")
    check("B1 with the switch OFF a SELF write still refuses with SELF_EVOLUTION_OFF",
          r_self_off.get("ok") is False
          and "SELF_EVOLUTION_OFF" in str(r_self_off.get("error", "")), r_self_off)
    st_off = _tt._evolve({"action": "status", "self": True}, "sess")
    check("B2 status (SELF, OFF) names the operator switch as the reason",
          st_off.get("enabled") is False and st_off.get("self") is True
          and str(ev._FLAG) in str(st_off.get("reason", "")), st_off)

    # ── C · SELF target, switch ON: status agrees ON, no false OFF ────────────
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    st_on = _tt._evolve({"action": "status", "self": True}, "sess")
    check("C1 status (SELF, ON) reports enabled true and an empty reason",
          st_on.get("enabled") is True and st_on.get("reason") == "", st_on)
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

print("\n---\nf84759d809b1: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
