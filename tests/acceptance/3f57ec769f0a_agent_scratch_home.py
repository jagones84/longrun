#!/usr/bin/env python3
"""3f57ec769f0a — the agent's scratch has ONE home: `<workspace>/.longrun/scratch` (2026-12-06).

Operator: *"l'agente longrun farà i codici di test in ws/.longrun/scratch"*. Three
things must hold for that folder to be usable AND stay put:

  A  the write-guard ALLOWS a write into `<ws>/.longrun/scratch/` (it is not Nucleous);
  B  the guard STILL refuses a write into `<ws>/.longrun/rules/` (the prompt surface);
  C  `workspace_state_dir` LEAVES `.longrun/scratch/` in the workspace while it adopts
     the other legacy `.longrun/` entries;
  D  the built-in prompt names the folder, so the agent knows where its scratch goes.

Deterministic: isolated dirs, no model, no network, no server.
Run: python3 tests/acceptance/3f57ec769f0a_agent_scratch_home.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-v1687-")
os.environ["LONGRUN_DATA_HOME"] = _TMP
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(_TMP, "projects")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import matrix_guard as G  # noqa: E402
from longrun.util import paths  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


# ── A/B · the guard boundary ────────────────────────────────────────────────
SCRATCH = os.path.join(REPO, ".longrun", "scratch", "probe.py")
RULES = os.path.join(REPO, ".longrun", "rules", "09-evil.md")
check("A1 a write into <ws>/.longrun/scratch is NOT Nucleous (allowed)",
      G.is_nucleous_path(SCRATCH, repo_root=REPO) is False, SCRATCH)
check("B1 a write into <ws>/.longrun/rules is STILL Nucleous (refused)",
      G.is_nucleous_path(RULES, repo_root=REPO) is True, RULES)

# ── C · adoption leaves scratch in place ────────────────────────────────────
ws = os.path.join(_TMP, "ws")
os.makedirs(os.path.join(ws, ".longrun", "scratch"), exist_ok=True)
with open(os.path.join(ws, ".longrun", "scratch", "probe.py"), "w", encoding="utf-8") as f:
    f.write("# scratch\n")
with open(os.path.join(ws, ".longrun", "state.json"), "w", encoding="utf-8") as f:
    f.write("{}")
dest = paths.workspace_state_dir(ws)
check("C1 the legacy state is still adopted",
      os.path.isfile(os.path.join(dest, "state.json"))
      and not os.path.isfile(os.path.join(ws, ".longrun", "state.json")), dest)
check("C2 .longrun/scratch STAYS in the workspace",
      os.path.isfile(os.path.join(ws, ".longrun", "scratch", "probe.py")))

# ── D · the prompt names the folder ─────────────────────────────────────────
from longrun.model import prompt as P  # noqa: E402

rendered = P.render_sections(None, ws=REPO) or ""
if not isinstance(rendered, str):
    rendered = "\n\n".join(str(x) for x in rendered)
check("D1 the built-in prompt names `.longrun/scratch` for the agent",
      ".longrun/scratch" in rendered)

print("\n---")
ok = sum(results)
print("3f57ec769f0a: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
