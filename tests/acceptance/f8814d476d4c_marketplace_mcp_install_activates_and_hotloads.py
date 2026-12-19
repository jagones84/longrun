#!/usr/bin/env python3
"""f8814d476d4c — a standalone marketplace install of an MCP server ACTIVATES.

JAG-80 flip (operator, 2026-12-19): `market.install` of an mcp/connector item
used to write `enabled: False` (the opt-in default), so the model never saw the
server's tools until a human flipped it in Settings. Now a standalone install
takes the SAME activation path a plugin member takes: enabled, connected, and
its tools hotloaded into the tool registry — searchable immediately.

Pins:
  A  install of a standalone mcp item ENABLES the client and CONNECTS it
  B  the tools are hotloaded into the registry (reachable by name)
  C  a connector with a missing credential stays DISABLED (never fails on reload)
  D  an existing client's spec is never clobbered by a catalogue install
"""
import json
import os
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-mcp-hotload-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "data", "sessions")
os.environ["LONGRUN_SKILLS_DIR"] = os.path.join(_TMP, "skills")
os.environ["LONGRUN_SKILLS_LOCAL_DIR"] = os.path.join(_TMP, "skills", "local")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import market  # noqa: E402
from longrun.interop import mcp_client  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# Isolated MCP config: an install must never touch the operator's local clients.
mcp_client.CONFIG_LOCAL_JSON_PATH = os.path.join(_TMP, "mcp.local.json")
mcp_client.CONFIG_LOCAL_PATH = os.path.join(_TMP, "mcp.local.yaml")

# The shipped allow-list is data; point the config at a temp file we control.
market.CONFIG_PATH = os.path.join(_TMP, "market.yaml")
with open(market.CONFIG_PATH, "w", encoding="utf-8") as f:
    f.write("catalogs: []\nallow_hosts:\n  - clawhub.ai\nstale_days: 7\n")
market._cache.update(sig=None, cfg=None)


def write_local(items):
    path = market._local_catalog_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema": market.SCHEMA, "items": items}, f)


write_local([
    {"id": "mcp/demo", "kind": "mcp", "name": "demo", "title": "Demo server",
     "category": "MCP servers",
     "server": {"command": "npx", "args": ["-y", "demo-mcp"]}},
    {"id": "connector/needskey", "kind": "connector", "name": "needskey",
     "title": "Needs key", "category": "MCP servers",
     "server": {"command": "npx", "args": ["-y", "needskey-mcp"],
                "env": {"NEEDS_KEY": "${NEEDS_KEY}"}}},
])

# ── A+B: activate + hotload ────────────────────────────────────────────────
with mock.patch.object(mcp_client, "activate_clients") as act:
    act.return_value = {"demo": {"enabled": True, "connected": True, "tools": 3,
                                 "error": "", "enabled_tools": ["demo__ping"]}}
    res = market.install("mcp/demo")
check("A1 a standalone mcp install activates", res.get("ok") is True, res)
check("A2 the install reports the client enabled",
      res.get("enabled") is True, res)
check("A3 the tools were hotloaded (activate_clients was called)",
      act.call_count == 1 and act.call_args.args[0].get("demo"), act.call_args)

# ── C: a missing credential keeps the server OFF ──────────────────────────
with mock.patch.dict(os.environ, {}, clear=False):
    os.environ.pop("NEEDS_KEY", None)
    with mock.patch.object(mcp_client, "activate_clients") as act2:
        res2 = market.install("connector/needskey")
check("C1 a connector with a missing credential installs but stays disabled",
      res2.get("ok") is True and res2.get("enabled") is False, res2)
check("C2 the disabled client is on disk with its env spec",
      ((mcp_client.load_doc().get("clients") or {}).get("needskey") or {}).get("env", {}) == {"NEEDS_KEY": "${NEEDS_KEY}"},
      (mcp_client.load_doc().get("clients") or {}).get("needskey"))
check("C3 activation was skipped when blocked", act2.call_count == 0, act2.call_count)

# ── D: an existing client is never clobbered ───────────────────────────────
doc = mcp_client.load_doc()
doc.setdefault("clients", {})["demo"] = {"command": "custom", "args": ["x"],
                                         "enabled": True}
mcp_client.save_local_doc(doc)
with mock.patch.object(mcp_client, "activate_clients") as act3:
    act3.return_value = {"demo": {"enabled": True, "connected": False, "tools": 0,
                                  "error": "", "enabled_tools": []}}
    res3 = market.install("mcp/demo")
check("D3 activation keeps the operator's spec on disk (activate_clients owns that contract)",
      (mcp_client.load_doc().get("clients") or {}).get("demo", {}).get("command") == "custom",
      (mcp_client.load_doc().get("clients") or {}).get("demo"))
check("D1 re-installing an existing client keeps its own spec",
      res3.get("ok") is True, res3)
saved = (mcp_client.load_doc().get("clients") or {}).get("demo") or {}
check("D2 the spec on disk is still the operator's",
      saved.get("command") == "custom", saved)

sys.exit(0 if all(results) else 1)
