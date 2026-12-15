#!/usr/bin/env python3
"""8f566b6eebf2 — account connectors mail and calendar in the catalogue keys names only scope declared

WHY: the shipped catalogue carried only developer connectors (github, supabase);
the two account capabilities an operator reaches for first — POSTA and
CALENDARIO — had no connector at all, so there was no MCP install path for
them and no panel row naming the credentials they need. This pins:

  A  the catalogue ships THREE account connectors (github + mail + calendar)
  B  every `keys` entry is a NAME only: an env-var identifier, never a value
     (no '=', no lowercase, no long suspicious string)
  C  connectors.available() lists them with key state (false where unset)
     and a declared scope, without raising
  D  each new server block is valid `mcpServers` shape under the SAME
     converter the install path uses (mcp_client.servers_to_clients), and
     every credential reaches it only as a `${NAME}` placeholder
  E  installing mail/calendar lands the client DISABLED, like any paste

Run: python3 tests/acceptance/8f566b6eebf2_account_connectors_mail_and_calendar_in_the_catalogue_keys_names_only_scope_declared.py
"""
import json
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-p1conn-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "data", "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import connectors, market  # noqa: E402
from longrun.interop import mcp_client  # noqa: E402

# Isolation (same class as 9064fade0bec): installs must never write the
# operator's live config/mcp_clients.local.json.
_LOCAL_JSON = os.path.join(os.environ["LONGRUN_CONFIG_DIR"], "mcp_clients.local.json")
mcp_client.CONFIG_LOCAL_JSON_PATH = _LOCAL_JSON
mcp_client.CONFIG_LOCAL_PATH = os.path.join(os.environ["LONGRUN_CONFIG_DIR"], "mcp_clients.local.yaml")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


ACCOUNT_IDS = ("connector/github", "connector/mail", "connector/calendar")
NEW_IDS = ("connector/mail", "connector/calendar")
_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")

with open(os.path.join(REPO, "src", "longrun", "core", "market_catalog.json"),
          encoding="utf-8") as f:
    RAW = {i["id"]: i for i in json.load(f)["items"]}


def raw(cid):
    return RAW.get(cid) or {}

# ── A: the three account connectors ship ────────────────────────────────────
for cid in ACCOUNT_IDS:
    check("A %s is in the shipped catalogue as a connector" % cid,
          cid in RAW and raw(cid).get("kind") == "connector", list(RAW))
for cid in ACCOUNT_IDS:
    check("A %s declares a non-empty keys list" % cid,
          isinstance(raw(cid).get("keys"), list) and len(raw(cid)["keys"]) >= 1,
          raw(cid).get("keys"))

# ── B: keys are NAMES, never values ─────────────────────────────────────────
for cid in ACCOUNT_IDS:
    keys = raw(cid).get("keys") or []
    check("B %s keys are env-var NAMES only (no '=', no value)" % cid,
          all(_NAME.match(k) and "=" not in k and len(k) <= 64 for k in keys), keys)
blob = json.dumps({cid: raw(cid) for cid in NEW_IDS})
check("B no new entry embeds a credential-looking literal",
      not re.search(r"(password|token|secret)\s*[:=]\s*[\"'][^\"'${]{8,}", blob, re.I), blob[:200])

# ── C: available() lists them, key state false where unset, scope declared ──
for cid in NEW_IDS:
    for k in raw(cid).get("keys") or []:
        os.environ.pop(k, None)
try:
    res = connectors.available()
    rows = {c["id"]: c for c in res["connectors"]}
    raised = ""
except Exception as e:  # noqa: BLE001 — the pin is exactly that this must not raise
    res, rows, raised = {}, {}, repr(e)
check("C1 available() returns without raising", bool(res.get("ok")) and not raised, raised)
for cid in ACCOUNT_IDS:
    check("C2 available() lists %s" % cid, cid in rows, sorted(rows))
for cid in NEW_IDS:
    row = rows.get(cid) or {}
    check("C3 %s key state is reported by NAME, false where unset" % cid,
          [k["name"] for k in row.get("keys") or []] == (raw(cid).get("keys") or [])
          and all(k["set"] is False for k in row.get("keys") or [])
          and row.get("missing") == (raw(cid).get("keys") or []), row.get("keys"))
    check("C4 %s declares a scope in the panel row" % cid,
          isinstance(row.get("scope"), str) and len(row["scope"]) >= 10, row.get("scope"))
check("C5 the mail scope is honest: reading is in, unconfigured sending is out",
      "read" in (rows.get("connector/mail") or {}).get("scope", "").lower()
      and "smtp" in (rows.get("connector/mail") or {}).get("scope", "").lower(),
      (rows.get("connector/mail") or {}).get("scope"))

# ── D: server blocks are mcpServers-valid under the install path's converter ─
for cid in NEW_IDS:
    if cid not in RAW:
        check("D %s server block present" % cid, False, "missing entry")
        continue
    item = raw(cid)
    converted = mcp_client.servers_to_clients({item["name"]: item["server"]})
    spec = converted.get(item["name"]) or {}
    check("D1 %s server converts through servers_to_clients" % cid,
          bool(spec) and bool(spec.get("command") or spec.get("url")), converted)
    env = spec.get("env") or {}
    check("D2 %s credentials reach the server only as ${NAME} placeholders" % cid,
          bool(env) and all(env.get(k) == "${%s}" % k for k in item["keys"]), env)
    check("D3 %s is installable by the catalogue rule (server with command/url)" % cid,
          bool(item["server"].get("command") or item["server"].get("url")))

# ── E: install lands DISABLED, in the redirected local file only ────────────
for cid in NEW_IDS:
    if cid not in RAW:
        check("E %s installable" % cid, False, "missing entry")
        continue
    out = connectors.install(cid)
    check("E1 installing %s succeeds" % cid, out.get("ok") is True, out)
clients = mcp_client.load_doc().get("clients") or {}
for cid in NEW_IDS:
    name = raw(cid).get("name") or cid
    check("E2 the %s client lands DISABLED" % name,
          clients.get(name, {}).get("enabled") is False, clients.get(name))
check("E3 the write went to the isolated local JSON, not the operator file",
      os.path.isfile(_LOCAL_JSON), _LOCAL_JSON)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
