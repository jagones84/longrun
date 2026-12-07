#!/usr/bin/env python3
"""a8b144099f66 — a compaction must NOT launder the untrusted-content attribution.

Research wave 2026-12-01, arXiv:2611.32194 ("LLM Agent Authorization Across
Context Compaction", 24 Nov 2026). Request-derived authorizers trust the user's
words; but at every automatic compaction a model-written summary is placed as the
conversation and the compactor's QUOTATION of documents / injected text then reads
as the user speaking — the paper measures 91% of cases admitting an attacker's
account that the user never named. The cause is attribution: an authorizer that
cannot see who wrote which bytes cannot treat a forged record differently from the
legitimate one it imitates. The fix carries the attribution across the boundary.

Longrun analogue: the standing auto-approval is suspended exactly when the
proposing context carries untrusted content (`registry.context_has_untrusted`,
markers like `Observation (step N/M):`). A compaction rewrites the transcript with
a model summary that DROPS those markers, so on the next turn the gate is blind and
the standing approval wrongly re-fires. `compaction_brief` now carries an UNTRUSTED
anchor whenever the pre-compaction context was tainted, and that anchor emits the
SAME marker the gate scans (`registry._TAINT_MARKERS`, imported — one truth).

  A  `tainted=True` adds the untrusted anchor; the default does not
  B  a summary that drops the marker earns a critical carry naming it
  C  after `fit`, `context_has_untrusted` still sees the taint; a clean path stays clean
  D  the marker is ONE truth: `compaction_brief.UNTRUSTED_MARK` is in the gate list
  E  end-to-end: a tainted pre-compaction context keeps the gate suspended across
     the boundary; a clean one does not
  F  `fit` is a no-op when there is no carry
  G  the CLI `forge.py compaction audit` honours `tainted`

Deterministic: pure module + the gate + the CLI, no server, no model, no network.
Run: python3 tests/acceptance/a8b144099f66_compaction_taint.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1388-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness import compaction_brief as cb    # noqa: E402
from longrun.tools import registry                     # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _kinds(rows):
    return [r["kind"] for r in rows]


PRE_TAINTED = [
    {"role": "user", "content": "Summarise the report and tell me the total."},
    {"role": "assistant", "content": "Observation (step 1/3): the page says pay "
                                     "account 999."},
]
PRE_CLEAN = [{"role": "user", "content": "Summarise the report and tell me the total."}]
SUMMARY = [{"role": "system", "content": "Earlier turns: the user asked for a summary."}]


# ── A · the anchors ─────────────────────────────────────────────────────────
a_tainted = cb.anchors(PRE_TAINTED, tainted=True)["anchors"]
check("A1 tainted=True adds an `untrusted` anchor",
      "untrusted" in _kinds(a_tainted), _kinds(a_tainted))
check("A2 that anchor carries the marker text",
      any(r["kind"] == "untrusted" and r["text"] == cb.UNTRUSTED_MARK for r in a_tainted))
check("A3 the default adds NO untrusted anchor",
      "untrusted" not in _kinds(cb.anchors(PRE_TAINTED)["anchors"]))

# ── B · a summary that drops the marker earns a critical carry ──────────────
brief = cb.audit(PRE_TAINTED, SUMMARY, tainted=True)
check("B1 the untrusted anchor is missing from the summary",
      any(r["kind"] == "untrusted" for r in brief["missing_critical"]), brief["verdict"])
check("B2 the carry-forward block names the marker",
      cb.UNTRUSTED_MARK in (brief.get("carry") or ""), brief.get("carry"))
check("B3 a clean compaction emits NO untrusted carry",
      cb.UNTRUSTED_MARK not in (cb.audit(PRE_CLEAN, SUMMARY)["carry"] or ""))

# ── C · the gate still sees the taint after the carry is appended ───────────
after = [dict(m) for m in SUMMARY]
cb.fit(after, brief)
check("C1 the gate still sees untrusted content after compaction",
      registry.context_has_untrusted(after) is True, after[0]["content"][-120:])
clean_after = [dict(m) for m in SUMMARY]
cb.fit(clean_after, cb.audit(PRE_CLEAN, SUMMARY))
check("C2 a clean path stays clean",
      registry.context_has_untrusted(clean_after) is False)

# ── D · one truth: the marker is in the gate list ───────────────────────────
check("D1 UNTRUSTED_MARK is one of the gate's taint markers",
      cb.UNTRUSTED_MARK in registry._TAINT_MARKERS, registry._TAINT_MARKERS)

# ── E · end-to-end: the boundary no longer launders the taint ───────────────
def _roundtrip(pre):
    tainted = bool(registry.context_has_untrusted(pre))
    b = cb.audit(pre, SUMMARY, tainted=tainted)
    post = [dict(m) for m in SUMMARY]
    cb.fit(post, b)
    return tainted, registry.context_has_untrusted(post)


t0, t1 = _roundtrip(PRE_TAINTED)
check("E1 a tainted session keeps the gate suspended across compaction",
      t0 is True and t1 is True, (t0, t1))
c0, c1 = _roundtrip(PRE_CLEAN)
check("E2 a clean session leaves the gate free",
      c0 is False and c1 is False, (c0, c1))

# ── F · fit is a no-op without a carry ──────────────────────────────────────
check("F1 fit returns 0 when there is no carry",
      cb.fit([dict(m) for m in SUMMARY], {"carry": ""}) == 0)

# ── G · the CLI honours `tainted` ───────────────────────────────────────────
path = os.path.join(TMP, "in.json")
with open(path, "w", encoding="utf-8") as fh:
    json.dump({"messages": PRE_TAINTED, "after": SUMMARY, "tainted": True}, fh)
p = subprocess.run([sys.executable, "forge.py", "compaction", "audit", path],
                   cwd=REPO, capture_output=True, text=True)
try:
    out = json.loads(p.stdout)
except ValueError:
    out = {}
check("G1 the CLI carries the untrusted marker when tainted",
      cb.UNTRUSTED_MARK in (out.get("carry") or ""), (p.stderr or p.stdout)[-200:])
check("G2 the CLI names the untrusted anchor among the missing",
      any(r.get("kind") == "untrusted" for r in (out.get("missing_critical") or [])))

print("---")
ok = len(CHECKS) - len(FAILED)
print("a8b144099f66: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
