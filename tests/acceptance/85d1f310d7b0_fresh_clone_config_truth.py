#!/usr/bin/env python3
"""85d1f310d7b0 — a fresh clone is HONEST about its own config (2026-12-06 onboarding).

Operator: *"questa è un'app generica chiunque può clonare … gli endpoint locali
vanno nei config, il diag check deve valutare rispetto ai config che sono propri
dell'utente"*. Two real defects this locks down, both measured on a fresh clone
(booted from `git archive HEAD`: `/` = 200, but the report lied):

1. `health._router_probe` probed `ROUTER_BASE` unconditionally. The llama.cpp
   router is ONE provider, not the harness: an install whose chat model is a
   cloud provider is HEALTHY with :8080 down, yet the probe said `unreachable`
   and one unreachable probe flips the whole report to `degraded`. The probe now
   consults the USER's own config (`rllm.router_in_model_path`) and is
   INFORMATIONAL when the router is not in the model path.
2. `status_payload` reported `router` + the router roster only, so a cloud/fresh
   install showed `models: []` although the user HAS chat models configured. It
   now also carries `router_in_use` and `chat_models` (the configured refs).
3. The README's test count was stale AND unpinned (badge 1270/1270, text
   1269/1269, reality 1272) while claiming "one truth, pinned by 7007850817e8". The
   README now carries the real number, and this test pins it so it cannot drift.

Deterministic: isolated dirs, a DEAD router port, no model, no network.
Run: python3 tests/acceptance/85d1f310d7b0_fresh_clone_config_truth.py
"""
import os
import re
import sys
import tempfile

# The router must be unreachable for this test's premise (a live llama.cpp on the
# developer's box would answer :8080 and hide the defect). Set BEFORE any import.
os.environ["LONGRUN_ROUTER"] = "http://127.0.0.1:9"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1680-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
for _d in ("cfg", "sessions", "home"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import health  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


# ---- A: the router probe consults the USER's config --------------------------
from longrun.model import rllm  # noqa: E402

check("A0 the premise: no configured model is served by this dead router",
      rllm.router_in_model_path() is False, "in_model_path=%s base=%s"
      % (rllm.router_in_model_path(), rllm.ROUTER_BASE))

_ok, _detail, _extra = health._router_probe()
check("A1 a not-in-use router is INFORMATIONAL, not a failure",
      _ok is True and "not in use" in _detail, (_ok, _detail))
check("A2 the probe names the configured router base + the fact it is unused",
      _extra.get("in_model_path") is False
      and _extra.get("router") == rllm.ROUTER_BASE, _extra)

_report = health.collect(probe=True, llm_probe=False)
_router = next((p for p in _report["probes"] if p["name"] == "router"), None)
check("A3 the collected report carries the router probe as OK",
      _router is not None and _router.get("ok") is True, _router)
check("A4 an idle router is NOT in the report's failed probes",
      "router" not in (_report.get("summary", {}).get("probes_failed") or []),
      _report.get("summary", {}).get("probes_failed"))

# ---- B: status carries the user's chat models --------------------------------
from longrun.core import httpapi  # noqa: E402

_sp = httpapi.status_payload()
check("B1 status reports router_in_use as a bool",
      isinstance(_sp.get("router_in_use"), bool), repr(_sp.get("router_in_use")))
check("B2 status still carries the legacy router + models keys",
      "router" in _sp and "models" in _sp, sorted(_sp)[:12])
_chat = _sp.get("chat_models")
check("B3 status lists the USER's configured chat models",
      isinstance(_chat, list) and len(_chat) > 0
      and all((":" in (m.get("ref") or "")) for m in _chat),
      (_chat or [])[:2])
check("B4 a chat_model row names provider + ref + availability",
      all(k in (_chat or [{}])[0] for k in ("ref", "provider", "local", "available")),
      (_chat or [{}])[0])

# ---- C: the README test count is TRUE and pinned -----------------------------
# 2026-12-07: the count must match the battery's OWN discovery, not a `v*` prefix.
# A test ID is now a content hash (`scripts/new_test.py`), so the suite is every
# `tests/acceptance/*.py` MINUS the explicit non-test modules (`NON_TESTS` in
# `tests/battery.sh`: a shared fixture, a conftest) — the SAME rule the battery
# enumerates with. Counting `v*.py` alone silently dropped every hashed test.
#
# 2026-12-08 HARMONISED: two intents, both kept. (a) A second copy of the exclusion
# list IS the defect: `NON_TESTS`/`SLOW_TESTS` are READ from `tests/battery.sh`, the ONE
# place they live, so adding a fixture means editing the battery once. (b) The count
# must come from the REPOSITORY, not the disk: `os.listdir` let an UNTRACKED scratch
# file in `tests/acceptance/` inflate the expected number and turn this pin red for
# every agent while the shipped suite was unchanged. So: tracked files, battery's lists.
_SH = open(os.path.join(REPO, "tests", "battery.sh"), encoding="utf-8").read()


def _sh_list(var):
    """The names in a `VAR="a b c"` assignment in tests/battery.sh."""
    m = re.search(r'^%s="([^"]*)"' % var, _SH, re.MULTILINE)
    return set(m.group(1).split()) if m else set()


_NON_TESTS = _sh_list("NON_TESTS")
_SLOW_TESTS = _sh_list("SLOW_TESTS")


def _git_ls_tests():
    """Every TRACKED `tests/acceptance/*.py` path — the suite the repository ships."""
    import subprocess
    out = subprocess.run(["git", "-C", REPO, "ls-files", "tests/acceptance"],
                         capture_output=True, text=True)
    return [p for p in (out.stdout or "").split() if p.endswith(".py")]


_n = len([p for p in _git_ls_tests()
          if p.split("/")[-1][:-3] not in _NON_TESTS
          and p.split("/")[-1][:-3] not in _SLOW_TESTS])

# 2026-12-09: the count is now COMPUTED BY THE WRITER, not here. `tests/badge_sync.py`
# owns the definition (battery's own NON_TESTS/SLOW_TESTS + the TRACKED suite) and
# rewrites README's badge + prose from it; this pin reads THAT module's number, so a
# stale badge has exactly ONE fix and the two cannot drift into a third definition.
# The count above stays as an INDEPENDENT cross-check: if badge_sync and this file
# ever disagree about the suite, C0 goes red before C1 can bless a wrong number.
import sys as _sys
_sys.path.insert(0, os.path.join(REPO, "tests"))
import badge_sync as _bs  # noqa: E402 — path set above, repo module

_n_bs = _bs.count_tests(REPO)
check("C0 badge_sync counts the SAME suite this pin does (%d)" % _n, _n_bs == _n,
      "badge_sync=%d pin=%d" % (_n_bs, _n))
_readme = open(os.path.join(REPO, "README.md"), encoding="utf-8").read()
_badge = "battery-%d%%2F%d%%20tests" % (_n_bs, _n_bs)
check("C1 the README badge carries the REAL test count (%d)" % _n_bs,
      _badge in _readme, "%s — fix: python3 tests/badge_sync.py" % _badge)
check("C2 the README prose carries the SAME real count",
      "The suite is %d/%d tests" % (_n_bs, _n_bs) in _readme,
      "fix: python3 tests/badge_sync.py")

print("\n---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
