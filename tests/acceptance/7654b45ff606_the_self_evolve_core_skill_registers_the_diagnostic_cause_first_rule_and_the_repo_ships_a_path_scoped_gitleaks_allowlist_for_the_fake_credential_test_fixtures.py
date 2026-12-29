#!/usr/bin/env python3
"""7654b45ff606 — the diagnostic rule is registered + the gitleaks gate is clean

WHY: spec addendum (diagnostic tool and testability) demands a GENERAL rule —
fix the cause why an error was not auto-fixed BEFORE the instance, and do not
trust a diagnostic until it isolates its own fault — registered in the
self-evolve core skill; and the mandate requires `gitleaks` clean before push,
which the repo was NOT (24 findings, ALL deliberate fake credentials in
redaction test fixtures + historical scratch scripts). This pin locks the rule,
PARSES and validates the allowlist, and RUNS gitleaks where the binary exists.

Deterministic: file reads + TOML parse + an optional local `gitleaks` run
(skipped when the binary is absent). No model, no server, no network.
Run: python3 tests/acceptance/7654b45ff606_*.py
"""
import os
import re
import shutil
import subprocess
import sys

try:
    import tomllib  # py3.11+
except Exception:  # noqa: BLE001
    tomllib = None

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    p = os.path.join(REPO, rel)
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


# --- A. the diagnostic cause-first rule is registered in the self-evolve skill
ge = read("skills/core/gitevolve/SKILL.md")
check("A1 the self-evolve skill exists", bool(ge))
check("A2 it states a land is blocked by a standing diagnostic error",
      "No land with a diagnostic error standing" in ge)
check("A3 it names the design ratchet that blocks the land",
      "check.sh" in ge and "coupling" in ge and "cohesion" in ge)
check("A4 it registers the CAUSE-FIRST rule (fix why it was not auto-caught first)",
      "Diagnostic cause-first" in ge and "BEFORE fixing the reported instance" in ge)
check("A5 it demands the diagnostic isolate its OWN fault",
      "isolate the CHECKER first" in ge)
check("A6 it states the PRECEDENCE (a proven-faulty checker does not block the land)",
      "PRECEDENCE" in ge)

# --- B. the gitleaks config PARSES and is well-formed --------------------------
raw = read(".gitleaks.toml")
cfg = None
if tomllib is not None and raw:
    try:
        cfg = tomllib.loads(raw)
    except Exception as e:  # noqa: BLE001
        cfg = "ERR:" + str(e)
check("B1 the repo ships a .gitleaks.toml", bool(raw))
check("B2 it parses as TOML", isinstance(cfg, dict))
c = cfg if isinstance(cfg, dict) else {}
check("B3 it EXTENDS the default ruleset (real secrets still detected)",
      (c.get("extend") or {}).get("useDefault") is True)
allow = c.get("allowlists") or []
paths = [str(p) for a in allow for p in (a.get("paths") or [])]
check("B4 it allowlists by PATH and does not suppress the rules themselves",
      bool(paths) and not c.get("rules") and not c.get("allowlist"))
def _all_compile(ps):
    try:
        for p in ps:
            re.compile(p)
        return True
    except re.error:
        return False


check("B5 every allowlisted path compiles as a regex",
      bool(paths) and _all_compile(paths))
check("B6 no wildcard-prefix path — exact names only",
      not any(".*" in p for p in paths))
# every allowlisted path must map to a REAL file — present now OR in history
# (some fixtures were renamed to content-hash ids and now live only in history,
# exactly like the historical trash/*.sh scripts). A pattern matching neither
# would be a stale entry that hides nothing real.
def _literal(p):
    return p.replace("\\.", ".")[:-1] if p.endswith("$") else p


def _in_history(lit):
    try:
        r = subprocess.run(["git", "-C", REPO, "log", "--all", "--format=%H", "-1", "--", lit],
                           capture_output=True, text=True, timeout=30)
        return bool(r.stdout.strip())
    except Exception:  # noqa: BLE001
        return False


_bad = [p for p in paths
        if not os.path.isfile(os.path.join(REPO, _literal(p)))
        and not _in_history(_literal(p))]
check("B7 every allowlisted path is a REAL file (present now or in history)", not _bad, _bad)

# --- C. the scan is CLEAN (run it where the binary exists) ---------------------
_gl = shutil.which("gitleaks")
if _gl:
    try:
        _r = subprocess.run([_gl, "detect", "--no-banner", "--redact"],
                            cwd=REPO, capture_output=True, text=True, timeout=180)
        check("C1 `gitleaks detect` reports NO leaks", _r.returncode == 0,
              (_r.stdout or _r.stderr or "")[-200:])
    except Exception as e:  # noqa: BLE001
        check("C1 `gitleaks detect` reports NO leaks", False, str(e))
else:
    print("SKIP C1 gitleaks binary not installed (the config is still validated)")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
