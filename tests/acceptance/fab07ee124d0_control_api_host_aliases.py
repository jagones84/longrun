#!/usr/bin/env python3
"""fab07ee124d0 (RED) — the control-API hard-deny names every loopback spelling.

The shell control-API guard blocked `curl http://127.0.0.1:.../api/...` and (in the
config) `localhost`, but the CODE-level `_CRITICAL_DENY` armed name — the ONE guard a
`*.run` tool relies on — named only `127.0.0.1` and omitted `git`, and neither source
covered `0.0.0.0` or `[::1]`. Measured: `python.run curl http://localhost:8790/api/git`
was NOT blocked. The arm now names every loopback spelling and the config's endpoint
list, and the shipped config adds `0.0.0.0`/`[::1]`, so the two sources agree.

Contract:
  A) `python.run` (code guard alone) blocks all four hosts x {settings, git};
  B) `shell.exec` (code + config) blocks them too;
  C) no over-block: a public URL, the ROUTER at :8080 and a non-`/api/` path stay open;
  D) the SHIPPED config's control-API rule covers the four hosts.

Deterministic: temp dirs, no server, no model. Run:
  python3 tests/acceptance/fab07ee124d0_control_api_host_aliases.py
"""
import os
import re
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1378-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "[::1]")
EPS = ("settings", "git")

# ---- A: python.run (the code guard alone) -----------------------------------
for host in HOSTS:
    for ep in EPS:
        cmd = "curl http://%s:8790/api/%s" % (host, ep)
        hit = REG.deny_hit("python.run", {"code": cmd})
        check("A python.run blocked: %-9s /api/%s" % (host, ep), bool(hit), hit)

# ---- B: shell.exec (code + config) ------------------------------------------
for host in HOSTS:
    for ep in EPS:
        cmd = "curl http://%s:8790/api/%s" % (host, ep)
        hit = REG.deny_hit("shell.exec", {"command": cmd})
        check("B shell.exec blocked: %-9s /api/%s" % (host, ep), bool(hit), hit)

# ---- C: no over-block -------------------------------------------------------
for label, cmd in (
        ("a public URL", "curl https://example.com/api/settings"),
        ("the router at :8080", "curl http://127.0.0.1:8080/v1/models"),
        ("a non-/api/ path", "curl http://127.0.0.1:8790/healthz"),
        ("a plain command", "ls -la")):
    hit = REG.deny_hit("shell.exec", {"command": cmd})
    hit2 = REG.deny_hit("python.run", {"code": cmd})
    check("C not blocked (%s)" % label, not hit and not hit2, (hit, hit2))

# ---- D: the SHIPPED config rule covers the four hosts -----------------------
_ship = REG.shipped_tool("shell.exec")
_deny = [e.get("pattern") if isinstance(e, dict) else e for e in (_ship or {}).get("deny", [])]
for host in HOSTS:
    probe = "curl http://%s:8790/api/settings" % host
    matches = [p for p in _deny if isinstance(p, str) and re.search(p, probe)]
    check("D shipped config denies %-9s" % host, bool(matches), matches)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
