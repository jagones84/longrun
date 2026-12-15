#!/usr/bin/env python3
"""4a4a8bfb1245 — hook drops are named and the shipped git guard blocks on failure.

WHY (measured 2026-12-15 on dd7b6e97): the shipped PreToolUse git guard
(`config/hooks.yaml`, `python3 scripts/hooks/guard_git.py`, timeout 10, NO
`block_on_fail`) returned `blocked=False` on a crash (exit 1), a timeout (124)
and a missing interpreter (127) — the shared-checkout protection vanished in
silence. A hooks file with broken YAML, or ONE malformed row (`timeout_secs:
'10s'` raised out of the loop), produced an EMPTY hook list and no event at all.
arXiv:2612.16477 §7.4: a security gate fails CLOSED on every failure mode.

Contract:
  A) the shipped config/hooks.yaml marks the git guard PreToolUse block_on_fail: true;
  B) a broken hooks file (parse error, not a mapping, hooks not a list) publishes
     `hook.error` and never returns a silent [];
  C) one malformed row is NAMED (`hook.error`) and does NOT zero the valid rows:
     unknown event, missing command and non-mapping rows are dropped, a bad
     `timeout_secs` keeps running at DEFAULT_TIMEOUT;
  D) `block_on_fail: true` makes a hook TIMEOUT (124) block the PreToolUse call;
  E) a missing hooks file stays the documented silent [] (no hooks configured).

Deterministic: temp YAML files, `_fire` captured, no server, no model.
Run: python3 tests/acceptance/4a4a8bfb1245_hook_drops_are_named_and_the_shipped_git_guard_blocks_on_failure.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ.setdefault("LONGRUN_DATA_DIR", tempfile.mkdtemp(prefix="sf-hookd-"))

import yaml  # noqa: E402

from longrun.tools import hooks as H  # noqa: E402

RESULTS = []
FIRED = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


H._fire = lambda kind, **d: FIRED.append((kind, d))

TMP = tempfile.mkdtemp(prefix="sf-hookd-")


def write(name, body):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)
    return p


def errors():
    return [d for k, d in FIRED if k == "hook.error"]


# ---- A: the shipped guard blocks on failure --------------------------------
with open(os.path.join(REPO, "config", "hooks.yaml"), encoding="utf-8") as f:
    shipped = yaml.safe_load(f) or {}
guard = [h for h in (shipped.get("hooks") or [])
         if isinstance(h, dict) and h.get("event") == "PreToolUse"
         and "guard_git.py" in str(h.get("command") or "")]
check("A1 the shipped PreToolUse git guard sets block_on_fail: true",
      len(guard) == 1 and guard[0].get("block_on_fail") is True, guard)

# ---- B: a broken hooks file is NAMED, never a silent [] --------------------
FIRED.clear()
BROKEN = write("broken.yaml", "hooks: [oops\n  - event: PreToolUse\n")
out = H._read_hooks(BROKEN)
check("B1 broken YAML -> [] AND a hook.error", out == [] and len(errors()) >= 1, FIRED)
check("B2 the hook.error names the failure", any("error" in d for d in errors()), FIRED)

FIRED.clear()
NOTLIST = write("notlist.yaml", "hooks: not-a-list\n")
out = H._read_hooks(NOTLIST)
check("B3 hooks not a list -> [] AND a hook.error", out == [] and len(errors()) >= 1, FIRED)

# ---- C: one malformed row is named and does NOT zero the valid rows -------
GOOD_ROW = ("  - event: PreToolUse\n"
            "    matcher: '^shell\\.'\n"
            "    command: 'exit 2'\n"
            "    timeout_secs: 5\n")

FIRED.clear()
BAD_EVENT = write("badevent.yaml", "hooks:\n" + GOOD_ROW +
                  "  - event: preToolUse\n    matcher: '^fs\\.'\n    command: 'true'\n")
out = H._read_hooks(BAD_EVENT)
check("C1 an unknown event row is DROPPED, named, and the valid row still loads",
      len(out) == 1 and out[0]["matcher"] == "^shell\\." and len(errors()) >= 1,
      {"loaded": out, "fired": FIRED})

FIRED.clear()
NO_CMD = write("nocmd.yaml", "hooks:\n" + GOOD_ROW +
               "  - event: PreToolUse\n    matcher: '^fs\\.'\n")
out = H._read_hooks(NO_CMD)
check("C2 a row with no command is DROPPED, named, and the valid row still loads",
      len(out) == 1 and len(errors()) >= 1, {"loaded": out, "fired": FIRED})

FIRED.clear()
NOT_MAP = write("notmap.yaml", "hooks:\n" + GOOD_ROW + "  - just-a-string\n")
out = H._read_hooks(NOT_MAP)
check("C3 a non-mapping row is DROPPED, named, and the valid row still loads",
      len(out) == 1 and len(errors()) >= 1, {"loaded": out, "fired": FIRED})

FIRED.clear()
BAD_TMO = write("badtmo.yaml", "hooks:\n" + GOOD_ROW +
                "  - event: PreToolUse\n    matcher: '^fs\\.'\n    command: 'true'\n"
                "    timeout_secs: '10s'\n")
out = H._read_hooks(BAD_TMO)
tmo = [h for h in out if h["matcher"] == "^fs\\."]
check("C4 a bad timeout_secs is NAMED and kept at DEFAULT_TIMEOUT — the row is not lost",
      len(out) == 2 and bool(tmo) and tmo[0]["timeout_secs"] == H.DEFAULT_TIMEOUT
      and len(errors()) >= 1, {"loaded": out, "fired": FIRED})

# ---- D: block_on_fail: true turns a TIMEOUT into a BLOCK -------------------
FIRED.clear()
SLOW = write("slow.yaml", "hooks:\n  - event: PreToolUse\n    matcher: '^shell\\.'\n"
                          "    command: 'sleep 5'\n    timeout_secs: 1\n"
                          "    block_on_fail: true\n")
H.CONFIG = SLOW
H.load(reload=True)
res = H.run("PreToolUse", tool="shell.exec", args={"command": "echo x"})
check("D1 block_on_fail: true makes a hook TIMEOUT (124) block the call",
      res["blocked"] is True and res["results"][0]["exit_code"] == 124
      and "timeout" in str(res.get("reason")), res)

# ---- E: a missing hooks file is the documented default (no hooks) ---------
FIRED.clear()
out = H._read_hooks(os.path.join(TMP, "does-not-exist.yaml"))
check("E1 a missing hooks file stays a silent [] (no hooks configured)",
      out == [] and not FIRED, FIRED)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
