#!/usr/bin/env python3
"""1a639b83fc13 (RED) — the harness's top-level STATE files (org chart, jobs, approvals)
are not agent-writable.

Same class as v1409. The harness RECORD deny names `runs|sessions|threads|heldout|
proposals|improvement|goals` (dirs) and, since 9735e7aaa98b, the two per-job ledgers — but
NOT the top-level authority/state files directly under the data home:

  * `data/agents.json`  — the ORG CHART (AX ids, roles, models, reports-to).
    `agents._load()` reads it from disk on EVERY call (no cache), so rewriting it is
    a LIVE privilege escalation: an agent can change its own role/reports-to/model or
    point a record at another session, and `architect.can_delegate` reads the change
    immediately.
  * `data/teams.json`   — team membership (who a lead may delegate to).
  * `data/jobs.json`    — the durable JOB ledger.
  * `data/approvals-v02.json` (and the legacy `approvals.json`) — the approval record;
    a forged `approved` corrupts the audit trail an operator relies on.

Probed live before the fix: `echo x >> data/agents.json` / `teams.json` / `jobs.json` /
`approvals.json` → `auto`; and `matrix_guard.check_python_write(open('<store>/
agents.json','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of any of the four is hard-DENIED;
  B) an `fs.write` / `fs.edit` of any of them is hard-DENIED;
  C) the `python.run` door denies a write into the LIVE org chart;
  D) reads, `data/memory` (agent-owned) and a look-alike path stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/1a639b83fc13_harness_state_write_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1410-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "data", "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(TMP, "data", "teams.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "data", "jobs.json")
os.environ["LONGRUN_APPROVALS"] = os.path.join(TMP, "data", "approvals-v02.json")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "data", "events.db")
for d in ("data/sessions",):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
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


FILES = ("data/agents.json", "data/teams.json", "data/jobs.json",
         "data/approvals-v02.json", "data/approvals.json")

# ── A · a shell write/removal of a state file is denied ─────────────────────
for f in FILES:
    ok, why = shell_denied("echo x >> %s" % f)
    check("A shell redirect denied: %s" % f, ok, why)
    ok, why = shell_denied("rm %s" % f)
    check("A shell rm denied: %s" % f, ok, why)
ok, why = shell_denied("python3 -c \"open('data/agents.json','w').write('{}')\"")
check("A interpreter write of the org chart denied", ok, why)

# ── B · an fs.write / fs.edit of a state file is denied ─────────────────────
for f in FILES:
    for tool in ("fs.write", "fs.edit"):
        ok, why = fs_denied(tool, f)
        check("B %s denied: %s" % (tool, f), ok, why)

# ── C · the python.run door denies a write into the LIVE org chart ───────────
AG = os.path.join(TMP, "data", "agents.json")
ok, why = py_denied('open(%r, "w").write("{}")' % AG, REPO)
check("C1 python.run absolute org-chart write denied", ok, why)
ok, why = py_denied('open("data/agents.json", "w").write("{}")', TMP)
check("C2 python.run relative org-chart write denied", ok, why)
check("C3 _store_targets() names the org chart",
      os.path.realpath(AG) in MG._store_targets())

# ── D · reads, agent-owned memory and a look-alike stay open ────────────────
ok, _ = shell_denied("cat data/agents.json")
check("D1 a read of the org chart is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D2 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D3 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/agentstmp.json")
check("D4 a look-alike (data/agentstmp.json) is not over-blocked", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D5 an already-denied store is unchanged", ok)

# ── E · a stderr//dev/null redirect must not pair with a later segment ──────
# 20270101-1945: `ls …/data/sessions/ 2>/dev/null | head; grep … data/sessions/`
# was hard-denied because `[^\n]*` walked from the `2>` across `|`/`;` to the
# next segment's protected path. A redirect only writes its OWN segment's
# target; a `>` into the protected path itself must still be denied.
ok, why = shell_denied(
    "ls /home/jagones/.longrun/data/sessions/ 2>/dev/null | head; "
    "grep -rl x /home/jagones/.longrun/data/sessions/ 2>/dev/null | head")
check("E1 chained read with 2>/dev/null + data/sessions allowed", not ok, why)
ok, why = shell_denied("cat data/sessions/foo.jsonl 2>/dev/null")
check("E2 single read with 2>/dev/null allowed", not ok, why)
ok, why = shell_denied("echo x > /tmp/out.txt; cat data/sessions/foo.jsonl")
check("E3 real redirect before protected path denied (broad arm)", ok, why)
ok, why = shell_denied("echo x >/dev/null data/sessions/foo.jsonl")
check("E4 >/dev/null in same segment does not pair with a later path", not ok, why)
ok, why = shell_denied("echo x 2>&1; cat data/sessions/foo.jsonl")
check("E5 fd-dup redirect does not pair with next segment", not ok, why)
ok, why = shell_denied("echo x > data/sessions/evil.txt")
check("E6 redirect INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x 2> data/sessions/evil.txt")
check("E7 fd redirect INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x >> data/sessions/evil.txt")
check("E8 append INTO data/sessions still denied", ok, why)
ok, why = shell_denied("cat foo | tee data/sessions/evil.txt")
check("E9 tee INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x > /tmp/out.txt && echo y > data/sessions/evil.txt")
check("E10 write in a later && segment still denied", ok, why)
ok, why = shell_denied("echo x >| data/sessions/evil.txt")
check("E11 clobber >| INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x 2>|data/sessions/evil.txt")
check("E12 fd clobber 2>| INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x >data/sessions/evil.txt")
check("E13 no-space redirect INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x &> data/sessions/evil.txt")
check("E14 &> INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x &>/dev/null; cat data/sessions/foo.jsonl")
check("E15 &>/dev/null read allowed", not ok, why)
ok, why = shell_denied("echo x >| /home/u/.longrun/config/evil.md")
check("E16 clobber >| INTO config dir still denied", ok, why)
ok, why = shell_denied("echo x > $(echo data/sessions/evil.txt)")
check("E17 substitution target INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x > `echo data/sessions/evil.txt`")
check("E18 backtick target INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x <> data/sessions/evil.txt")
check("E19 read-write <> INTO data/sessions still denied", ok, why)
ok, why = shell_denied('echo x > "data/sessions/evil.txt"')
check("E20 quoted target INTO data/sessions still denied", ok, why)
ok, why = shell_denied("echo x > $(echo hi); cat data/sessions/foo.jsonl")
check("E21 real redirect before protected path denied (broad arm)", ok, why)
ok, why = shell_denied('echo x > "/tmp/out"; cat data/sessions/foo.jsonl')
check("E22 real redirect before protected path denied (broad arm)", ok, why)
ok, why = shell_denied("echo x > $(echo data/sessions/evil|cat)")
check("E23 substitution pipe INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x > $(echo hi; echo data/sessions/evil)")
check("E24 substitution semicolon INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x > `echo hi; echo data/sessions/evil`")
check("E25 backtick semicolon INTO data/sessions denied", ok, why)
ok, why = shell_denied("rm $(echo data/sessions/evil|cat)")
check("E26 rm substitution pipe denied", ok, why)
ok, why = shell_denied("cp $(echo data/sessions/evil; echo x) /tmp/out")
check("E27 cp substitution semicolon denied", ok, why)
ok, why = shell_denied("echo x > $(echo .longrun/config/evil|cat)")
check("E28 substitution pipe INTO config dir denied", ok, why)
ok, why = shell_denied("echo x 2>data/sessions/evil.txt")
check("E29 no-space 2> INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x >&data/sessions/evil.txt")
check("E30 >&file INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x 3<>data/sessions/evil.txt")
check("E31 3<> INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x > >(tee data/sessions/evil.txt)")
check("E32 process-subst tee INTO data/sessions denied", ok, why)
ok, why = shell_denied("cat foo; tee data/sessions/evil.txt")
check("E33 tee after semicolon denied", ok, why)
ok, why = shell_denied("echo hi && rm data/sessions/evil.txt")
check("E34 rm after && denied", ok, why)
ok, why = shell_denied("echo x > $(echo hi; echo bye); cat data/sessions/foo.jsonl")
check("E35 real redirect before protected path denied (broad arm)", ok, why)
ok, why = shell_denied("tee -a $(echo hi; echo data/sessions/x)")
check("E36 tee -a substitution INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x > x$(echo hi; echo data/sessions/x)")
check("E37 prefixed substitution target INTO data/sessions denied", ok, why)
ok, why = shell_denied("echo x > $(echo $(echo hi); echo data/sessions/x)")
check("E38 nested substitution INTO data/sessions denied", ok, why)
ok, why = shell_denied("ls /home/jagones/.longrun/data/sessions/ 2>/dev/null | head; grep -rl x /home/jagones/.longrun/data/sessions/ 2>/dev/null | head")
check("E39 original false positive still allowed", not ok, why)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
