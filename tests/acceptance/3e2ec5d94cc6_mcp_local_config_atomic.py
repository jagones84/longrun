#!/usr/bin/env python3
"""3e2ec5d94cc6 — the per-machine MCP client config is written atomically.

`interop/mcp_client.save_local_doc` writes `config/mcp_clients.local.json` — the
operator's installed MCP servers (+ `env_files`), the gitignored per-machine
config reached from the Settings panel, the marketplace install (`core/market.py`)
and the CLI. It was written with a truncating in-place `open(..., "w")`; a crash
between the truncate and the flush left it empty and every installed server was
lost (it is config, NOT a regenerable cache). It now routes through the ONE
atomic writer `util.fswrite.write_json` (unique temp + `os.replace`).

Deterministic: temp path, the writer recorded. No model, server or network.
Run: python3 tests/acceptance/3e2ec5d94cc6_mcp_local_config_atomic.py
"""

import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1442-")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import fswrite               # noqa: E402
from longrun.interop import mcp_client as MC   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _patch(mod):
    """Record calls to `mod.write_json`, tolerating the pre-fix (missing) name."""
    seen = {}
    real = getattr(mod, "write_json", None)

    def rec(path, obj, *a, **kw):
        seen["path"] = path
        if real is not None:
            return real(path, obj, *a, **kw)
        with open(path, "w", encoding="utf-8") as f:   # pre-fix: emulate a plain write
            json.dump(obj, f)

    mod.write_json = rec

    def restore():
        if real is not None:
            mod.write_json = real
        elif hasattr(mod, "write_json"):
            delattr(mod, "write_json")

    return seen, restore


TARGET = os.path.join(TMP, "mcp_clients.local.json")
MC.CONFIG_LOCAL_JSON_PATH = TARGET
doc = {"clients": {"my-server": {"command": "npx", "args": ["-y", "x"], "enabled": True}},
       "env_files": ["/tmp/one.env"]}

_seen, _restore = _patch(MC)
try:
    ret = MC.save_local_doc(doc)
finally:
    _restore()

check("A1 save_local_doc routes through the atomic writer",
      _seen.get("path") == TARGET, _seen.get("path"))
check("A2 it still returns the config path", ret == TARGET, ret)

on_disk = {}
try:
    with open(TARGET, encoding="utf-8") as f:
        on_disk = json.load(f)
except Exception as e:  # noqa: BLE001
    on_disk = {"__error__": str(e)}
check("A3 the file is valid JSON with the server it was given",
      isinstance(on_disk.get("mcpServers"), dict) and "my-server" in on_disk["mcpServers"],
      list((on_disk.get("mcpServers") or {}).keys()))
check("A4 env_files survives the atomic write",
      on_disk.get("env_files") == ["/tmp/one.env"], on_disk.get("env_files"))

# ---- C. truncation safety: a failed replace leaves the config intact ----------
P = os.path.join(TMP, "cfg.json")
with open(P, "w", encoding="utf-8") as f:
    f.write('{"mcpServers": {"keep": {"command": "x"}}}')
_real_replace = os.replace


def _boom(src, dst):
    raise OSError("simulated crash between write and replace")


os.replace = _boom
try:
    try:
        fswrite.write_json(P, {"mcpServers": {}}, indent=2, ensure_ascii=False)
    except Exception:  # noqa: BLE001 — the crash propagates; the file must survive
        pass
finally:
    os.replace = _real_replace
check("C1 a failed replace leaves the MCP config intact",
      "keep" in open(P, encoding="utf-8").read(), open(P, encoding="utf-8").read()[:60])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
