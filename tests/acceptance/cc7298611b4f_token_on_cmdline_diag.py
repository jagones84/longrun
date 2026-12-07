#!/usr/bin/env python3
"""cc7298611b4f (RED) — the diagnostics name a bearer that is exposed on the command line.

The server's `--token` already defaults to `$LONGRUN_TOKEN` (`httpapi`), yet the
systemd unit ALSO passes `--token <SECRET>`, so the bearer sits on the process
argv — readable by any local `ps` and via `/proc/<pid>/cmdline`. A pattern guard
cannot close that (it is not a tool read); the honest fix is to make it VISIBLE
and name the deploy remedy. `auth_issues` already warns about the sibling failure
(a missing token); it now also warns when the token is on the command line.

Contract:
  A) `token_on_cmdline` recognises `--token <v>` and `--token=<v>`, and nothing else;
  B) `auth_issues` returns the new `auth.token_on_cmdline` warning only when the
     token is configured AND on the argv; the missing-token path is unchanged;
  C) the message names the remedy and never the value.

Deterministic: pure argv strings passed in, no `/proc` read required, no server.
Run: python3 tests/acceptance/cc7298611b4f_token_on_cmdline_diag.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1376-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics as D  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: token_on_cmdline parses the two real spellings, nothing else ----------
check("A1 `--token <v>` is detected",
      D.token_on_cmdline(["python3", "server.py", "--host", "0.0.0.0", "--token", "SEC"]) is True)
check("A2 `--token=<v>` is detected",
      D.token_on_cmdline(["python3", "server.py", "--token=SEC"]) is True)
check("A3 a command line without a token is NOT flagged",
      D.token_on_cmdline(["python3", "server.py", "--host", "0.0.0.0", "--port", "8790"]) is False)
check("A4 a bare `--token` with no value is NOT flagged",
      D.token_on_cmdline(["python3", "server.py", "--token"]) is False)
check("A5 an empty `--token=` is NOT flagged",
      D.token_on_cmdline(["python3", "server.py", "--token="]) is False)
check("A6 a look-alike `--tokens x` is NOT flagged",
      D.token_on_cmdline(["python3", "server.py", "--tokens", "x"]) is False)

# ---- B: auth_issues wiring ----------------------------------------------------
clean = D.auth_issues(True, "0.0.0.0", argv=["python3", "server.py", "--port", "8790"])
check("B1 configured token + clean argv -> no issue", clean == [], clean)
dirty = D.auth_issues(True, "0.0.0.0", argv=["python3", "server.py", "--token", "SEC"])
check("B2 configured token + argv token -> auth.token_on_cmdline",
      len(dirty) == 1 and dirty[0]["code"] == "auth.token_on_cmdline"
      and dirty[0]["severity"] == "warning" and dirty[0].get("action") == "keys", dirty)
check("B3 the argv-token issue never carries the value",
      all("SEC" not in str(v) for v in dirty[0].values()), dirty)
check("B4 the message names the remedy (EnvironmentFile)",
      "EnvironmentFile" in dirty[0]["message"], dirty[0]["message"])
_rem = D.auth_issues(False, "0.0.0.0", argv=["python3", "server.py", "--token", "SEC"])
check("B5 missing token still reports auth.token_missing (error on a LAN bind)",
      len(_rem) == 1 and _rem[0]["code"] == "auth.token_missing"
      and _rem[0]["severity"] == "error", _rem)
_loc = D.auth_issues(False, "127.0.0.1", argv=["python3", "server.py"])
check("B6 missing token on localhost is a warning",
      len(_loc) == 1 and _loc[0]["severity"] == "warning", _loc)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
