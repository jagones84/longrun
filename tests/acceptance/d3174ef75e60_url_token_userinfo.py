#!/usr/bin/env python3
"""d3174ef75e60 (RED) — the secret scrubber also redacts a TOKEN-ONLY URL userinfo.

`_scrub_result_secrets` redacts a `user:token@` URL credential by pattern (29bf71f5ec10),
but the token-only form (`https://<token>@host`, GitHub/Forgejo PAT auth) was a
documented "known gap": with no colon, nothing matched, so a pasted clone URL in a
log the model reads leaked an UNKNOWN credential (one Longrun knows is already
redacted by value). d3174ef75e60 adds `_URL_TOKEN_USERINFO`: the web schemes only
(`ssh://`/`git://` `user@` is a username) and a long, colon-free userinfo (>= 20).

Contract:
  A) a token-only userinfo on http(s)/ftp(s) is redacted (>= 20 chars), and a
     shorter one is left alone (no over-redaction of an ordinary username);
  B) `ssh://`/`git://` userinfo is NOT redacted (a username, not a credential);
  C) the colon form (`user:token@`) is still redacted (no regression);
  D) redaction keeps the scheme and never touches the host.

Deterministic: pure strings, a FAKE token value, no server. Run:
  python3 tests/acceptance/d3174ef75e60_url_token_userinfo.py
"""
import os
import sys
import tempfile

os.environ["LONGRUN_DATA_DIR"] = tempfile.mkdtemp(prefix="sf-v1377-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(os.environ["LONGRUN_DATA_DIR"], _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(os.environ["LONGRUN_DATA_DIR"], "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T  # noqa: E402

results = []
FAKE = "ghp_" + "a1b2c3d4e5f6" * 3   # 40 chars, NOT a real secret value


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def scrub(text):
    return T._scrub_result_secrets({"stdout": text})["stdout"]


# ---- A: token-only userinfo ---------------------------------------------------
low = scrub("clone https://%s@github.com/o/r" % FAKE)
check("A1 a token-only https userinfo is redacted",
      "[redacted]" in low and FAKE not in low, low)
ftp = scrub("get ftp://%s@files.example/x" % ("t" * 30))
check("A2 a token-only ftp userinfo is redacted",
      "[redacted]" in ftp and "t" * 30 not in ftp, ftp)
b20 = scrub("https://%s@host/x" % ("a" * 20))
check("A3 a 20-char userinfo (the boundary) is redacted", "[redacted]" in b20, b20)
b19 = scrub("https://%s@host/x" % ("a" * 19))
check("A4 a 19-char userinfo is left alone (no over-redaction)",
      "[redacted]" not in b19 and ("a" * 19) in b19, b19)

# ---- B: ssh/git userinfo is a username, not a credential ----------------------
ssh = scrub("remote ssh://git@github.com/o/r")
check("B1 an ssh userinfo is NOT redacted", "[redacted]" not in ssh, ssh)
git = scrub("git://%s@host/o/r" % ("z" * 40))
check("B2 a git:// userinfo is NOT redacted (scheme excluded)",
      "[redacted]" not in git and ("z" * 40) in git, git)

# ---- C: the colon form is a regression guard ----------------------------------
colon = scrub("https://user:%s@github.com/o/r" % FAKE)
check("C1 the user:token@ form is still redacted",
      "[redacted]" in colon and FAKE not in colon, colon)

# ---- D: shape is preserved ----------------------------------------------------
check("D1 the scheme survives, the host is untouched",
      low.startswith("clone https://[redacted]@github.com/o/r"), low)
nested = T._scrub_result_secrets({"a": ["x", "see https://%s@h/p" % FAKE]})["a"][1]
check("D2 the scrub walks nested containers",
      "[redacted]" in nested and FAKE not in nested, nested)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
