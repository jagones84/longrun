#!/usr/bin/env python3
"""c98438427f19 — every tracked config has a sanitized example counterpart with same top-level keys.

WHY: audit directives-0-9 (2026-12-28) measured 26 tracked config/*.yaml
with only 1 example counterpart (providers.local). A fresh clone had no
copyable template for hand-written *.local overlays and no example JSON
for mcp_clients.local.json (tracked mcp_clients.yaml ships clients: {}).

This locks:
  A1 every tracked config/<name>.yaml (excl *.local.*/*.bak*, excl
     config/examples/ itself) has config/examples/<name>.example.yaml;
  A2 counterpart top-level keys == tracked top-level keys (same structure);
  A3 no example carries a secret-like token or a real absolute home path;
  A4 config/examples/mcp_clients.local.example.json exists, parses, has
     mcpServers with >=1 placeholder server and no real credential;
  A5 config/README.md lists the examples (mentions config/examples/).

Deterministic: git ls-files + YAML parse only, no network/model.
Run: python3 tests/acceptance/c98438427f19_every_tracked_config_has_a_sanitized_example_counterpart_with_same_top_level_keys.py
"""
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def tracked_configs():
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "config/"], text=True, cwd=REPO, timeout=20)
        files = [l.strip() for l in out.splitlines() if l.strip()]
    except Exception:
        files = []
    if not files:
        cfg = os.path.join(REPO, "config")
        files = ["config/" + f for f in os.listdir(cfg) if f.endswith(".yaml")]
    return sorted(
        f for f in files
        if f.startswith("config/") and f.endswith(".yaml")
        and ".local." not in f and ".bak" not in f
        and not f.startswith("config/examples/")
    )


SECRET_RE = re.compile(r"(sk-[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{10,}|Bearer [A-Za-z0-9_\-]{12,}|AKIA[0-9A-Z]{16})")
HOME_RE = re.compile(r"/home/(?!YOU(?:/|\b)|u(?:/|\b))[A-Za-z0-9_.\-]+")
USER_RE = re.compile(r"/Users/(?!YOU(?:/|\b))[A-Za-z0-9_.\-]+")


def top_keys(path):
    import yaml
    with open(path, encoding="utf-8", errors="ignore") as fh:
        data = yaml.safe_load(fh)
    return list(data.keys()) if isinstance(data, dict) else []


configs = tracked_configs()
check("A0 tracked configs found", len(configs) >= 20, len(configs))

missing = []
key_mismatch = []
dirty = []
for rel in configs:
    stem = os.path.basename(rel)[:-len(".yaml")]
    ex_rel = "config/examples/%s.example.yaml" % stem
    ex_path = os.path.join(REPO, ex_rel)
    if not os.path.isfile(ex_path):
        missing.append(rel)
        continue
    try:
        if set(top_keys(os.path.join(REPO, rel))) != set(top_keys(ex_path)):
            key_mismatch.append(rel)
    except Exception as exc:  # parse error is a failure, named
        key_mismatch.append("%s (%s)" % (rel, exc))
    text = open(ex_path, encoding="utf-8", errors="ignore").read()
    if SECRET_RE.search(text) or HOME_RE.search(text) or USER_RE.search(text):
        dirty.append(rel)

check("A1 every tracked config has an example counterpart", not missing, missing)
check("A2 counterpart top-level keys match tracked keys", not key_mismatch, key_mismatch)
check("A3 examples carry no secret-like token / real home path", not dirty, dirty)

# A4 MCP local JSON example
mcp_ex = os.path.join(REPO, "config/examples/mcp_clients.local.example.json")
mcp_ok = False
mcp_detail = "missing"
if os.path.isfile(mcp_ex):
    try:
        data = json.load(open(mcp_ex, encoding="utf-8"))
        servers = data.get("mcpServers") or {}
        text = open(mcp_ex, encoding="utf-8").read()
        mcp_ok = bool(servers) and not SECRET_RE.search(text) and not HOME_RE.search(text)
        mcp_detail = "servers=%s" % sorted(servers)
    except Exception as exc:
        mcp_detail = str(exc)
check("A4 mcp_clients.local.example.json parses with placeholder servers, no credentials", mcp_ok, mcp_detail)

readme = open(os.path.join(REPO, "config/README.md"), encoding="utf-8", errors="ignore").read()
check("A5 config/README.md lists config/examples/", "config/examples/" in readme)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
