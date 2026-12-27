#!/usr/bin/env python3
"""1c9ac21e71ae — a chat file link OPENS even when the file lives in ANOTHER
session's workspace, and a `file://` URL resolves (2026-12-27).

Operator: chat hyperlinks to files do not open in the editor. The reply linkifier
turns any readable-looking path into a click that calls
`GET /api/fs/read?path=…&session=<VIEWING session>`. The server resolved that path
against the VIEWING session's workspace only, so a link emitted by agent X (whose
file sits in X's workspace) did not resolve when the operator clicked it in
session Y: `{error: not a file}` or `{error: path outside allowed roots}`. A
`file:///abs/path` markdown link reached the resolver unchanged and died the same
way.

The contract this locks:

  A  a bare filename existing ONLY in another session's workspace resolves through
     /api/fs/read with the VIEWING session param (the union of session workspaces);
  B  a `file:///abs/path` (and `file://localhost/abs`) to an existing file resolves;
  C  a hard-denied path (`.env`) is still refused AFTER resolution;
  D  a nonexistent bare name still errors honestly (never fabricates content);
  E  a path outside the union of roots is still refused (the sandbox is intact).

Deterministic: temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/1c9ac21e71ae_chat_file_link_resolves_across_session_workspaces_and_file_urls_open.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-1c9a-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

# Two session workspaces. The VIEWING session is A; the file lives in B, which is
# NOT an ancestor of A and NOT one of the browse roots — the only way it can be
# reached is the union of session workspaces the fix adds.
WS_A = os.path.join(TMP, "ws-a")
WS_B = os.path.join(TMP, "ws-b")
BROWSE = os.path.join(TMP, "browse")
for _d in (WS_A, WS_B, BROWSE):
    os.makedirs(_d, exist_ok=True)
os.environ["LONGRUN_BROWSE_ROOTS"] = BROWSE

# A file that exists ONLY in B, and a plain file in A for the file:// case.
with open(os.path.join(WS_B, "report.md"), "w", encoding="utf-8") as _f:
    _f.write("from session B\n")
with open(os.path.join(WS_A, "local.txt"), "w", encoding="utf-8") as _f:
    _f.write("local\n")
# A hard-denied file in B, to prove the deny runs AFTER resolution.
with open(os.path.join(WS_B, ".env"), "w", encoding="utf-8") as _f:
    _f.write("LONGRUN_TOKEN=secret\n")

from longrun.core import api_v02 as A  # noqa: E402
from longrun.memory import stores as S  # noqa: E402
from longrun.util.fswrite import write_json  # noqa: E402

# Register two REAL sessions so the store's union of workspaces sees B.
write_json(os.path.join(S.SESSIONS_DIR, "sessA.json"),
           {"id": "sessA", "workspace": WS_A, "messages": [], "created": 1})
write_json(os.path.join(S.SESSIONS_DIR, "sessB.json"),
           {"id": "sessB", "workspace": WS_B, "messages": [], "created": 1})

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# A — the bare filename in B resolves when VIEWED from A.
_q = {"path": "report.md", "session": "sessA"}
_r = A.fs_read(_q)
check("A1 a bare filename in another session's workspace resolves",
      str(_r.get("text") or "") == "from session B\n", _r)

# B — a file:// URL to an existing file resolves (both host forms).
_abs_local = os.path.join(WS_A, "local.txt")
_rb = A.fs_read({"path": "file://" + _abs_local, "session": "sessA"})
check("B1 a file:///abs/path link resolves",
      str(_rb.get("text") or "") == "local\n", _rb)
_rb2 = A.fs_read({"path": "file://localhost" + _abs_local, "session": "sessA"})
check("B2 a file://localhost/abs link resolves",
      str(_rb2.get("text") or "") == "local\n", _rb2)

# C — the deny runs AFTER resolution: a bare .env in B is found, then refused.
_rc = A.fs_read({"path": ".env", "session": "sessA"})
check("C1 a hard-denied path is still refused after resolution",
      str(_rc.get("error") or "").startswith("denied"), _rc)
# A file:// URL to the denied file resolves to it, then the deny still fires.
_rc2 = A.fs_read({"path": "file://" + os.path.join(WS_B, ".env"), "session": "sessA"})
check("C2 a file:// URL to a denied path is still refused",
      str(_rc2.get("error") or "").startswith("denied"), _rc2)

# D — a nonexistent bare name errors honestly, with no fabricated content.
_rd = A.fs_read({"path": "no_such_file_xyz.md", "session": "sessA"})
check("D1 a nonexistent bare name errors honestly (no content)",
      bool(_rd.get("error")) and not _rd.get("text"), _rd)

# E — a path outside the union of roots is still refused.
_out = os.path.join(TMP, "outside")
os.makedirs(_out, exist_ok=True)
with open(os.path.join(_out, "secret.txt"), "w", encoding="utf-8") as _f:
    _f.write("secret\n")
_re = A.fs_read({"path": os.path.join(_out, "secret.txt"), "session": "sessA"})
check("E1 a path outside the union of roots is still refused",
      _re.get("error") == "path outside allowed roots", _re)
# A file:// URL to an outside path is refused the same way (the strip never widens).
_re2 = A.fs_read({"path": "file://" + os.path.join(_out, "secret.txt"), "session": "sessA"})
check("E2 a file:// URL outside the union of roots is still refused",
      _re2.get("error") == "path outside allowed roots", _re2)

print("---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
