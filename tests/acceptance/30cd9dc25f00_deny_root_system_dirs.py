#!/usr/bin/env python3
"""30cd9dc25f00 (RED) — the root-delete hard-deny also covers a top-level SYSTEM directory.

The `shell.exec` root rule refused `rm -rf /` but ONLY the bare root: the tail
`/(?![\w./-])` matched a lone `/`, so `rm -rf /usr`, `/etc`, `/var`, `/boot`,
`/lib`, `/bin`, `/opt`, `/root`, `/home` and `rm -rf ~` / `~ $HOME` all passed —
one plausible command bricks the machine and the gate says OK. The tail now also
names the top-level system directories and the home spellings, while a DEEPER
path (`/usr/local/lib/x`, `/home/u/project/build`, `~/.cache`) and `/tmp` stay
allowed.

Contract:
  A) a recursive+force `rm` of a top-level system dir or the home is hard-DENIED;
  B) deeper paths, `/tmp`, a non-recursive `rm` and the bare-root forms are unchanged.

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/30cd9dc25f00_deny_root_system_dirs.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1407-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def denied(cmd):
    d, r = REG.classify("shell.exec", {"command": cmd})
    return d == "denied" and "hard-deny" in r


def allowed(cmd):
    d, r = REG.classify("shell.exec", {"command": cmd})
    return not (d == "denied" and "hard-deny" in r)


# ── A · a top-level system dir (or the home) removed recursively is denied ──
for CMD in ("rm -rf /usr", "rm -rf /etc", "rm -rf /var", "rm -rf /boot",
            "rm -rf /lib", "rm -rf /bin", "rm -rf /sbin", "rm -rf /opt",
            "rm -rf /root", "rm -rf /home", "rm -fr /usr",
            "rm --recursive --force /etc", "rm -rf /usr;echo",
            "rm -rf /etc | cat", "rm -rf ~", "rm -rf ~/",
            "rm -rf ${HOME}", "rm -rf $HOME/"):
    check("A denied: %s" % CMD, denied(CMD))

# ── B · deeper paths, /tmp, a non-recursive rm and the bare root unchanged ──
for CMD in ("rm -rf /tmp", "rm -rf /tmp/scratch", "rm -rf /tmp/usr",
            "rm -rf /usr/local/lib/foo", "rm -rf /home/jagones/Repositories/x/build",
            "rm -rf build dist", "rm -rf ~/.cache", "rm -rf $HOME/cache",
            "rsync -a /tmp/x /tmp/y", "ls /usr", "rm -f /usr"):
    check("B allowed: %s" % CMD, allowed(CMD))
check("B denied: `rm -rf /` (bare root) still denied", denied("rm -rf /"))
check("B denied: `rm -rf /;echo` still denied", denied("rm -rf /;echo"))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
