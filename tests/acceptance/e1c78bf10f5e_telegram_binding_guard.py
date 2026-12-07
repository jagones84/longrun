#!/usr/bin/env python3
"""e1c78bf10f5e (RED) — the Telegram channel binding store is not agent-writable.

`core/telegram/binding.py` owns `<data home>/telegram.json` (`LONGRUN_TELEGRAM`): the
OpenClaw-style PAIRING GATE (`paired` = the authorised chats, `pending` = codes awaiting
operator approval), the bot identity, the bound session and the `enabled` flag. It is the
ONE place the channel's AUTHORITY is remembered, read on every message. A write would let
an agent SELF-PAIR an unauthorised chat (bypass the pairing gate), rebind the channel, or
flip `enabled` — a live privilege change. It is operator config (Settings ▸ Channels) and
the app writes it IN-PROCESS (atomic `write_text`), never through a tool door.
Probed live before the fix: `>>`, `rm`, `python3 -c`, `fs.write`, `fs.edit` of
`<data home>/telegram.json` all returned `auto`;
`check_python_write(open('<store>/telegram.json','w'))` → `(True, '')`.

Contract:
  A) a shell WRITE/removal of the store is hard-DENIED;
  B) an `fs.write` / `fs.edit` of the store is hard-DENIED;
  C) the `python.run` door denies a write into the store;
  D) a read, `data/memory` (agent-owned) and an ordinary file stay open.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/e1c78bf10f5e_telegram_binding_guard.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1417-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_TELEGRAM"] = os.path.join(TMP, "data", "telegram.json")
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


F = "data/telegram.json"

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
ok, why = py_denied('open("data/telegram.json", "w").write("x")', TMP)
check("C2 python.run relative write denied", ok, why)
check("C3 _store_targets() names the binding store",
      os.path.realpath(ABS) in MG._store_targets())

# ── D · reads + agent-owned areas stay open ─────────────────────────────────
ok, _ = shell_denied("cat data/telegram.json")
check("D1 a read of the binding store is allowed", not ok)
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
