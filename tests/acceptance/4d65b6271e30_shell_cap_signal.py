#!/usr/bin/env python3
"""4d65b6271e30 — a capped shell reply says how much was dropped.

Same class as 8cfb173d462b (fs.read) and 69d14c050674 (glob.list). `tools/term.py` capped the
captured stdout at `CAPTURE_MAX` (`limits.shell_capture_max`, default 200000) and
replaced the rest with a bare `[output truncated]` — the size, and the fact that a
re-run could narrow it, were both hidden. A 2026 context-engineering survey
(Arize) names "truncating content in a way that hints at what else can be
accessed" as what the best harnesses do; the Pi/OpenClaw read tool prints a
continuation line.

  A  text under the cap is returned unchanged
  B  text over the cap is cut to the cap and marked
  C  the marker names the shown count AND the total (the dropped size is visible)
  D  EXACTLY the cap is not "truncated" (nothing was dropped)
  E  both the served path and the timeout path use the ONE helper (no second truth)

Deterministic and offline: the pure helper + a source pin, no server, no shell.
Run: python3 tests/acceptance/4d65b6271e30_shell_cap_signal.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="v1397-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.tools import term as T  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


CAP = int(T.CAPTURE_MAX)

# ── A · text under the cap is unchanged ──────────────────────────────────────
small = "hello world\n"
check("A1 small output is returned unchanged", T._cap_output(small) == small)

# ── B · over the cap is cut and marked ───────────────────────────────────────
big = "x" * (CAP + 5000)
out = T._cap_output(big)
check("B1 the head is kept (the first CAP chars)", out.startswith("x" * CAP))
check("B2 a truncation marker is present", "output truncated" in out)

# ── C · the marker names the shown count AND the total ───────────────────────
check("C1 the marker names the cap that was shown",
      "first %d of %d chars" % (CAP, len(big)) in out, out[-90:])
check("C2 the marker points at a way to see the rest",
      "redirect to a file" in out)

# ── D · EXACTLY the cap is not truncated ─────────────────────────────────────
exact = "y" * CAP
check("D1 a reply of exactly the cap is not truncated", T._cap_output(exact) == exact)
# D2 pins the OFF-BY-ONE on the kept side: the body before the marker must be
# EXACTLY CAP chars — a helper that kept CAP+1 or CAP-1 would still satisfy B1
# (startswith) and C1 (the counts are printed from the caller's arithmetic), so
# only measuring the kept body separates "cut at the cap" from "cut near it".
body = out.split("\n[output truncated")[0]
check("D2 the kept body is exactly CAP chars (no off-by-one)", len(body) == CAP, len(body))

# ── E · one helper, both paths (regression pin) ──────────────────────────────
with open(os.path.join(SRC, "longrun", "tools", "term.py"), encoding="utf-8") as f:
    src = f.read()
check("E1 the served path caps through the helper", 'text = _cap_output(text)' in src)
check("E2 the timeout path caps through the helper too",
      src.count("text = _cap_output(text)") == 2, src.count("text = _cap_output(text)"))
check("E3 the raw silent marker is gone", '"[output truncated]"' not in src)

print("---")
ok = len(CHECKS) - len(FAILED)
print("4d65b6271e30: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
