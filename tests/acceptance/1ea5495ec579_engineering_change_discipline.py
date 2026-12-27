#!/usr/bin/env python3
"""1ea5495ec579 — CHANGE DISCIPLINE: Longrun is told to do LESS, not more (2026-12-06).

Operator: *"siccome è tuo figlio longrun, fallo simile a te"*. The gap against the
coding-agent discipline: Longrun verified and reported well (verify-policy,
honesty-policy) and stayed in scope (security-policy `Scope`), but NOTHING told it
to keep a change minimal — to extend instead of duplicate, edit instead of add, and
refuse speculative abstraction. That is the trait that keeps a change reviewable.

Contract:
  A  `prompt.SECTIONS` carries {"id": "engineering-policy", "order": 48, "kind": "static"};
  B  `prompt._STATIC_ATTRS` maps it to ENGINEERING_POLICY and `server` re-exports it;
  C  it renders (non-empty) in `section_texts`, placed after verify-policy (47) and
     before self-summary (50);
  D  the text states the rules (extend-not-duplicate, edit-not-add, only-what-was-asked,
     no speculative abstraction, no dead defensiveness);
  E  the front stays cache-safe (static before dynamic) and the budget still holds.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/1ea5495ec579_engineering_change_discipline.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1679-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("cfg", "sessions"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers  # noqa: E402
providers.load_env()
from longrun.core import server  # noqa: E402,F401
from longrun.model import prompt as P  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


# ---- A: the section is declared ---------------------------------------------
_sec = next((s for s in P.SECTIONS if s.get("id") == "engineering-policy"), None)
check("A1 SECTIONS has engineering-policy", _sec is not None)
check("A2 order is 48 (after verify-policy 47, before self-summary 50)",
      _sec is not None and _sec.get("order") == 48, repr(_sec))
check("A3 it is a STATIC section (cache-safe front)",
      _sec is not None and _sec.get("kind") == "static", repr(_sec))

# ---- B: wired + re-exported ---------------------------------------------------
check("B1 _STATIC_ATTRS points at ENGINEERING_POLICY",
      P._STATIC_ATTRS.get("engineering-policy") == "ENGINEERING_POLICY",
      repr(P._STATIC_ATTRS.get("engineering-policy")))
check("B2 server re-exports ENGINEERING_POLICY",
      bool(getattr(server, "ENGINEERING_POLICY", "")))
_TEXT = getattr(server, "ENGINEERING_POLICY", "") or ""

# ---- C: it renders, in the right place ----------------------------------------
_texts = P.section_texts(sess={"id": "1ea5495ec579"}, ws=None, tool_ctx="TOOLS")
check("C1 the section renders non-empty", bool((_texts.get("engineering-policy") or "").strip()),
      "%d chars" % len(_texts.get("engineering-policy") or ""))
_ordered = [s["id"] for s in sorted(P.SECTIONS, key=lambda s: s["order"])]
check("C2 placed after verify-policy and before self-summary",
      _ordered.index("verify-policy") < _ordered.index("engineering-policy")
      < _ordered.index("self-summary"), str(_ordered))

# ---- D: the rules are stated --------------------------------------------------
_LOW = _TEXT.lower()
for _needle, _label in (
        ("extend, never duplicate", "extend, never duplicate"),
        ("edit, don't add", "edit, don't add"),
        ("do only what was asked", "do only what was asked"),
        ("no speculative abstraction", "no speculative abstraction"),
        ("no dead defensiveness", "no dead defensiveness"),
        ("match the house style", "match the house style"),
        ("surfaces mirror runtime truth", "surfaces mirror runtime truth")):
    check("D %s" % _label, _needle in _LOW, _needle)
check("D7 states the intent plainly (the smallest diff)",
      "smallest diff" in _LOW)

# ---- E: cache-safe front + budget still holds ---------------------------------
_static = [s["order"] for s in P.SECTIONS if s["kind"] == "static"]
_dyn = [s["order"] for s in P.SECTIONS if s["kind"] == "dynamic"]
check("E1 every static section still precedes every dynamic one",
      max(_static) < min(_dyn), "static_max=%s dyn_min=%s" % (max(_static), min(_dyn)))
check("E2 the front (order<50) is all static",
      all(s["kind"] == "static" for s in P.SECTIONS if s["order"] < 50))


_plain = {"id": "1ea5495ec579", "workspace": TMP, "messages": [], "tool_cards": [], "injects": []}


def _render(sec):
    try:
        if sec["kind"] == "static":
            return P._static_text(sec["id"]) or ""
        return P._PROVIDERS.get(sec["id"], lambda *a: "")(_plain, TMP, None) or ""
    except Exception:  # noqa: BLE001
        return ""


_total = sum(len(_render(s)) for s in P.SECTIONS)
# 2026-12-06 (21ebc16e1cdf): 48000 -> 50000 — the new `subagents` prompt section (roles
# with their WHEN-TO-CALL triggers) is an intended ~1.2k addition; the ceiling
# still fails a runaway dump.
# 2026-12-08 (5260616d): 54000 -> 61000. Commit 5260616d made the git/evolve workflow a
# MANDATORY skill injected verbatim into every prompt (frontmatter `always: true`), so the
# assembled prompt grew to 58,867 measured here — over the old 54000 ceiling. The SAME
# change raised the canonical budget in 1518b5dbfb7f_system_prompt_budget.py to BUDGET =
# 61000; this pin now uses that ONE number instead of keeping a second, smaller truth that
# goes red every time the prompt legitimately grows. The ceiling still fails a SUDDEN
# dump. A real reduction of the prompt stays a separate task, never a silent ceiling bump.
# 2026-12-09: 61000 -> 62500 — the pin was ALREADY RED at the base commit 69f0ba96
# (assembled 61,290 / sections 60,860 measured on a CLEAN checkout); this change's
# branch-lifecycle clause adds ~370 (MEASURED assembled=61,661 / sections 61,219). Raised to
# the measured value + margin, kept EQUAL to 1518b5dbfb7f (checks F1/F2 there).
# 2026-12-10 (evo/prompt-halve-autodiscover): 62500 -> 46000, same compression as
# 1518b5dbfb7f (MEASURED total=43517). Kept EQUAL (checks F1/F2 there).
# 2026-12-11: 46000 -> 51000, same rise as 1518b5dbfb7f (MEASURED total=48,327).
# Kept EQUAL (checks F1/F2 there).
# 2026-12-11 (evo/prompt-halve-3): 49500 -> 44000, same second wave as 1518b5dbfb7f
# (MEASURED total=41,647): pure duplication removed, no function dropped. Kept EQUAL.
# 2026-12-13 (lot/orphan-rule): 44500 -> 46500, same rise as 1518b5dbfb7f (MEASURED
# total=45,566). The pin was ALREADY RED at base 884569a7 (assembled 44,554). Kept EQUAL
# (checks F1/F2 there).
# 2026-12-13 (fix/reds-1213): 46500 -> 47500, same rise as 1518b5dbfb7f (MEASURED
# total=46,595). The pin was ALREADY RED at base 39550e19; the growth is INTENDED
# always-on content (the 2026-12-13 liveness HARD rule in the mandatory `gitevolve`
# skill + the 2026-12-12 lessons), not a duplicate. Kept EQUAL (checks F1/F2 there).
# 2026-12-13 (fix/reds-1213): 47500 -> 49000, same rise as 1518b5dbfb7f
# (MEASURED total=47,270 / assembled=47,981). INTENDED always-on content (see
# the 1518 ledger comment), not a duplicate. Kept EQUAL (checks F1/F2 there).
# 2026-12-14 (evo/reds-budget): 49000 -> 49400, same rise as 1518b5dbfb7f
# (MEASURED total=48,793 / assembled=49,126). INTENDED always-on content restored
# by the PINNED prompt sections (see the 1518 ledger comment), not a duplicate.
# Kept EQUAL (checks F1/F2 there).
# 2026-12-15 (fix/live-gate-3points): 49400 -> 51200, same rise as 1518b5dbfb7f
# (MEASURED total=50,128 / assembled=50,853 with the LIVE-GATE sentence; already
# red at the base a3f777c2). INTENDED always-on content (see the 1518 ledger
# comment), not a duplicate. Kept EQUAL (checks F1/F2 there).
# 2026-12-15 (fix/merge-foreign): 51200 -> 51500, same rise as 1518b5dbfb7f
# (MEASURED assembled=51,373 — the operator-ordered "any branch merges" rule).
# Kept EQUAL (checks F1/F2 there).
# 2026-12-16 (evo/ui-arch-first): 51500 -> 51800, same rise as 1518b5dbfb7f
# (MEASURED assembled=51,622 — the operator-ordered ARCHITECTURE.md-first rule).
# Kept EQUAL (checks F1/F2 there).
# 2026-12-16 (evo/autodebug): 51800 -> 55500, same rise as 1518b5dbfb7f
# (MEASURED sections=54,486 / assembled=55,199 — the mandatory `autodebug`
# core skill injected in full). Kept EQUAL (checks F1/F2 there).
# 2026-12-16 (evo/autodebug-janitor-pin): 55500 -> 57500, same rise as
# 1518b5dbfb7f (autodebug error->pin guard + janitor/triage section).
# 2026-12-17 (evo/autodebug-register-metrics): 57500 -> 59000, same rise as
# 1518b5dbfb7f (MEASURED sections=57,350 / assembled=58,057 — the register's
# recursion rules in the mandatory `autodebug` body). Kept EQUAL (F1/F2 there).
# 2026-12-19 (evo/spec-a-skills): 59000 -> 62000, same rise as
# 1518b5dbfb7f (MEASURED sections=60,321 / assembled=61,034 — the mandatory
# `report-to-user` core skill, spec point 13). Kept EQUAL (F1/F2 there).
BUDGET = 80000  # the canonical ceiling, same value as 1518b5dbfb7f (2026-12-28 W1 RSI + class-fix + agent-creation rules rise, measured total=76,633 / assembled=77,345)
check("E3 the whole prompt still fits the %d-char budget" % BUDGET,
      _total <= BUDGET, "total=%d" % _total)

print("\n---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
