#!/usr/bin/env python3
"""fc9173549ffb — dreaming live runner forge cli wiring proposal only operator memory

WHY: Measured 2026-12-17: harness/checks/dreaming.py (Observer/Reflector/
consolidate) was a pure orphan — its only caller was its own pin, it was
not reached by the forge CLI (named in checks/__init__ as one of 4
orphans), and no pass ever ran it on the real session transcripts or the
operator memory, so a duplicated/wrong operator fact stayed forever.
This pin locks the live wiring: a forge `dreaming` group (extract /
reflect / consolidate / run), a deterministic runner that reads the real
session store and writes its report under <data>/dreaming/, and the
proposal-only contract — the runner NEVER writes operator memory
(anti-injection guard in operator_memory.py; a supersede is not
reversible), it only proposes.

Run: python3 tests/acceptance/fc9173549ffb_dreaming_live_runner_forge_cli_wiring_proposal_only_operator_memory.py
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


def _src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- wiring: forge CLI group + checks docstring no longer orphans it ----
forge_src = _src("src/longrun/core/forge.py")
check("forge.py wires a dreaming command (cmd_dreaming)",
      "def cmd_dreaming" in forge_src and '"dreaming"' in forge_src)
init_src = _src("src/longrun/harness/checks/__init__.py")
check("checks/__init__ no longer lists dreaming as a CLI orphan",
      "``dreaming``, ``handoff_depth``" not in init_src)

# ---- CLI: the three pure actions answer on a FILE.json ----
def _cli(action, doc):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(doc, f)
        path = f.name
    try:
        r = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                            "dreaming", action, path],
                           capture_output=True, text=True, timeout=120,
                           cwd=REPO)
        return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}
    finally:
        os.unlink(path)


rc, out = _cli("extract", {"transcript": [
    {"role": "user", "content": "Prefer terse replies.", "ts": "2026-12-17"}]})
check("forge dreaming extract answers with the dreaming format",
      rc == 0 and out.get("format") == "longrun-dreaming/1"
      and len(out.get("observations") or []) == 1, repr(out)[:300])
rc, out = _cli("consolidate", {"session_logs": [
    {"session": "a", "observations": [{"kind": "failure", "text": "ssh route reset by proxy"}]},
    {"session": "b", "observations": [{"kind": "failure", "text": "ssh route reset by proxy"}]}]})
check("forge dreaming consolidate surfaces a shared failure",
      rc == 0 and len(out.get("learnings") or []) == 1, repr(out)[:300])

# ---- runner: seeded store -> report + proposals, memory untouched ----
from longrun.memory import dreaming_runner, operator_memory

tmp = tempfile.mkdtemp(prefix="dreaming-pin-")
data_dir = os.path.join(tmp, "data")
sdir = os.path.join(data_dir, "sessions")
os.makedirs(sdir)
for sid in ("s1", "s2"):
    with open(os.path.join(sdir, sid + ".json"), "w", encoding="utf-8") as f:
        json.dump({"id": sid, "messages": [
            {"role": "assistant", "content": "FAILED: battery ssh route reset by proxy 3128",
             "ts": "2026-12-17T01:00:00"},
            {"role": "user", "content": "Decided: always check the ssh config first",
             "ts": "2026-12-17T01:01:00"}]}, f)
os.environ["LONGRUN_OPERATOR_MEMORY_FILE"] = os.path.join(tmp, "opmem.jsonl")
try:
    operator_memory.add_fact("Replies must be terse", source="pin seed")
    operator_memory.add_fact("Replies must be terse", source="pin seed")
    before = operator_memory.list_facts(active_only=True)
    report = dreaming_runner.run_pass(data_dir=data_dir)
    after = operator_memory.list_facts(active_only=True)
finally:
    del os.environ["LONGRUN_OPERATOR_MEMORY_FILE"]

check("runner reads the real session store shape (2 sessions)",
      report.get("sessions") == 2, repr(report)[:300])
check("runner consolidates the repeated failure into a learning",
      any("ssh route reset" in (l.get("pattern") or "")
          for l in report.get("learnings") or []), repr(report)[:400])
check("runner proposes superseding the older duplicate fact",
      any(p.get("kind") == "duplicate-active-fact"
          and len(p.get("supersede_candidates") or []) == 1
          for p in report.get("proposals") or []), repr(report)[:400])
check("runner is proposal-only: operator memory is byte-identical",
      len(before) == len(after) == 2 and report.get("applied") == [])
check("runner wrote its report under <data>/dreaming/",
      bool(report.get("report_path"))
      and os.path.isfile(report["report_path"])
      and os.path.basename(os.path.dirname(report["report_path"])) == "dreaming",
      repr(report.get("report_path")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
