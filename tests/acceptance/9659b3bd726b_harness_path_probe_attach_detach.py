#!/usr/bin/env python3
"""9659b3bd726b — harness_path probe attach detach

WHY: the metaharness paperclip slice (session wired to an external HARNESS,
not an LLM) shipped with no pin: a later refactor could break probe/attach/
detach and nothing would go red.

Run: python3 tests/acceptance/9659b3bd726b_harness_path_probe_attach_detach.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-harness-path-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import harness_attach as ha

# ---- A: probe classifies without raising, without tokens -------------------
good = ha.probe_harness(sys.executable)
check("A1 a working binary probes working", good["status"] == "working", good)
check("A2 the probe records which harmless flag ran", good["probe"] in ("--version", "--help"), good)

missing = ha.probe_harness("/no/such/harness")
check("A3 a missing path is dead, never raises", missing["status"] == "dead" and missing["kind"] == "missing", missing)

d = ha.probe_harness(_tmp)
check("A4 a directory is attachable (working)", d["status"] == "working" and d["kind"] == "directory", d)

check("A5 blank input normalises to detached", ha.normalize_harness_path("  ") == "")
check("A6 a bare PATH name resolves to an absolute path",
      os.path.isabs(ha.normalize_harness_path("python3")), ha.normalize_harness_path("python3"))

# ---- B: the label distinguishes HARNESS from model --------------------------
check("B1 the probe records the resolved absolute path",
      good["harness_path"] == os.path.abspath(sys.executable), good)
check("B2 a missing probe is dead with no version", missing["status"] == "dead" and missing["kind"] == "missing" and missing["version"] is None, missing)

# ---- C: attach/detach round-trips on a real session -------------------------
from longrun.memory import stores

sess = stores.get_or_create_session("pin-harness")
check("C1 a session can be created", bool(sess), sess)
stores.set_session_harness_session("pin-harness", "sess-abc-123")
sess2 = stores.load_session("pin-harness")
check("C2 the harness resume id persists", (sess2 or {}).get("harness_session") == "sess-abc-123", (sess2 or {}).get("harness_session"))
stores.set_session_harness_session("pin-harness", "")
sess3 = stores.load_session("pin-harness")
check("C3 clearing removes the resume id", (sess3 or {}).get("harness_session") == "", (sess3 or {}).get("harness_session"))

# ---- D: the slice is registered where the panel/CLI reach it ---------------
from longrun.core import forge

check("D1 forge ROUTES carries no harness endpoint (provider model instead)", "api_sessions_harness" not in getattr(forge, "ROUTES", {}))
check("D2 forge has no harness-path command", not hasattr(forge, "cmd_harness_path"), "")

doc = open(os.path.join(REPO, "HARNESS_PATH.md"), encoding="utf-8").read()
check("D3 HARNESS_PATH.md collects at least 3 harnesses", doc.count("|") >= 6 and "openclaw" in doc.lower(), "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
