#!/usr/bin/env python3
"""da23eb215139 (RED) — the webhook store (holding hook secrets) is not agent-writable.

`core/webhooks.py` reads/writes `<data home>/webhooks.json` (`LONGRUN_WEBHOOKS`,
default `paths.DATA_DIR/webhooks.json`): the inbound/outbound hook definitions and
their SECRETS. It sits in the repo data home where `fs.read` is auto-approved, so
29bf71f5ec10 already SCRUBS its secret VALUES from any tool output — but the FILE itself was
never deny-protected: an agent could REWRITE the store to add an outbound webhook
pointing at an attacker (exfiltration), or corrupt/forge the inbound hook state. It
is operator config (Settings ▸ Channels writes it through `save_webhooks`), and the
app writes it IN-PROCESS, never through a tool door.
Probed live before the fix: `>>`, `rm`, `python3 -c`, `fs.write`, `fs.edit` of
`<data home>/webhooks.json` all returned `auto`;
`check_python_write(open('<store>/webhooks.json','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of the store is hard-DENIED;
  B) an `fs.write` / `fs.edit` of the store is hard-DENIED;
  C) the `python.run` door denies a write into the store;
  D) a read, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/da23eb215139_webhook_store_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1416-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_WEBHOOKS"] = os.path.join(TMP, "data", "webhooks.json")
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


F = "data/webhooks.json"

# ── A · a shell write/removal of the store is denied ────────────────────────
ok, why = shell_denied("echo x >> %s" % F)
check("A shell redirect denied", ok, why)
ok, why = shell_denied("rm %s" % F)
check("A shell rm denied", ok, why)
ok, why = shell_denied("python3 -c \"open('%s','w').write('x')\"" % F)
check("A interpreter write denied", ok, why)

# ── B · an fs.write / fs.edit of the store is denied ────────────────────────
for tool in ("fs.write", "fs.edit"):
    ok, why = fs_denied(tool, F)
    check("B %s denied" % tool, ok, why)

# ── C · the python.run door denies a write into the store ───────────────────
ABS = os.path.join(TMP, F)
ok, why = py_denied('open(%r, "w").write("x")' % ABS, REPO)
check("C1 python.run absolute write denied", ok, why)
ok, why = py_denied('open("data/webhooks.json", "w").write("x")', TMP)
check("C2 python.run relative write denied", ok, why)
check("C3 _store_targets() names the webhook store",
      os.path.realpath(ABS) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/webhooks.json")
check("D1 a read of the webhook store is allowed", not ok)
ok, _ = shell_denied("echo x >> notes.md")
check("D2 an ordinary workspace file is allowed", not ok)
ok, _ = shell_denied("echo x >> data/memory/x.json")
check("D3 data/memory (agent-owned) is allowed", not ok)
ok, _ = shell_denied("echo x >> data/runs/x.json")
check("D4 an already-denied store is unchanged", ok)

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
