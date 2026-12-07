#!/usr/bin/env python3
"""645c211d6e86 (RED) — the skill trust baseline and the policy hit ledger are not
agent-writable.

Two top-level data-home RECORD files are read LIVE by the harness but were not
in the store deny:
  * `data/skills.digests.json` (`memory/skills.py`, `LONGRUN_SKILLS_DIGESTS`) is the
    P2 skill TRUST BASELINE: `verify_skill_digests` / `audit_skills` compare each
    installed `SKILL.md`'s sha256 against it and report the `changed` set. An agent
    that could rewrite the baseline would defeat the very tamper check it exists for
    (install a modified skill, then re-stamp the baseline so nothing is `changed`).
    The baseline is written IN-PROCESS by the installer (`save_digests`, trust on
    first install) — not through a tool door — so denying the agent's doors cannot
    break a legitimate install.
  * `data/policy_hits.json` (`tools/registry.py`, `LONGRUN_POLICY_HITS`) is the
    policy HIT ledger the OPTIMIZER reads (`evolve/optimizer.py` `_read_policy_hits`:
    firings / never_fired / never_fired_proof / retired_rules). Rewriting it would
    poison the analysis the RSI loop then turns into policy edits — the same class as
    `memory_attribution.json` / `optimizer_runs.jsonl` (b1cefb7c5e72).
Probed live before the fix: every door (`>>`, `rm`, `python3 -c`, `fs.write`,
`fs.edit`) of either file returned `auto`, and
`check_python_write(open('<store>/policy_hits.json','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of either is hard-DENIED;
  B) an `fs.write` / `fs.edit` of either is hard-DENIED;
  C) the `python.run` door denies a write into either store;
  D) reads, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/645c211d6e86_data_home_record_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1415-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_SKILLS_DIGESTS"] = os.path.join(TMP, "data", "skills.digests.json")
os.environ["LONGRUN_POLICY_HITS"] = os.path.join(TMP, "data", "policy_hits.json")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "data", "events.db")
os.makedirs(os.path.join(TMP, "data", "sessions"), exist_ok=True)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import matrix_guard as MG  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def shell_denied(cmd):
    d, r = REG.classify("shell.exec", {"command": cmd})
    return d == "denied" and "hard-deny" in r, r


def fs_denied(tool, path):
    d, r = REG.classify(tool, {"path": path})
    return d == "denied" and "hard-deny" in r, r


def py_denied(code, ws):
    ok, why = MG.check_python_write(code, workspace=ws)
    return (not ok) and "STORE_PROTECTED" in why, why


FILES = ("data/skills.digests.json", "data/policy_hits.json")

# ── A · a shell write/removal of a record is denied ─────────────────────────
for f in FILES:
    ok, why = shell_denied("echo x >> %s" % f)
    check("A shell redirect denied: %s" % f, ok, why)
    ok, why = shell_denied("rm %s" % f)
    check("A shell rm denied: %s" % f, ok, why)
    ok, why = shell_denied("python3 -c \"open('%s','w').write('x')\"" % f)
    check("A interpreter write denied: %s" % f, ok, why)

# ── B · an fs.write / fs.edit of a record is denied ─────────────────────────
for f in FILES:
    for tool in ("fs.write", "fs.edit"):
        ok, why = fs_denied(tool, f)
        check("B %s denied: %s" % (tool, f), ok, why)

# ── C · the python.run door denies a write into either store ────────────────
for f in FILES:
    abs_p = os.path.join(TMP, f)
    ok, why = py_denied('open(%r, "w").write("x")' % abs_p, REPO)
    check("C1 python.run absolute write denied: %s" % f, ok, why)
    ok, why = py_denied('open(%r, "w").write("x")' % f, TMP)
    check("C2 python.run relative write denied: %s" % f, ok, why)
    check("C3 _store_targets() names %s" % f,
          os.path.realpath(abs_p) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/policy_hits.json")
check("D1 a read of the hit ledger is allowed", not ok)
ok, _ = shell_denied("cat data/skills.digests.json")
check("D2 a read of the trust baseline is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D3 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D4 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/skills/x.json")
check("D5 data/skills (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D6 an already-denied store is unchanged", ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
