#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (/api/health bounded + capped, and the panel stops mislabelling.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""0c5afcd1b5e2 — /api/health bounded + capped, and the panel stops mislabelling.

WHY (measured 2026-12-28, operator screenshot after a restart + WebUI reload):
the Settings ▸ Diagnostics panel read
  "health unavailable: AbortError: signal is aborted without reason"
and a warning card "Diagnostics report is invalid — Longrun returned an
incomplete report."

Two independent faults, both reproduced with numbers on this machine:

  * `GET /api/health` (`core/health.collect`) ran the settings checks INLINE via
    `diagnostics.collect()` (measured 4.7 s cold) and a LIVE completion probe
    `rllm.selfcheck_payload(llm_probe=True)` -> `measure_llm_latency(timeout=60)`.
    Cold the endpoint exceeded the page's own 20 s abort (`API_TIMEOUT_MS`), so
    the panel painted the raw `AbortError`.
  * The client `loadDiagnostics` (`17-settings-window.js`) treated the LEGITIMATE
    first-report placeholder `{ok:false, computing:true}` from
    `diagnostics.collect_bounded` as an invalid report and relabelled it
    "Diagnostics report is invalid".

A third, silent defect was found while tracing the config read: `diagnostics.
_diag_runtime()` imported `longrun.core.registry`, a module that NEVER existed,
so it always returned `{}` — every `runtime:` key it was meant to serve
(`diagnostics_cache_secs`, `diagnostics_deadline_secs`) was ignored and the
hardcoded fallbacks ran. Proof at diagnosis time: `_diag_runtime()` -> `{}`.

Fix pinned here:
  A  `_diag_runtime` reads the real owner (`longrun.tools.registry`).
  B  `/api/health` settings come from the deadline-bounded path, and a still
     computing report is marked `computing`, never an error.
  C  the live LLM probe is capped by `runtime.health_llm_probe_timeout_secs`.
  D  the panel renders a computing report neutrally (badge hidden, retry capped)
     and never relabels it invalid; the health card names a timeout in plain words.

Run: python3 tests/acceptance/0c5afcd1b5e2_*.py
"""
import inspect
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import diagnostics as D  # noqa: E402
from longrun.core import health as H  # noqa: E402
from longrun.model import rllm  # noqa: E402


def _reset_diag_cache():
    D._COLLECT_CACHE.update({"key": None, "ts": 0.0, "report": None})
    D._COLLECT_GLOBAL.update({"ts": 0.0, "report": None})
    D._COLLECT_RUNNING["on"] = False
    D._COLLECT_EVENT.set()


# ---- A) the dead runtime-config read is repaired ------------------------------
check("A1 _diag_runtime reads the real runtime block (was always {})",
      isinstance(D._diag_runtime(), dict)
      and D._diag_runtime().get("diagnostics_deadline_secs") is not None,
      D._diag_runtime())
DPY = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
           encoding="utf-8").read()
check("A2 diagnostics reads the runtime config from its real owner",
      "from longrun.tools import registry" in DPY
      and 'import_module("longrun.core.registry")' not in DPY, "")

# ---- B) /api/health settings read is deadline-bounded -------------------------
_reset_diag_cache()


def _slow(**k):
    time.sleep(3.0)
    return {"ok": True, "generated_at": time.time(),
            "summary": {"errors": 1, "warnings": 0, "info": 0, "actionable": 1},
            "issues": [{"code": "config.bad", "severity": "error"}]}


_orig_collect = D.collect
D.collect = _slow
try:
    t0 = time.monotonic()
    rep = H.collect(probe=False, session="pin-bounded")
    elapsed = round(time.monotonic() - t0, 2)
finally:
    D.collect = _orig_collect

check("B1 /api/health settings read is bounded (inline collect would block 3 s)",
      elapsed < 2.5, elapsed)
_set = rep.get("settings") or {}
check("B2 a still-computing settings read is marked computing, not an error",
      _set.get("computing") is True, _set)
check("B3 computing settings carry zero actionable and no issues",
      _set.get("issues") == []
      and ((_set.get("summary") or {}).get("actionable") == 0), _set)

# ---- C) the live LLM probe is capped by runtime config ------------------------
HPY = open(os.path.join(REPO, "src", "longrun", "core", "health.py"),
           encoding="utf-8").read()
check("C1 health reads settings through collect_bounded",
      "diagnostics.collect_bounded(" in HPY, "")
check("C2 health passes a capped llm_timeout to selfcheck_payload",
      "llm_timeout=" in HPY and "health_llm_probe_timeout_secs" in HPY, "")
_runtime = D._diag_runtime() or {}
check("C3 runtime.health_llm_probe_timeout_secs is configured (int/float)",
      isinstance(_runtime.get("health_llm_probe_timeout_secs"), (int, float)),
      _runtime.get("health_llm_probe_timeout_secs"))
check("C4 _runtime_secs returns the configured bound",
      H._runtime_secs("health_llm_probe_timeout_secs", 0.0)
      == float(_runtime.get("health_llm_probe_timeout_secs")),
      H._runtime_secs("health_llm_probe_timeout_secs", 0.0))
check("C5 _runtime_secs falls back to the default for a missing key",
      H._runtime_secs("does_not_exist", 3.5) == 3.5, "")

_sig = inspect.signature(rllm.selfcheck_payload)
check("C6 selfcheck_payload accepts llm_timeout with a None default (parity kept)",
      "llm_timeout" in _sig.parameters
      and _sig.parameters["llm_timeout"].default is None, str(_sig))

# ---- D) the panel never relabels a computing report as invalid ----------------
JS = open(os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js"),
          encoding="utf-8").read()
_comp = JS.index("report.computing === true")
_invalid = JS.index("diagnostics.invalid_response")
check("D1 the computing branch is handled BEFORE the invalid-response relabel",
      _comp < _invalid, (_comp, _invalid))
check("D2 the computing auto-retry is capped (no permanent poll loop)",
      "_diagComputingTries < 6" in JS, "")
check("D3 renderDiagnostics hides the badge for a computing report",
      "cbadge.hidden = true" in JS, "")
check("D4 the health card names a timeout in plain words, not a raw AbortError",
      "health check timed out" in JS, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
