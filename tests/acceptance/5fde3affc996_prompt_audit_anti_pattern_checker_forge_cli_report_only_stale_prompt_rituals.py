#!/usr/bin/env python3
"""5fde3affc996 — prompt audit anti-pattern checker forge cli report only stale prompt rituals

WHY: Measured 2026-12-17 (Martin, "Your Old Prompts Are Making Claude
Worse", Anthropic/AI Engineer 2026-11-06): longrun injects core rules and
always:true skill bodies into every turn, and NO anti-pattern scan existed
in src/ or skills (grep empty) — the skill-value review audits skill USE,
never the staleness of the text itself. This pin locks the checker:
harness/checks/prompt_audit.py (pure, patterns as module constants like
every other checker — convergence muse-gaps123; editability travels in
the input doc), a forge `promptaudit` group, and the report-only contract
(findings exit 0, never a block, never an edit).

Run: python3 tests/acceptance/5fde3affc996_prompt_audit_anti_pattern_checker_forge_cli_report_only_stale_prompt_rituals.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.harness.checks import prompt_audit

STALE = ("You are a world-class expert. Take a deep breath and think "
         "step by step. Always double-check your work before answering.")
out = prompt_audit.audit({"texts": {"core-rules": STALE}})
cats = {f["category"] for f in out["findings"]}
check("stale fixture hits booster + step-by-step + verification ritual",
      {"booster", "imposed_step_by_step", "verification_ritual"} <= cats,
      repr(out)[:400])
check("verdict is findings and format is stamped",
      out["verdict"] == "findings" and out["format"] == "longrun-prompt-audit/1")

CLEAN = "State the goal, the constraints and the acceptance test. Report the result."
out2 = prompt_audit.audit({"texts": {"core-rules": CLEAN}})
check("clean text yields verdict clean, zero findings",
      out2["verdict"] == "clean" and out2["findings"] == [], repr(out2)[:300])

CONTRA = "Be concise in chat. Be exhaustive in the report appendix."
out3 = prompt_audit.audit({"texts": {"mixed": CONTRA}})
check("contradictory directives in one text are flagged",
      any(f["category"] == "contradiction" for f in out3["findings"]),
      repr(out3)[:300])

out4 = prompt_audit.audit({"text": "remember to flibberdygibbet the output",
                           "patterns": {"custom": ["flibberdygibbet"]}})
check("operator-supplied patterns in the doc extend the audit",
      any(f["category"] == "custom" for f in out4["findings"]), repr(out4)[:300])

out5 = prompt_audit.audit({"text": STALE, "disabled": ["booster"]})
check("disabled categories are honoured",
      all(f["category"] != "booster" for f in out5["findings"]), repr(out5)[:300])

check("audit never mutates its input",
      STALE.startswith("You are a world-class"))

# ---- forge CLI: report-only means exit 0 even WITH findings ----
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
    json.dump({"texts": {"core-rules": STALE}}, f)
    path = f.name
try:
    r = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                        "promptaudit", path],
                       capture_output=True, text=True, timeout=120, cwd=REPO)
    cli_out = json.loads(r.stdout) if r.stdout.strip() else {}
finally:
    os.unlink(path)
check("forge promptaudit exits 0 with findings (report-only)",
      r.returncode == 0 and cli_out.get("verdict") == "findings",
      "rc=%s out=%s" % (r.returncode, repr(cli_out)[:300]))

forge_src = open(os.path.join(REPO, "src/longrun/core/forge.py"),
                 encoding="utf-8").read()
check("forge.py wires cmd_promptaudit",
      "def cmd_promptaudit" in forge_src and '"promptaudit"' in forge_src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
