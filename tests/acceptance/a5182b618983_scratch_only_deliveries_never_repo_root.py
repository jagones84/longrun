#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (deliveries/scratch NEVER at repo root (dirty-checkout recurrence fix).) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""a5182b618983 — deliveries/scratch NEVER at repo root (dirty-checkout recurrence fix).

WHY (J53 incident, verified): agents fs.wrote delivery/report files at the
shared-checkout root (FIX-DELIVERY-FINAL.md etc.); guard_git blocks git
mutations but not fs.write, so the trunk went dirty with untracked root files.
The scratch rule existed for scratch but never named deliveries/reports or an
end-of-turn sweep. This pin locks: (1) system prompt carries the explicit
scratch-only delivery rule + git status start-vs-end sweep; (2) core skill
`gitevolve` carries the same rule in its Product-only section; (3) .gitignore
covers runtime-generated `.mcp-gateway/`; (4) the fs.write gate refuses a NEW
file at the workspace root (operator turns exempt, existing tracked files
editable, worktree roots judged by their own root).

Deterministic: temp workspace, no server, no model, no network.
Run: python3 tests/acceptance/a5182b618983_scratch_only_deliveries_never_repo_root.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A) system prompt carries the rule -------------------------------------
_prompts = open(os.path.join(REPO, "src/longrun/agent/prompts.py"), encoding="utf-8").read()
check("A1 prompt: deliveries/reports/summary NEVER at repo root",
      "Deliveries, reports and summaries are scratch" in _prompts)
check("A2 prompt: deliveries go ONLY to scratch",
      "<workspace>/.longrun/scratch/` only" in _prompts)
check("A3 prompt: untracked outside scratch at turn end is a defect",
      "a dirty shared checkout is a defect" in _prompts)
check("A4 prompt: git status --short start vs end sweep",
      "`git status --short` (start vs end)" in _prompts)

# ---- B) core skill gitevolve carries the same rule --------------------------
_skill = open(os.path.join(REPO, "skills/core/gitevolve/SKILL.md"), encoding="utf-8").read()
check("B1 gitevolve: fs.write to shared-checkout root paths is forbidden",
      "`fs.write` to shared-checkout root paths is forbidden" in _skill)
check("B2 gitevolve: deliveries = scratch only",
      "deliveries = scratch only" in _skill)
check("B3 gitevolve: end-of-turn git status sweep mandatory",
      "end-of-turn `git status` sweep" in _skill)

# ---- C) .gitignore covers runtime-generated .mcp-gateway/ ------------------
_gi = open(os.path.join(REPO, ".gitignore"), encoding="utf-8").read()
check("C1 .gitignore ignores .mcp-gateway/", ".mcp-gateway/" in _gi.splitlines())

# ---- D) fs.write gate: no NEW file at workspace root ------------------------
TMP = tempfile.mkdtemp(prefix="rootguard-")
_gw = os.path.join(REPO, "src/longrun/util/fswrite.py")
_src = open(_gw, encoding="utf-8").read()
check("D0 fswrite exposes the root-write guard",
      "def guard_new_root_write" in _src)
if "def guard_new_root_write" in _src:
    sys.path.insert(0, os.path.join(REPO, "src"))
    os.environ["LONGRUN_DATA_DIR"] = TMP
    from longrun.util import fswrite as FW  # noqa: E402
    os.makedirs(os.path.join(TMP, ".git"), exist_ok=True)  # a git checkout root
    _root_file = os.path.join(TMP, "DELIVERY.md")
    _scratch_file = os.path.join(TMP, ".longrun/scratch/DELIVERY.md")
    _nested_file = os.path.join(TMP, "docs/notes.md")
    check("D1 guard refuses a NEW file at workspace root",
          FW.guard_new_root_write(_root_file, TMP) is False)
    check("D2 guard allows scratch paths",
          FW.guard_new_root_write(_scratch_file, TMP) is True)
    check("D3 guard allows nested non-root paths",
          FW.guard_new_root_write(_nested_file, TMP) is True)
    open(_root_file, "w").write("existing\n")
    check("D4 guard allows EDITING an existing root file",
          FW.guard_new_root_write(_root_file, TMP) is True)
    check("D5 guard allows paths outside the workspace root",
          FW.guard_new_root_write("/tmp/elsewhere.md", TMP) is True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
