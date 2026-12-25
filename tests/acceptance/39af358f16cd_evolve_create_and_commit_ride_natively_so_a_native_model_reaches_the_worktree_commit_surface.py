#!/usr/bin/env python3
"""39af358f16cd — evolve.create/commit ride natively, so a native model
reaches the worktree commit surface.

WHY (measured 2026-12-25, session refactor-engineer): after finishing the
anti-loop fix, the model needed evolve.commit. On the native lane the
tools= list carried job.create (salient, wrong) but NO evolve.* tool, so
the model emitted a native job.create {aim:"dummy"} twice, both refused
("at least one worker agent required"), and the turn died failed_repeat
before committing. The gitevolve guidance advertises evolve.commit as THE
commit path, but advertised must mean reachable on every lane
(registry.py _NATIVE_PRIORITY, the sessions.peek precedent ba49904b6d64).

Contract:
  A  evolve.create and evolve.commit are in _NATIVE_PRIORITY
  B  the native tools= list under the live cap carries evolve__create and
     evolve__commit with their required args (name; name+summary)
  C  native_tools_max (config) >= len(_NATIVE_PRIORITY) — the cap never
     drops a priority tool (ba49904b6d64 C1)

Run: python3 tests/acceptance/39af358f16cd_evolve_create_and_commit_ride_natively_so_a_native_model_reaches_the_worktree_commit_surface.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: %s" % (detail,)) if detail else ""))


from longrun.tools import registry as R  # noqa: E402

prio = list(R._NATIVE_PRIORITY)
check("A1 evolve.create is in _NATIVE_PRIORITY", "evolve.create" in prio, prio)
check("A2 evolve.commit is in _NATIVE_PRIORITY", "evolve.commit" in prio, prio)

cfg = R.section_config("runtime", {}) if hasattr(R, "section_config") else {}
try:
    cap = int(cfg.get("native_tools_max") or 0)
except Exception:
    cap = 0
sent = {t["function"]["name"]: t["function"] for t in R.openai_tools(limit=(cap or None))}
check("B1 native tools= carries evolve__create with required name",
      "evolve__create" in sent
      and "name" in (sent.get("evolve__create", {}).get("parameters", {}).get("required") or []),
      sorted(sent)[:40])
check("B2 native tools= carries evolve__commit with required name+summary",
      "evolve__commit" in sent
      and {"name", "summary"} <= set(sent.get("evolve__commit", {}).get("parameters", {}).get("required") or []),
      sorted(sent)[:40])
check("C1 native_tools_max >= len(_NATIVE_PRIORITY)",
      (cap or len(prio)) >= len(prio), "cap=%s priority=%d" % (cap, len(prio)))
check("C2 every priority tool survives the live cap",
      all(n.replace(".", "__") in sent for n in prio),
      [n for n in prio if n.replace(".", "__") not in sent])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
