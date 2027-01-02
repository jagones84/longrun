#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (agent.create inherits its manager's workspace (WORKSPACE = PROJECT).) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""2300ef24132b — agent.create inherits its manager's workspace (WORKSPACE = PROJECT).

Operator (2026-12-09): *"il workspace = progetto"*. Measured before this change: 151
agents, and 20 of them sat on a `paths.WORKSPACES_DIR/<slug>` folder that showed up in
the rail as a FAKE project. The cause was `_ensure_agent_workspace(name, explicit_ws)`:
called with no workspace, it minted `WORKSPACES_DIR/<slug>` for the agent itself, so an
agent that belonged to `<repo>/../jevarium` looked like a project of its
own.

Contract pinned here:
  A  an agent created with NO workspace, whose manager (`reports_to`) sits in a REAL
     project folder, gets THAT folder — and no new `WORKSPACES_DIR/<slug>` is created;
  B  a manager who is HIMSELF on a scratch folder hands nothing down: the old
     `WORKSPACES_DIR/<slug>` fallback still answers, so no agent loses a folder;
  C  with no manager at all the fallback is unchanged, and an EXPLICIT workspace still
     wins over inheritance of any kind.

Deterministic: temp dirs, no server, no model, no network.
Run: python3 tests/acceptance/2300ef24132b_agent_create_inherits_manager_workspace.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-wsinherit-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR",
           "ROLES_DIR", "AGENTS_FILE", "TEAMS_FILE", "WORKSPACES_ROOT"):
    _v = os.path.join(TMP, _k.lower() + (".json" if _k.endswith("_FILE") else ""))
    if not _k.endswith("_FILE"):
        os.makedirs(_v, exist_ok=True)
    os.environ["LONGRUN_" + _k] = _v
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import architect as LRA   # noqa: E402
from longrun.util import paths               # noqa: E402

results = []
WS_ROOT = os.path.abspath(paths.WORKSPACES_DIR)
PROJECT = os.path.join(TMP, "my-project")     # a REAL project folder, outside WS_ROOT


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _scratch_dirs():
    """Every folder currently under WORKSPACES_DIR (the fake-project pool)."""
    try:
        return sorted(os.listdir(WS_ROOT))
    except OSError:
        return []


os.makedirs(PROJECT, exist_ok=True)

# ---- A: inherit the manager's REAL project folder --------------------------
_before = _scratch_dirs()
_mgr = LRA._agent_create({"name": "Manager One", "workspace": PROJECT})
check("A0 the manager was created on the project folder",
      _mgr.get("ok") and os.path.abspath(_mgr["workspace"]) == os.path.abspath(PROJECT),
      _mgr.get("workspace"))

_child = LRA._agent_create({"name": "Child One", "reports_to": _mgr["agent"]["id"]})
check("A1 the child was created", bool(_child.get("ok")), _child.get("error"))
check("A2 the child INHERITS the manager's project folder",
      os.path.abspath(_child.get("workspace") or "") == os.path.abspath(PROJECT),
      _child.get("workspace"))
check("A3 no new scratch folder was minted for the child",
      _scratch_dirs() == _before, (_before, _scratch_dirs()))
check("A4 the child's org record carries the inherited workspace",
      os.path.abspath(_child["agent"].get("workspace") or "") == os.path.abspath(PROJECT),
      _child["agent"].get("workspace"))

# ---- B: a manager on a SCRATCH folder hands nothing down -------------------
_before = _scratch_dirs()
_scratch_mgr = LRA._agent_create({"name": "Scratch Manager"})   # no workspace: fallback
check("B0 the scratch manager landed on the WORKSPACES_DIR fallback",
      os.path.abspath(_scratch_mgr.get("workspace") or "").startswith(WS_ROOT),
      _scratch_mgr.get("workspace"))
_mid = len(_scratch_dirs())
_sub = LRA._agent_create({"name": "Grand Child",
                          "reports_to": _scratch_mgr["agent"]["id"]})
check("B1 a scratch manager is NOT inherited — the fallback still answers",
      os.path.abspath(_sub.get("workspace") or "").startswith(WS_ROOT),
      _sub.get("workspace"))
check("B2 that sub-agent got its own fallback folder (behaviour unchanged)",
      len(_scratch_dirs()) > _mid, (_mid, _scratch_dirs()))

# ---- C: no manager -> fallback; explicit workspace still wins --------------
_before = _scratch_dirs()
_lone = LRA._agent_create({"name": "No Manager"})
check("C1 with no manager the fallback is unchanged",
      os.path.abspath(_lone.get("workspace") or "").startswith(WS_ROOT),
      _lone.get("workspace"))
check("C2 and it did create its own folder, as before",
      len(_scratch_dirs()) > len(_before), _scratch_dirs())

_other = os.path.join(TMP, "other-project")
os.makedirs(_other, exist_ok=True)
_explicit = LRA._agent_create({"name": "Explicit Child", "workspace": _other,
                               "reports_to": _mgr["agent"]["id"]})
check("C3 an EXPLICIT workspace beats the inherited one",
      os.path.abspath(_explicit.get("workspace") or "") == os.path.abspath(_other),
      _explicit.get("workspace"))

# ---- D: the source encodes the rule, not just this run --------------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
            encoding="utf-8").read()
check("D1 the helper accepts the manager's workspace",
      "def _ensure_agent_workspace(name, explicit_ws=None, mgr_ws=None)" in _src)
check("D2 it refuses to inherit a folder under WORKSPACES_DIR",
      "paths.WORKSPACES_DIR) + os.sep)" in _src)
check("D3 _agent_create resolves the manager BEFORE the workspace",
      _src.index("_mgr = None") < _src.index('ws = _ensure_agent_workspace(name, args.get("workspace")'))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
