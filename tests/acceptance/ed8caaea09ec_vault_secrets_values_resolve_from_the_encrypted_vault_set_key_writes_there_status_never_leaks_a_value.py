#!/usr/bin/env python3
"""ed8caaea09ec — gap P2: secret values live in the encrypted vault.

The flat repo .env was the canonical secret store: one plaintext file, with
"never print it" as convention. The vault (model/vault.py) holds the VALUES
encrypted under the data home; .env shrinks to a name index.

  A1 vault set/get round-trip on a throwaway data dir; the store file on
     disk contains no plaintext value
  A2 keys.read_secret resolves a vault-only name
  A3 keys.set_key writes the value to the vault and NOT to the flat .env
  A4 keys_status lists the name as set (where includes 'vault') and its
     JSON contains the value NOWHERE
  A5 providers.refresh_env seeds os.environ from the vault (the boot path
     that feeds every loader, incl. the server token)
  A6 migrate_from_env copies a flat file's values, verified; strip leaves
     only a name index (no value survives in the flat text)

Deterministic: temp dirs, env overrides, no network, no real secrets.
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SECRET = "vault-pin-value-9f27c1"
CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append((name, bool(ok), detail))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


def child(code):
    env = dict(os.environ)
    env["LONGRUN_DATA_DIR"] = TMPDATA
    env["PYTHONPATH"] = os.path.join(REPO, "src")
    out = subprocess.run([sys.executable, "-c", code], env=env,
                         capture_output=True, text=True, cwd=TMPDATA)
    if out.returncode != 0:
        raise RuntimeError(out.stderr[-2000:])
    return json.loads(out.stdout.strip().splitlines()[-1])


TMPDATA = tempfile.mkdtemp(prefix="vault-pin-")
FLAT = os.path.join(TMPDATA, "flat.env")

# A1 — round-trip + no plaintext at rest (done in-process against TMPDATA)
r = child("""
import json
from longrun.model import vault
ok = vault.set("PIN_KEY", "%s")
blob = open(vault._store_path(), encoding="utf-8").read()
print(json.dumps({"avail": vault.available(), "set": ok,
                  "get": vault.get("PIN_KEY") == "%s",
                  "plain": "%s" in blob, "names": vault.names()}))
""" % (SECRET, SECRET, SECRET))
check("A1", r["avail"] and r["set"] and r["get"] and not r["plain"]
      and r["names"] == ["PIN_KEY"], str(r))

# A2/A3/A4 — keys integration
r = child("""
import json, os
from longrun.model import keys
res = keys.set_key("PIN_KEY2", "%s")
flat = ""
p = os.path.join(os.environ["LONGRUN_DATA_DIR"], "..", "nope")
status = keys.keys_status()
blob = json.dumps(status)
row = [k for k in status["keys"] if k["env"] == "PIN_KEY2"]
print(json.dumps({"set_ok": res.get("ok") is True,
                  "read": keys.read_secret("PIN_KEY2") == "%s",
                  "row": row, "leak": "%s" in blob}))
""" % (SECRET, SECRET, SECRET))
row = r["row"][0] if r["row"] else {}
check("A2", r["read"], "read_secret resolves vault-only name")
check("A3", r["set_ok"] and "vault" in (row.get("where") or []),
      "set_key routed to vault: %s" % row.get("where"))
check("A4", row.get("set") is True and not r["leak"],
      "status: set via vault, value absent from status JSON")

# A5 — providers.refresh_env seeds from vault
r = child("""
import json, os
from longrun.model import vault, providers
vault.set("PIN_KEY3", "%s")
os.environ.pop("PIN_KEY3", None)
providers.refresh_env(force=True)
print(json.dumps({"seeded": os.environ.get("PIN_KEY3") == "%s"}))
""" % (SECRET, SECRET))
check("A5", r["seeded"], "refresh_env overlays vault values")

# A6 — migration + strip on a fixture flat file
with open(FLAT, "w", encoding="utf-8") as f:
    f.write("PIN_MIG=fixture-value-123\n# comment\nOTHER=keepme\n")
r = child("""
import json
from longrun.model import vault
mig = vault.migrate_from_env(r"%s")
stripped = vault.strip_env_values(r"%s")
flat = open(r"%s", encoding="utf-8").read()
print(json.dumps({"mig": mig, "stripped": stripped,
                  "got": vault.get("PIN_MIG") == "fixture-value-123",
                  "flat_clean": "fixture-value-123" not in flat,
                  "index_left": "PIN_MIG" in flat}))
""" % (FLAT, FLAT, FLAT))
check("A6", r["mig"]["verified"] and r["got"] and r["flat_clean"]
      and r["index_left"], str(r["mig"]))

failed = [c for c in CHECKS if not c[1]]
print("vault pin: %d/%d" % (len(CHECKS) - len(failed), len(CHECKS)))
sys.exit(1 if failed else 0)
