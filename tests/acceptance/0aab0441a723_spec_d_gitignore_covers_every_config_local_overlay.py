#!/usr/bin/env python3
"""0aab0441a723 — spec D points 12/17: EVERY user-local config overlay is
gitignored, not just the enumerated few.

Measured at HEAD 400391c8: .gitignore named 10 specific config/*.local.yaml
files, but `git check-ignore config/tools.local.yaml` (and 12 siblings:
index, hooks, jobs, cascade, decisions, documents, embedding, prices, rerank,
subagents, trace_policy, voice) returned NOT ignored — a WebUI/local overlay
under any of those names would be committable, leaking user settings into the
remote. The fix is the generic pattern, and the tracked base files must stay
tracked (gitignore never untracks, and the pattern must not match them).

Run: python3 tests/acceptance/0aab0441a723_spec_d_gitignore_covers_every_config_local_overlay.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _ignored(rel):
    return subprocess.run(["git", "check-ignore", "-q", rel], cwd=REPO).returncode == 0


def _tracked(rel):
    return subprocess.run(["git", "ls-files", "--error-unmatch", rel],
                          cwd=REPO, capture_output=True).returncode == 0


bases = sorted(f[:-5] for f in os.listdir(os.path.join(REPO, "config"))
               if f.endswith(".yaml") and not f.endswith(".local.yaml"))
missing = [b for b in bases if not _ignored("config/%s.local.yaml" % b)]
check("A1 every config base has its .local.yaml overlay ignored", not missing, missing)
missing_j = [b for b in bases if not _ignored("config/%s.local.json" % b)]
check("A2 every config base has its .local.json overlay ignored", not missing_j, missing_j)
not_tracked = [b for b in bases if not _tracked("config/%s.yaml" % b)]
check("A3 the tracked base config files stay tracked (defaults ship)",
      not not_tracked, not_tracked)
check("A4 the bootstrap example for local providers still ships",
      _tracked("config/examples/providers.local.example.yaml"))
check("A5 .env stays ignored and .env.template stays tracked",
      _ignored(".env") and _tracked(".env.template"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
