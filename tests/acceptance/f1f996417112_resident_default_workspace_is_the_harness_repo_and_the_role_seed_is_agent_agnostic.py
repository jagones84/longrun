#!/usr/bin/env python3
"""f1f996417112 — a resident's DEFAULT workspace is the harness repo, and the
shared role seed is agent-agnostic.

WHY: measured 2026-12-09 (operator: "il workspace tuo che sei la sessione telegram
deve essere di default longrun a meno che non venga modificato a posteriori, come
l architect"). A resident session was created with
`workspace = WORKSPACES_DIR/<sid>` (architect.py `_ensure_resident_record`), so the
Telegram twin ran in `/home/jagones/.longrun/workspaces/telegram` while the
Architect ran in the repo. A resident ADMINISTERS the substrate: it must not be
parked in a generated scratch folder.

Two invariants are pinned here:
  A. a FRESH resident session gets `paths.REPO_ROOT` as its workspace;
  B. a resident still sitting on the OLD generated default is MIGRATED to the repo,
     while any OTHER folder (the operator's explicit choice) is left untouched;
  C. the shared seed body names NO agent, so ONE body really serves both residents
     (`role_seeds.RESIDENTS` maps both to the same file).

Deterministic, offline: a temp data home, the real functions, no model.

Run: python3 tests/acceptance/f1f996417112_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="resident-ws-test-")
os.environ["LONGRUN_ROLES_DIR"] = os.path.join(TMP, "roles")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.util import paths                              # noqa: E402
from longrun.memory import stores                           # noqa: E402
from longrun.agent import architect as LRA                  # noqa: E402
from longrun.agent import role_seeds                        # noqa: E402

WS_DIR = paths.WORKSPACES_DIR
REPO_ROOT = paths.REPO_ROOT


def _ws_of(sid):
    return str((stores.load_session(sid) or {}).get("workspace") or "")


# --- A: a FRESH resident gets the repo --------------------------------------
sess = LRA.ensure_telegram_session()
check("A1 a fresh resident session resolves its workspace to the harness repo",
      _ws_of("telegram") == REPO_ROOT, _ws_of("telegram"))
check("A2 ... and NOT to the generated WORKSPACES_DIR/<sid> scratch folder",
      _ws_of("telegram") != os.path.join(WS_DIR, "telegram"), _ws_of("telegram"))
LRA.ensure_system_session()
check("A3 the architect resident gets the same default",
      _ws_of("architect") == REPO_ROOT, _ws_of("architect"))

# --- B: the OLD default is migrated, a custom folder is kept ----------------
d = stores.load_session("telegram") or {}
d["workspace"] = os.path.join(WS_DIR, "telegram")     # the legacy generated value
stores.save_session(d)
LRA.ensure_telegram_session()
check("B1 a resident parked on the OLD generated default is migrated to the repo",
      _ws_of("telegram") == REPO_ROOT, _ws_of("telegram"))

custom = os.path.join(TMP, "operator-chosen")
os.makedirs(custom, exist_ok=True)
d = stores.load_session("telegram") or {}
d["workspace"] = custom
stores.save_session(d)
LRA.ensure_telegram_session()
check("B2 an EXPLICIT operator folder is never overwritten by the boot default",
      _ws_of("telegram") == custom, _ws_of("telegram"))
check("B3 ... so the default is a default, not a pin", _ws_of("telegram") != REPO_ROOT,
      _ws_of("telegram"))

# A folder that no longer exists is NOT a choice: resolve_workspace must fall
# back to the global default instead of handing a dead path to every tool.
os.rmdir(custom)
from longrun.memory import rules as R                       # noqa: E402
check("B4 a deleted workspace falls back to the global default at turn time",
      R.resolve_workspace({"workspace": custom}) == R.get_workspace(),
      R.resolve_workspace({"workspace": custom}))

# --- C: ONE seed body, and it names no agent --------------------------------
fname = dict(role_seeds.RESIDENTS)
check("C1 both residents map to the SAME seed file (one truth)",
      fname.get("architect") == fname.get("telegram") and bool(fname.get("telegram")),
      fname)
body = role_seeds.seed_body("architect.md")
check("C2 the seed body is non-empty", len(body) > 500, len(body))
for banned in ("**Architect,", "Architect, the orchestrator", "You are Architect"):
    check("C3 the shared seed names no agent (%r)" % banned, banned not in body,
          [ln for ln in body.splitlines() if banned in ln][:2])
check("C4 the seed keeps the orchestrator discipline (this is what makes it the role)",
      "ORCHESTRATOR" in body.upper() and "DELEGATE" in body.upper())
check("C5 the seed carries no machine-specific agent code",
      "(A1)" not in body and "(AX)" not in body)
check("C6 the identity section is not called 'Identity' (the identity is the prompt's)",
      "## Identity and persistence" not in body)

# --- D: the Telegram FACTS still reach the twin (not lost by the shared seed) -
from longrun.model import prompt as P                       # noqa: E402
def _arch_section(sid):
    sess = stores.load_session(sid)
    return P._provider_architect(sess, REPO_ROOT, {}) or ""


tel_prompt = _arch_section("telegram")
arc_prompt = _arch_section("architect")
check("D1 the twin's prompt intro still says it is reached over Telegram",
      "over Telegram" in tel_prompt, tel_prompt[:120])
check("D2 the twin's intro still states it is NOT stateless",
      "NOT stateless" in tel_prompt)
check("D3 the Architect's own intro still names Architect",
      "You are Architect" in arc_prompt)
check("D4 the two intros are NOT identical (each keeps its own facts)",
      tel_prompt != arc_prompt)

print()
print("%d/%d %s" % (sum(RESULTS), len(RESULTS),
                    "PASS" if all(RESULTS) else "FAIL"))
sys.exit(0 if all(RESULTS) else 1)
