#!/usr/bin/env python3
"""6ce34837122b — canonical updating procedure exists and is indexed.

WHY (J166.2, verifier-corrected proposal): the update procedure was
scattered across README/CLI/OPERATIONS/gitevolve/restart_verify with no
canonical home, and the one pointer that named it (`AGENTS.md` runbooks)
dangled. `docs/UPDATING.md` now sequences pull -> restart-decision ->
idle-proof -> restart -> prove-live. This pin locks the doc AND every
index pointer to it, so the procedure cannot silently un-index again
(measured 2026-12-26: UPDATING.md existed on trunk while the README
Documentation table had no row for it).

Contract:
  A  docs/UPDATING.md exists and carries every required step: pull
     Experimental-Refactor (ff-only), restart-needed table (src/config
     yes; webui disk-served yet counts in code_loaded), idle-proof
     (BOTH /api/chat/live and /api/tools/running, one at a time),
     restart (harness.restart agents / systemctl operator), prove-live
     (restart_verify.py 4/4 + forge.py status + ActiveEnterTimestamp +
     service.resume read-back)
  B  README Documentation table has a docs/UPDATING.md row
  C  OPERATIONS rule 10 harmonises with CONTRIBUTING + gitevolve
     (evolve.merge onto Experimental-Refactor, one branch at a time,
     pointer to UPDATING.md; no stale wording)
  D  AGENTS.md points at docs/UPDATING.md and names no docs/runbooks tree
  E  README prose carries the webui/code_loaded correction

Deterministic: file reads only. Run: python3 tests/acceptance/6ce34837122b_*.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


_upd_path = os.path.join(REPO, "docs", "UPDATING.md")
check("A0 docs/UPDATING.md exists", os.path.isfile(_upd_path))
UPD = _read("docs/UPDATING.md") if os.path.isfile(_upd_path) else ""
README = _read("README.md")
OPS = _read("docs/OPERATIONS.md")
AGENTS = _read("AGENTS.md")

# ---- A) the canonical procedure carries every required step -----------------
check("A1 pull step: Experimental-Refactor ff-only, never master",
      "git pull --ff-only origin Experimental-Refactor" in UPD
      and "Never pull `master`" in UPD)
check("A2 restart table: src/** and config/** need a service restart",
      "`src/**` | service restart" in UPD and "`config/**` | service restart" in UPD)
check("A3 webui: disk-served reload yet counts in code_loaded",
      "`webui/**`" in UPD and "code_loaded" in UPD
      and "restart_verify.py" in UPD)
check("A4 idle-proof: BOTH gates, one at a time, never chained",
      "/api/chat/live" in UPD and "/api/tools/running" in UPD
      and "one at a time" in UPD)
check("A5 restart: harness.restart for agents, systemctl for operator",
      "harness.restart" in UPD
      and "systemctl --user restart longrun.service" in UPD)
check("A6 prove-live: restart_verify 4/4 + forge status + ActiveEnterTimestamp",
      "restart_verify.py" in UPD and "forge.py status" in UPD
      and "ActiveEnterTimestamp" in UPD)
check("A7 prove-live: service.resume recovery record read back",
      "service.resume" in UPD)

# ---- B) README Documentation table indexes it -------------------------------
_docs = README.split("## Documentation", 1)[-1]
check("B1 README Documentation table has a docs/UPDATING.md row",
      re.search(r"\| \[docs/UPDATING\.md\]\(docs/UPDATING\.md\) \|", _docs) is not None)

# ---- C) OPERATIONS rule 10 harmonised ---------------------------------------
_rule10 = OPS.split("## The worktree is shared", 1)[-1]
check("C1 rule 10 lands via evolve.merge onto Experimental-Refactor",
      "evolve.merge" in _rule10 and "Experimental-Refactor" in _rule10)
check("C2 rule 10: one branch integrates at a time, integrator restarts",
      "One branch integrates at a time" in _rule10)
check("C3 rule 10 points at the canonical UPDATING.md",
      "docs/UPDATING.md" in _rule10)

# ---- D) AGENTS pointer fixed -------------------------------------------------
check("D1 AGENTS.md points at docs/UPDATING.md as canonical",
      "docs/UPDATING.md" in AGENTS and "canonical" in AGENTS)
check("D2 AGENTS.md names no docs/runbooks tree as existing",
      "there is no" in AGENTS and "docs/runbooks/" in AGENTS)

# ---- E) README prose correction ----------------------------------------------
check("E1 README carries the webui/code_loaded correction",
      "counts as runtime code for" in README and "code_loaded" in README)
check("E2 README prose points at docs/UPDATING.md",
      "[`docs/UPDATING.md`](docs/UPDATING.md)" in README)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
