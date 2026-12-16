#!/usr/bin/env python3
"""10cc1dda0356 — refresh env empty file value does not block vault seeding

WHY: 2026-12-16 morning, longrun.service crash-looped at boot. The flat
.env had shrunk to a name index whose lines were written as `NAME=` (empty
value). providers.refresh_env recorded the empty string in `values`, and
the vault overlay skips any name already in `values` ("an explicit env
file wins", 114f405e1a8c) — so LONGRUN_TOKEN was applied as "" and the
server refused to bind 0.0.0.0 without a token (exit 2, journal). An EMPTY
file value is an index entry, not a value: it must not win over the vault.

  B1 .env `NAME=` (empty) + vault holds the name -> os.environ gets the
     VAULT value after refresh_env
  B2 .env `NAME=real` + vault holds the name -> os.environ keeps the FILE
     value (114f405e1a8c explicit-file precedence, non-empty, unchanged)
  B3 .env `NAME=` (empty), name absent from the vault -> the name is NOT
     present in os.environ (never applied as an empty string)

Deterministic: temp data dir (throwaway vault), fixture env file via
LONGRUN_ENV_FILE, child process, no network, no real secrets.

Run: python3 tests/acceptance/10cc1dda0356_refresh_env_empty_file_value_does_not_block_vault_seeding.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


TMPDATA = tempfile.mkdtemp(prefix="refresh-env-pin-")
FIXTURE = os.path.join(TMPDATA, "fixture.env")
with open(FIXTURE, "w", encoding="utf-8") as f:
    f.write("PIN_EMPTY=\nPIN_REAL=file-value-456\nPIN_ABSENT=\n")

env = dict(os.environ)
env["LONGRUN_DATA_DIR"] = TMPDATA
env["LONGRUN_ENV_FILE"] = FIXTURE
env["PYTHONPATH"] = os.path.join(REPO, "src")
for n in ("PIN_EMPTY", "PIN_REAL", "PIN_ABSENT"):
    env.pop(n, None)

code = """
import json, os
from longrun.model import vault, providers
vault.set("PIN_EMPTY", "vault-value-123")
vault.set("PIN_REAL", "vault-value-999")
providers.refresh_env(force=True)
print(json.dumps({
    "empty": os.environ.get("PIN_EMPTY"),
    "real": os.environ.get("PIN_REAL"),
    "absent_present": "PIN_ABSENT" in os.environ,
}))
"""
out = subprocess.run([sys.executable, "-c", code], env=env,
                     capture_output=True, text=True, cwd=TMPDATA)
if out.returncode != 0:
    raise RuntimeError(out.stderr[-2000:])
r = json.loads(out.stdout.strip().splitlines()[-1])

check("B1", r["empty"] == "vault-value-123",
      "empty file value blocked vault seeding: %r" % r["empty"])
check("B2", r["real"] == "file-value-456",
      "explicit file value lost precedence: %r" % r["real"])
check("B3", r["absent_present"] is False,
      "empty-only name was applied to os.environ")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
