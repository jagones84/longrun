#!/usr/bin/env python3
"""68128c9d291e — the per-session THREAD ledger is a SIBLING of SESSIONS_DIR.

Defect (measured 2026-12-01): `paths.THREADS_DIR` defaulted to
`DATA_DIR/threads` while `LONGRUN_SESSIONS_DIR` was the documented scratch
switch. A test that pointed ONLY `LONGRUN_SESSIONS_DIR` at a temp dir still
wrote `threads/<sid>.json` into the operator's LIVE data home, because the two
per-session stores (both keyed by the SAME session id) resolved to two different
roots whenever only one override was set. The live home held **33 non-hex
fixture ids** (`sess_master`, `sess_coder1`, `v418s`, `zz-probe-compact`,
`e3684d931378*`, …) — every battery run re-created them, so the 24c0503f2a78 orphan sweep could
never age them out.

Fix: `THREADS_DIR` is now a SIBLING of `SESSIONS_DIR`
(`threads/<sid>.json` beside `sessions/<sid>.json`). With `SESSIONS_DIR` at its
default this is byte-for-byte `DATA_DIR/threads`, so PRODUCTION IS UNCHANGED; an
explicit `LONGRUN_THREADS_DIR` still wins.

Deterministic: temp dirs, subprocess re-imports, no model, no network, no server.
Run: python3 tests/acceptance/68128c9d291e_threads_dir_sessions_sibling.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1386-")

# The keys that decide where the stores resolve; the parent's own values must
# never colour a probe, so every case removes them and sets only what it tests.
_OVERRIDES = ("LONGRUN_SESSIONS_DIR", "LONGRUN_THREADS_DIR", "LONGRUN_DATA_DIR",
              "LONGRUN_DATA_HOME", "LONGRUN_CONFIG_DIR")

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _env(extra):
    e = {k: v for k, v in os.environ.items() if k not in _OVERRIDES}
    e["PYTHONPATH"] = SRC
    e.update(extra)
    return e


def paths_probe(extra):
    """Re-import `longrun.util.paths` in a fresh process and print the anchors."""
    code = ("import json;from longrun.util import paths as p;"
            "print(json.dumps({'SESSIONS_DIR':p.SESSIONS_DIR,"
            "'THREADS_DIR':p.THREADS_DIR,'DATA_DIR':p.DATA_DIR}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO,
                         env=_env(extra), capture_output=True, text=True)
    if out.returncode != 0:
        return {"error": (out.stderr or out.stdout or "").strip()[-300:]}
    return json.loads(out.stdout.strip().splitlines()[-1])


# ── A · only LONGRUN_SESSIONS_DIR → the thread ledger follows it ─────────────
SCRATCH = os.path.join(TMP, "scratch")
a = paths_probe({"LONGRUN_SESSIONS_DIR": os.path.join(SCRATCH, "sessions")})
check("A1 THREADS_DIR is the SIBLING of the overridden SESSIONS_DIR",
      a.get("THREADS_DIR") == os.path.join(SCRATCH, "threads"), a)
check("A2 THREADS_DIR is NOT the live home's threads/",
      a.get("THREADS_DIR") != os.path.join(a.get("DATA_DIR", ""), "threads"), a)

# ── B · an explicit LONGRUN_THREADS_DIR still wins ──────────────────────────
SCRATCH2 = os.path.join(TMP, "explicit")
b = paths_probe({"LONGRUN_SESSIONS_DIR": os.path.join(SCRATCH, "sessions"),
                 "LONGRUN_THREADS_DIR": SCRATCH2})
check("B1 explicit LONGRUN_THREADS_DIR wins over the sibling default",
      b.get("THREADS_DIR") == SCRATCH2, b)

# ── C · LONGRUN_DATA_DIR alone still routes threads under DATA_DIR ───────────
SCRATCH3 = os.path.join(TMP, "dataonly")
c = paths_probe({"LONGRUN_DATA_DIR": SCRATCH3})
check("C1 DATA_DIR-only override → THREADS_DIR == DATA_DIR/threads",
      c.get("THREADS_DIR") == os.path.join(SCRATCH3, "threads"), c)

# ── D · PRODUCTION INVARIANT: default SESSIONS_DIR ⇒ DATA_DIR/threads ────────
d = paths_probe({})
check("D1 default THREADS_DIR == DATA_DIR/threads (production unchanged)",
      d.get("THREADS_DIR") == os.path.join(d.get("DATA_DIR", ""), "threads"), d)
check("D2 new rule holds: THREADS_DIR == dirname(SESSIONS_DIR)/threads",
      d.get("THREADS_DIR") == os.path.join(os.path.dirname(d.get("SESSIONS_DIR", "") or "x"), "threads"), d)

# ── E · the WRITE follows: a scratch session's ledger never hits the live home ─
SID = "v1386probe"
sd = os.path.join(SCRATCH, "sessions")
os.makedirs(sd, exist_ok=True)
writer = (
    "import sys;sys.path.insert(0, %r);"
    "from longrun.memory import threads;"
    "from longrun.util import paths as p;"
    "threads.record({'id': %r, 'messages': []}, role='user', text='hi');"
    "print(p.THREADS_DIR)"
) % (SRC, SID)
w = subprocess.run([sys.executable, "-c", writer], cwd=REPO,
                   env=_env({"LONGRUN_SESSIONS_DIR": sd}),
                   capture_output=True, text=True)
check("E1 the write subprocess ran", w.returncode == 0,
      (w.stderr or "").strip()[-200:])
check("E2 the ledger landed in the SCRATCH sibling threads/",
      os.path.isfile(os.path.join(SCRATCH, "threads", SID + ".json")),
      os.listdir(os.path.join(SCRATCH, "threads")) if os.path.isdir(os.path.join(SCRATCH, "threads")) else "no dir")
_live_home = d.get("DATA_DIR") or ""
_leaked = os.path.join(_live_home, "threads", SID + ".json")
check("E3 nothing leaked into the LIVE home's threads/",
      not (os.path.isfile(_leaked)), _leaked)

print("---")
ok = len(CHECKS) - len(FAILED)
print("68128c9d291e: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
