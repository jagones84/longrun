#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — docs freshness contract (arch_staleness stamp threshold): reads docs stamps via the script; a stale doc reddens it by design
"""spec-c (points 4/5/7/8/11) — arch-staleness tool, stamps, inventory, orient-first.

Deterministic: no server, no model, no network. The git-distance leg uses the
repo's own history (stamp == HEAD at refresh time, so distance is small).
Run: python3 tests/acceptance/c41a9e07b3d5_arch_staleness_and_prompt_orienting.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.harness.checks import arch_staleness as A  # noqa: E402

# ---- checker (pure): stale / fresh / missing-stamp / unknown -----------------
_doc = {"threshold": 20, "files": [
    {"path": "a.md", "stamp_commit": "abc", "stamp_date": "2026-01-01"},
    {"path": "b.md", "stamp_commit": "def", "stamp_date": "2026-01-01"},
    {"path": "c.md", "stamp_commit": "", "stamp_date": ""}],
    "commits_since": {"a.md": 21, "b.md": 20, "c.md": None}}
_out = A.audit(_doc)
check("checker: over-threshold file is stale", _out["files"][0]["verdict"] == "stale")
check("checker: at-threshold file is fresh", _out["files"][1]["verdict"] == "fresh")
check("checker: missing stamp is its own verdict", _out["files"][2]["verdict"] == "missing-stamp")
check("checker: overall verdict is stale", _out["verdict"] == "stale")
check("checker: never raises on empty doc", A.audit({})["verdict"] == "no-files")
check("checker: default threshold is 20", A.audit({"files": []})["threshold"] == 20)

# ---- config: one home for threshold + file set -------------------------------
import yaml  # noqa: E402
_cfg = yaml.safe_load(open(os.path.join(REPO, "config", "docs.yaml")))["arch_staleness"]
check("config/docs.yaml carries the threshold", _cfg["threshold_commits"] == 20)
_files = _cfg["files"]
check("config lists ARCHITECTURE.md + the 5 diagram files", len(_files) == 6
      and "docs/ARCHITECTURE.md" in _files
      and "docs/diagrams/longrun-architecture-inventory.html" in _files)

# ---- stamps: every file in the set carries one --------------------------------
import re  # noqa: E402
for rel in _files:
    text = open(os.path.join(REPO, rel), encoding="utf-8", errors="replace").read(20000)
    check(f"stamp present: {rel}", bool(re.search(r"arch-stamp: commit=[0-9a-f]+ date=\d{4}-\d{2}-\d{2}", text)))

# ---- tool, live on this repo ---------------------------------------------------
_r = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "arch_staleness.py")],
                    capture_output=True, text=True, cwd=REPO)
check("tool exits fresh (0) on the stamped tree", _r.returncode == 0, _r.stdout[-200:])
check("tool prints a per-file verdict", "docs/ARCHITECTURE.md" in _r.stdout)

# ---- ARCHITECTURE.md: tech-spec declaration + complete inventory ---------------
_doc_text = open(os.path.join(REPO, "docs", "ARCHITECTURE.md"), encoding="utf-8").read()
check("ARCHITECTURE.md declares it IS the technical spec (no separate SPEC doc)",
      "no separate `TECHNICAL*`/`SPEC*` document" in _doc_text)
_missing = []
for dirpath, _, names in os.walk(os.path.join(REPO, "src", "longrun")):
    for n in names:
        if n.endswith(".py") and n != "__init__.py" and n not in _doc_text:
            _missing.append(n)
check("inventory covers every src/longrun module", not _missing, _missing[:5])
for n in os.listdir(os.path.join(REPO, "scripts")):
    if os.path.isfile(os.path.join(REPO, "scripts", n)):
        check(f"inventory covers scripts/{n}", n in _doc_text)

# ---- skill ---------------------------------------------------------------------
_skill = os.path.join(REPO, "skills", "core", "architecture-docs", "SKILL.md")
check("core skill architecture-docs exists", os.path.isfile(_skill))
_stext = open(_skill, encoding="utf-8").read() if os.path.isfile(_skill) else ""
check("skill covers both scopes + the stamp + the tool",
      all(s in _stext for s in ("ARCHITECTURE.md", "Archify", "arch-stamp", "arch_staleness")))

# ---- prompts: orient-first (general + Longrun) and dedup -----------------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"), encoding="utf-8").read()
check("prompt: orient-first for ANY codebase", "Before modifying ANY codebase" in _src)
check("prompt: Longrun-specific pointer to ARCHITECTURE + diagrams",
      "`docs/ARCHITECTURE.md` + `docs/diagrams/`" in _src)
check("prompt: canonical ARCHITECTURE-FIRST line kept (f312 pin)",
      # 2026-12-29 (operator-ordered prompt halving): "the harness itself" was
      # condensed to "the harness"; the architecture-first rule survives.
      "`docs/ARCHITECTURE.md` FIRST" in _src and "BEFORE any change to the harness" in _src)
from longrun.agent import prompts as _P  # noqa: E402
check("dedup: mandatory-skills text lives ONCE (identity), SKILLS_POLICY points",
      "read `repo-orientation`" in _P.SYSTEM_PROMPT
      and "read `repo-orientation`" not in _P.SKILLS_POLICY
      and "canonical in the identity section" in _P.SKILLS_POLICY)
check("dedup: task-list 're-shown' sentence lives ONCE (TASK_POLICY side)",
      _src.count("is re-shown every turn") <= 1 and "MOST IMPORTANT" in _src)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
