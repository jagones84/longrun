#!/usr/bin/env python3
"""4016c2efc9f8 — the never-fired SHIPPED guardrails are all PROVEN, not merely unexercised.

Round 68 (`ea0f93cdcc63`, arXiv:2611.15223 guardscope) made a never-fired guardrail carry
its PROOF beside it, so `policy_report()` separates "unexercised but proven" from
"unexercised AND unproven". Three SHIPPED shell guardrails were added LATER (9f82f7615ae1,
fab07ee124d0) and shipped WITHOUT the `proof:` field, so the live report listed them in
`never_fired_unproven` — the state the operator is told to audit — even though a
test DOES prove each one. The fix names the proving test on the config entry.

What this pins:

  A  each of the three rules carries its proof id in `deny_proof`
  B  each proof id resolves to a real acceptance test file
  C  the report puts them in `never_fired_proof` and NOT in `never_fired_unproven`
  D  the report's proof map names the exact test for each of the three
  E  the three rules still deny the action they exist for (the proof is real)
  F  the code-level twin agrees (`python.run` of `/proc/*/cmdline` is denied)

NOTE on scope: this test runs in a FRESH process, whose firing ledger is empty,
so EVERY configured rule is `never_fired`; the invariant checked is therefore
"a shipped rule WITH a proof is never `unproven`", not "the residue is empty"
(the LIVE residue depends on the operator's ledger + overlay).

Deterministic: config + registry; no server, no model, no network.
Run: python3 tests/acceptance/4016c2efc9f8_guardrail_proofs.py
"""
import glob
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-v1384-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_TMP, "data")   # no overlay snapshot
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(_TMP, "events.db")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry              # noqa: E402

registry._external_tools = lambda: {}           # never start an MCP client in a test

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# The three shipped shell guardrails, with the test that PROVES each one.
PROC = "/proc/[^\\s;|&<>'\"]*/(environ|mem|cmdline)\\b"
LOOPBACK = ("(?:127\\.0\\.0\\.1|0\\.0\\.0\\.0|\\[::1\\])"
            "[^\\n]*/api/(jobs|agents|teams|architect|tools|settings|docs|fs|edits|git)")
LOCALHOST = ("localhost"
             "[^\\n]*/api/(jobs|agents|teams|architect|tools|settings|docs|fs|edits|git)")
CASES = [
    ("shell.exec", PROC, "9f82f7615ae1_proc_cmdline_deny"),
    ("shell.exec", LOOPBACK, "fab07ee124d0_control_api_host_aliases"),
    ("shell.exec", LOCALHOST, "fab07ee124d0_control_api_host_aliases"),
]

# ── A · each rule carries its proof ─────────────────────────────────────────
for tool, pat, proof in CASES:
    spec = registry.tool_spec(tool) or {}
    deny_proof = spec.get("deny_proof") or {}
    check("A %s deny carries proof %s" % (tool, proof), deny_proof.get(pat) == proof,
          "%r not in %r" % (pat[:40], list(deny_proof.values())))
    check("A %s still lists the pattern" % tool, pat in (spec.get("deny") or []))

# ── B · the proof id resolves to a real test ────────────────────────────────
for _t, _p, proof in CASES:
    check("B proof file exists: %s" % proof,
          bool(glob.glob(os.path.join(REPO, "tests", "acceptance", proof + "*.py"))))

# ── C/D · the report proves them, never calls them unproven ─────────────────
rep = registry.policy_report()
labels = ["%s:deny:%s" % (t, p) for t, p, _ in CASES]
check("C none of the three sit in never_fired_unproven",
      not any(lbl in rep["never_fired_unproven"] for lbl in labels),
      [lbl for lbl in labels if lbl in rep["never_fired_unproven"]])
for tool, pat, proof in CASES:
    lbl = "%s:deny:%s" % (tool, pat)
    check("D %s is proven by %s" % (tool, proof),
          (rep["never_fired_proof"] or {}).get(lbl) == proof,
          "%r -> %r" % (lbl[:40], (rep["never_fired_proof"] or {}).get(lbl)))

# ── E · the rules really deny what they exist for ───────────────────────────
d1, _ = registry.classify("shell.exec", {"command": "cat /proc/1/cmdline"})
check("E1 the /proc rule denies cmdline", d1 == "denied", d1)
d2, _ = registry.classify("shell.exec", {"command": "curl http://0.0.0.0:8790/api/tools"})
check("E2 the loopback rule denies 0.0.0.0", d2 == "denied", d2)
d3, _ = registry.classify("shell.exec", {"command": "wget http://localhost:8790/api/settings"})
check("E3 the localhost rule denies wget", d3 == "denied", d3)

# ── F · the code-level ('*.run') guard agrees on the /proc path ─────────────
# (The control-API rule is curl/wget-SHAPED by design — a documented text-match
#  limit, not a sandbox; a `python.run` using `urllib` is not text-matched, and the
#  bearer it would need to authenticate is itself hard-denied. So F pins only the
#  path-shaped twin, which IS in the code-level `_CRITICAL_DENY`.)
d4, _ = registry.classify("python.run",
                          {"code": "open('/proc/1/cmdline').read()"})
check("F1 python.run of /proc/cmdline is denied (code-level twin)", d4 == "denied", d4)

print("\n---\nv1384: %d/%d PASS" % (len(CHECKS) - len(FAILED), len(CHECKS)))
sys.exit(0 if not FAILED else 1)
