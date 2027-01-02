#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a connector is an MCP preset plus the key NAMES it needs.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""9064fade0bec — a connector is an MCP preset plus the key NAMES it needs.

  A  an empty catalogue means no connector, and the note is explicit about names
  B  a connector reports each key as set/missing — a NAME, never a value
  C  installing one lands the client DISABLED, exactly like a pasted server
  D  the install reports what is still missing before the operator enables it
  E  testing an unknown connector is refused by name
  F  the Settings panel is one view over the same two owners (catalogue + MCP file)
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

_TMP = tempfile.mkdtemp(prefix="sf-v1021-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "data", "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import connectors, market  # noqa: E402
from longrun.interop import mcp_client  # noqa: E402

# 9064fade0bec isolation: `mcp_client` resolves its local JSON from the REPO (not from
# LONGRUN_CONFIG_DIR), so an install in this test would otherwise write a fake
# server into the OPERATOR's live config/mcp_clients.local.json — the same class
# of defect 0781960d877f/725f250ea9e0 fixed for the memory store. Point the module's own paths at
# the temp home BEFORE any install.
_LOCAL_JSON = os.path.join(os.environ["LONGRUN_CONFIG_DIR"], "mcp_clients.local.json")
mcp_client.CONFIG_LOCAL_JSON_PATH = _LOCAL_JSON
mcp_client.CONFIG_LOCAL_PATH = os.path.join(os.environ["LONGRUN_CONFIG_DIR"], "mcp_clients.local.yaml")

UI = _read_spa(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def write_catalog(items):
    path = market._local_catalog_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema": market.SCHEMA, "items": items}, f)


# ── A: the shipped connectors are listed, and the note says why ─────────────
res = connectors.available()
bundled = [c["id"] for c in res["connectors"]]
check("A1 the shipped connectors are listed (GitHub among them)",
      res["ok"] and "connector/github" in bundled, bundled)
check("A2 the note states that only key NAMES are returned",
      "names only" in res.get("note", ""), res.get("note"))

# ── B: key state, names only ────────────────────────────────────────────────
write_catalog([
    {"id": "connector/db", "kind": "connector", "name": "db", "title": "Database",
     "description": "query the ops database", "category": "Developer Tools",
     "server": {"command": "npx", "args": ["-y", "db-mcp"],
                "env": {"DB_TOKEN": "${TEST_CONN_KEY}"}},
     "keys": ["TEST_CONN_KEY", "OTHER_CONN_KEY"]},
])
os.environ.pop("TEST_CONN_KEY", None)
os.environ.pop("OTHER_CONN_KEY", None)


def conn_row():
    """The connector this test declared, by id — the shipped ones are also listed."""
    rows = {c["id"]: c for c in connectors.available()["connectors"]}
    return rows["connector/db"]


row = conn_row()
check("B1 the connector is listed with its declared keys",
      [k["name"] for k in row["keys"]] == ["TEST_CONN_KEY", "OTHER_CONN_KEY"], row["keys"])
check("B2 a key without a value reads set=false",
      all(k["set"] is False for k in row["keys"]) and row["missing"] == ["TEST_CONN_KEY", "OTHER_CONN_KEY"])
os.environ["TEST_CONN_KEY"] = "super-secret-value"
row = conn_row()
check("B3 a key present in the environment reads set=true",
      row["keys"][0]["set"] is True and row["missing"] == ["OTHER_CONN_KEY"])
check("B4 the VALUE never leaves the keys owner",
      "super-secret-value" not in json.dumps(row), row)

# ── C: install lands the client DISABLED ────────────────────────────────────
res = connectors.install("connector/db")
check("C1 the connector installs", res.get("ok") is True, res.get("error") or res)
clients = mcp_client.load_doc().get("clients") or {}
check("C2 the client is in the MCP document", "db" in clients, list(clients))
check("C3 … and is DISABLED (opt-in, exactly like a pasted server)",
      clients.get("db", {}).get("enabled") is False, clients.get("db"))
check("C4 the write went to the local JSON, not the tracked file",
      os.path.isfile(_LOCAL_JSON), _LOCAL_JSON)
check("C5 the installed record exists for the marketplace's Manage view",
      any(r["id"] == "connector/db" for r in market.installed()["installed"]))

# ── D: what is still missing, said before enabling ──────────────────────────
check("D1 the install reports the remaining key by NAME",
      res.get("missing_keys") == ["OTHER_CONN_KEY"], res.get("missing_keys"))
check("D2 the note tells the operator the next step",
      "set" in res.get("note", "") and "test" in res.get("note", ""), res.get("note"))

# ── E: unknown ids are refused ──────────────────────────────────────────────
bad = connectors.install("connector/ghost")
check("E1 installing an unknown connector is refused by name",
      bad.get("ok") is False and "unknown item" in bad.get("error", ""), bad)
check("E2 testing an unknown connector is refused by name",
      "unknown connector" in connectors.test("connector/ghost").get("error", ""))

# ── E3: a declared key that is NOT set is named BEFORE any connection ───────
# A missing credential used to reach the server as a literal `${VAR}` and come
# back as a bare HTTP 400; the panel must say which key is missing instead.
_UNSET = "LONGRUN_TEST_KEY_THAT_IS_NEVER_SET_7F3A"
os.environ.pop(_UNSET, None)
write_catalog([
    {"id": "connector/nokey", "kind": "connector", "name": "nokey", "title": "Needs a key",
     "server": {"type": "http", "url": "https://example.invalid/mcp",
                "headers": {"Authorization": "Bearer ${%s}" % _UNSET}},
     "keys": [_UNSET]},
])
res_nokey = connectors.test("connector/nokey") if connectors.install("connector/nokey")["ok"] \
    else {"error": "install failed"}
check("E3 an unset declared key is named, and no connection is attempted",
      res_nokey.get("ok") is False and _UNSET in res_nokey.get("error", "")
      and res_nokey.get("missing_keys") == [_UNSET], res_nokey)

# ── F: the panel reads the same two owners ─────────────────────────────────
check("F1 the Settings panel exists as its own category",
      'data-cat="connectors"' in UI and '["connectors", "Connectors"]' in UI)
check("F2 it loads the real route", 'api("GET", "/api/connectors")' in UI)
check("F3 install and test go through their own routes",
      'api("POST", "/api/connectors/install"' in UI and 'api("POST", "/api/connectors/test"' in UI)
check("F4 the panel shows key state as a NAME with a tick/cross",
      'k.name + (k.set ? " ✓" : " ✗")' in UI)
check("F5 it never asks for or renders a key value",
      "key value" not in UI.split('data-cat="connectors"')[1].split("data-cat=")[0].lower())
check("F6 a connector that is not installable cannot be installed from the panel",
      "b.disabled = !c.installable;" in UI)

print("\n---\nv1021: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
