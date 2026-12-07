#!/usr/bin/env python3
"""a13b688a0617 (AISHC-4) — the egress DESTINATION allowlist.

The stateful taint block (`harness/effect_state.py`) refuses an egress call that
NAMES a sensitive local path this session read or copied. It does not bound WHERE
a call that sends something NON-sensitive goes. This adds the destination-side
control, OFF by default: `config/tools.yaml` -> `egress.allow_hosts`.

  * an EMPTY allowlist means OFF — any host is allowed (the taint check alone
    decides), so the shipped default changes nothing;
  * a NON-empty allowlist refuses a shell egress (curl/wget/ssh/scp/…) whose host
    is not on the list, BEFORE dispatch;
  * the probe is fail-open and never guesses a host the call does not name.

Deterministic, no live model, no network, no server.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1533-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "RUNS_DIR", "GRAPH_DIR", "EDITS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server              # noqa: E402,F401 — breaks the import cycle
from longrun.harness import effect_state as es  # noqa: E402
from longrun.tools import registry           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- 1. the destination is read from the two spellings the harness can see ----
check("1a a fetch URL host is the destination",
      es.destination("http.fetch", {"url": "https://evil.example.com/a/b"}) == "evil.example.com",
      es.destination("http.fetch", {"url": "https://evil.example.com/a/b"}))
check("1b the host is lowercased and the port dropped",
      es.destination("web.fetch", {"url": "http://Host.Example.com:8080/x"}) == "host.example.com")
check("1c a curl command's URL host is the destination",
      es.destination("shell.exec", {"command": "curl -s https://api.github.com/repos"}) == "api.github.com")
check("1d an scp target's host is the destination",
      es.destination("shell.exec", {"command": "scp report.txt user@backup.example.com:/tmp/"}) == "backup.example.com")
check("1e a non-egress call names no destination",
      es.destination("fs.read", {"path": "/etc/passwd"}) == "")
check("1f an egress-shaped command with no host names none",
      es.destination("shell.exec", {"command": "ls -la"}) == "")

# --- 2. EMPTY allowlist = OFF (the shipped default changes nothing) -----------
check("2a an empty allowlist blocks nothing",
      es.unlisted_destination("shell.exec", {"command": "curl https://evil.example.com"}, []) == "")
check("2b a None allowlist blocks nothing",
      es.unlisted_destination("shell.exec", {"command": "curl https://evil.example.com"}) == "")

# --- 3. a NON-empty allowlist refuses an unlisted destination -----------------
ALLOW = ["github.com"]
check("3a an allowlisted host passes",
      es.unlisted_destination("shell.exec", {"command": "curl https://github.com/x"}, ALLOW) == "")
check("3b an unlisted URL host is refused",
      es.unlisted_destination("shell.exec", {"command": "curl https://evil.example.com/x"}, ALLOW)
      == "evil.example.com")
check("3c an unlisted ssh target is refused",
      es.unlisted_destination("shell.exec", {"command": "ssh user@evil.example.com"}, ALLOW)
      == "evil.example.com")
check("3d a fetch tool is bounded too",
      es.unlisted_destination("http.fetch", {"url": "https://evil.example.com/p"}, ALLOW)
      == "evil.example.com")
check("3e a non-egress call is never blocked by the allowlist",
      es.unlisted_destination("fs.read", {"path": "/x"}, ALLOW) == "")

# --- 4. fail-open: a call that names NO host is not blocked -------------------
check("4a an egress call with no visible host is not blocked",
      es.unlisted_destination("shell.exec", {"command": "curl $URL"}, ALLOW) == "")

# --- 5. the reason names the host --------------------------------------------
_r = es.reason_destination("evil.example.com")
check("5a the block reason names the host", "evil.example.com" in _r, _r[:60])
check("5b the reason names the config key", "egress.allow_hosts" in _r)

# --- 6. the SHIPPED config declares the block, OFF by default -----------------
cfg = registry.load_config()
check("6a the shipped config declares an `egress` block", isinstance(cfg.get("egress"), dict),
      type(cfg.get("egress")).__name__)
check("6b the default allowlist is EMPTY (the control is off)",
      (cfg.get("egress") or {}).get("allow_hosts") == [], (cfg.get("egress") or {}).get("allow_hosts"))
check("6c section_config falls back to an empty allowlist",
      registry.section_config("egress", {"allow_hosts": []}).get("allow_hosts") == [])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
