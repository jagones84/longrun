#!/usr/bin/env python3
"""6839624abd23 — remove_client removes a client from EVERY local source.

Measured 2026-12-15: `load_local_doc` merges the legacy local YAML UNDER
the canonical local JSON, but `remove_client` only saved the JSON. A client
defined ONLY in the YAML survived its own removal: the call answered
ok:true and the server reappeared at the next load. Two shipped-side
defects rode along: a shipped client with a local override came back
ENABLED after removal (the override won over the disable), and removing a
shipped client twice re-enabled it (the second call deleted the disable
override). A removal of a name that exists nowhere also rewrote the JSON,
silently migrating legacy YAML entries as a side effect.

  A a YAML-only client stays removed, and the YAML keeps its other
    clients and its env_files
  B a JSON-only client stays removed
  C a client defined in BOTH local files is removed from both
  D a shipped-only client is disabled, its spec preserved
  D2 a shipped client with a local override ends up disabled
  D3 removing a shipped client twice keeps it disabled
  F removing a nonexistent name writes NEITHER local file
  G the Config panel names the overlay that actually exists: with no
    legacy YAML on disk, overlay_name/overlay_files/overlay_text all
    describe the canonical JSON, never a phantom YAML

Deterministic: temp config dir, module constants redirected, reload
stubbed. The operator's real config is never touched.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="mcp-remove-")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import mcp_client as mc  # noqa: E402
from longrun.core import configfiles  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


BASE = os.path.join(TMP, "mcp_clients.yaml")
LEGACY = os.path.join(TMP, "mcp_clients.local.yaml")
LOCALJSON = os.path.join(TMP, "mcp_clients.local.json")
mc.CONFIG_PATH = BASE
mc.CONFIG_JSON_PATH = os.path.join(TMP, "mcp_clients.json")
mc.CONFIG_LOCAL_PATH = LEGACY
mc.CONFIG_LOCAL_JSON_PATH = LOCALJSON
mc.reload = lambda: {"clients": {}}  # never spawn real processes


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


write(BASE, "env_files:\n  - /tmp/base.env\nclients:\n"
            "  shipped1:\n    url: http://127.0.0.1:9100/mcp\n    enabled: true\n")
write(LEGACY, "env_files:\n  - /tmp/legacy.env\nclients:\n"
              "  yamlonly:\n    url: http://127.0.0.1:9101/mcp\n    enabled: true\n"
              "  keepme:\n    command: npx\n    enabled: true\n"
              "  both:\n    url: http://127.0.0.1:9102/mcp\n    enabled: true\n")
write(LOCALJSON, json.dumps({"mcpServers": {
    "jsononly": {"url": "http://127.0.0.1:9103/mcp"},
    "both": {"url": "http://127.0.0.1:9104/mcp"},
}}))

# ---- A: YAML-only -----------------------------------------------------------
r = mc.remove_client("yamlonly")
check("A1 remove answers ok", r.get("ok") is True, str(r.get("error", "")))
check("A2 yaml-only client stays removed", "yamlonly" not in mc.load_doc()["clients"])
legacy_after = read(LEGACY)
check("A3 the name is gone from the YAML file", "yamlonly" not in legacy_after)
check("A4 the other YAML client survives", "keepme" in legacy_after)
check("A5 the YAML env_files survive", "/tmp/legacy.env" in legacy_after)

# ---- B: JSON-only -----------------------------------------------------------
r = mc.remove_client("jsononly")
check("B1 remove answers ok", r.get("ok") is True)
check("B2 json-only client stays removed", "jsononly" not in mc.load_doc()["clients"])
check("B3 the name is gone from the JSON file", "jsononly" not in read(LOCALJSON))

# ---- C: in both -------------------------------------------------------------
r = mc.remove_client("both")
check("C1 remove answers ok", r.get("ok") is True)
check("C2 client in both stays removed", "both" not in mc.load_doc()["clients"])
check("C3 the name is gone from the YAML file", "both" not in read(LEGACY))
check("C4 the name is gone from the JSON file", "both" not in read(LOCALJSON))

# ---- D: shipped only ---------------------------------------------------------
r = mc.remove_client("shipped1")
eff = mc.load_doc()["clients"].get("shipped1") or {}
check("D1 remove answers ok", r.get("ok") is True)
check("D2 shipped client is disabled, not deleted", eff.get("enabled") is False, str(eff))
check("D-spec the shipped spec is preserved", eff.get("url") == "http://127.0.0.1:9100/mcp", str(eff))

# ---- D3: idempotent (a second remove must not re-enable) --------------------
r = mc.remove_client("shipped1")
eff = mc.load_doc()["clients"].get("shipped1") or {}
check("D3 second remove keeps it disabled", r.get("ok") is True and eff.get("enabled") is False, str(eff))

# ---- D2: shipped + local override -------------------------------------------
write(LOCALJSON, json.dumps({"mcpServers": {
    "shipped1": {"url": "http://127.0.0.1:9105/mcp"},
}}))
r = mc.remove_client("shipped1")
eff = mc.load_doc()["clients"].get("shipped1") or {}
check("D2 shipped+override ends disabled", r.get("ok") is True and eff.get("enabled") is False, str(eff))

# ---- F: nonexistent name writes nothing --------------------------------------
write(LEGACY, "clients:\n"
              "  keepme:\n    command: npx\n    enabled: true\n"
              "  latelegacy:\n    url: http://127.0.0.1:9106/mcp\n    enabled: true\n")
legacy_before, json_before = read(LEGACY), read(LOCALJSON)
r = mc.remove_client("nosuchname")
check("F1 unknown name answers not-ok", r.get("ok") is False, str(r))
check("F2 the YAML file is untouched", read(LEGACY) == legacy_before)
check("F3 the JSON file is untouched (no migration side effect)", read(LOCALJSON) == json_before)
check("F4 the legacy client was not migrated by the failed removal", "latelegacy" not in read(LOCALJSON))

# ---- G: the Config panel names the overlay that exists -----------------------
configfiles.CONFIG_DIR = TMP
r = configfiles.effective_file("mcp_clients.yaml")
check("G1 with a YAML on disk it is named as a contributing overlay",
      "mcp_clients.local.yaml" in (r.get("overlay_files") or []), str(r.get("overlay_files")))
os.remove(LEGACY)
r = configfiles.effective_file("mcp_clients.yaml")
check("G2 with NO YAML on disk, overlay_name is the JSON",
      r.get("overlay_name") == "mcp_clients.local.json", str(r.get("overlay_name")))
check("G3 overlay_files names only the JSON",
      r.get("overlay_files") == ["mcp_clients.local.json"], str(r.get("overlay_files")))
check("G4 overlay_text is the JSON document",
      "mcpServers" in (r.get("overlay_text") or ""), str(r.get("overlay_text"))[:60])

total = len(results)
passed = sum(results)
print("%d/%d" % (passed, total))
sys.exit(0 if passed == total else 1)
