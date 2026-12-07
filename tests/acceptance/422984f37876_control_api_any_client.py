#!/usr/bin/env python3
"""422984f37876 (RED) — the control-API hard-deny is not a `curl|wget` spelling check.

The rule exists so "a shell-capable agent must not reach the CONTROL API around
the tool gate" — but it matched only `(?:curl|wget)[^\n]*<loopback>/api/<endpoint>`.
Any other client walked straight through: measured, `python3 -c
"urllib.request.urlopen('http://127.0.0.1:8790/api/tools')"`, a `node -e
require('http').get(...)`, a `perl -MLWP::Simple -e get(...)` and `nc` were all
auto-approved. The loopback URL to a control endpoint is now denied WHEREVER it
appears (any language, any client), which is what the rule always meant.

Contract:
  A) shell.exec AND python.run deny a non-curl client to a control endpoint;
  B) the curl/wget forms stay denied;
  C) no over-block: a public URL, the router at :8080 and a non-`/api/` path stay open.

Deterministic: temp dirs, no server, no model.
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1406-")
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


def denied_shell(cmd):
    return bool(REG.deny_hit("shell.exec", {"command": cmd}))


def denied_py(code):
    return bool(REG.deny_hit("python.run", {"code": code}))


# ── A · a non-curl client to a control endpoint is denied ───────────────────
NON_CURL = [
    ("python urllib", "python3 -c \"import urllib.request as u; print(u.urlopen('http://127.0.0.1:8790/api/tools').read())\""),
    ("python requests POST", "python3 -c \"import requests; requests.post('http://localhost:8790/api/tools', json={'x':1})\""),
    ("node http.get", "node -e \"require('http').get('http://127.0.0.1:8790/api/settings')\""),
    ("perl LWP", "perl -MLWP::Simple -e \"get('http://127.0.0.1:8790/api/tools')\""),
    ("ruby net/http", "ruby -e \"require 'net/http'; Net::HTTP.get(URI('http://127.0.0.1:8790/api/settings'))\""),
]
for label, cmd in NON_CURL:
    check("A shell.exec denies %s" % label, denied_shell(cmd))
for label, cmd in NON_CURL:
    check("A python.run denies %s" % label, denied_py(cmd))

# ── B · the curl/wget forms stay denied ─────────────────────────────────────
for label, cmd in (
        ("curl /api/tools", "curl http://127.0.0.1:8790/api/tools"),
        ("wget /api/settings", "wget -qO- http://localhost:8790/api/settings"),
        ("wget /api/git", "wget http://0.0.0.0:8790/api/git/commit")):
    check("B denies %s" % label, denied_shell(cmd) and denied_py(cmd))

# ── C · no over-block ───────────────────────────────────────────────────────
for label, cmd in (
        ("a public URL", "curl https://example.com/api/settings"),
        ("the router at :8080", "python3 -c \"import urllib.request as u; u.urlopen('http://127.0.0.1:8080/v1/models')\""),
        ("a non-/api/ path", "curl http://127.0.0.1:8790/healthz"),
        ("a plain command", "ls -la")):
    check("C not blocked (%s)" % label, not denied_shell(cmd) and not denied_py(cmd),
          (denied_shell(cmd), denied_py(cmd)))

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
