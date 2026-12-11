#!/usr/bin/env python3
"""5496ee085d0d — delegation read-back and evidence gate judge the aim, not the wrapper

WHY: measured live 2026-12-11 (job J177). The delegation message the harness hands
a worker carries boilerplate ("read/write files … report what you DID", "Why: this
subjob serves the team aim above"). Both guards read THAT as the user's request, so
a subjob asked only to "Reply with the single word PONG" was told it had written no
file, then pushed by the evidence gate to verify with a tool its role may not use
(`job.get` → exit 126). Three wasted model rounds on a one-word task.

Locked here: a delegated turn is judged on its AIM + assignment, both for the
artifact READ-BACK and for the evidence gate; a request that really names a file
keeps its read-back (regression), and a real information question keeps its gate.

Run: python3 tests/acceptance/5496ee085d0d_....py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="deleg-gates-")
for k, v in {"LONGRUN_DATA_DIR": TMP,
             "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
             "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
             "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
             "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
             "LONGRUN_DB": os.path.join(TMP, "events.db")}.items():
    os.environ[k] = v
for d in ("sessions", "graphs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate.jobs import JobRegistry  # noqa: E402
from longrun.plan import artifacts as A  # noqa: E402
from longrun.agent import agent as AG  # noqa: E402


def _wrap(aim, mine=None, ancestry="A105 → A104"):
    return JobRegistry._delegation_msg("J9", "A104 (Lead)", {"id": "J9.1"},
                                       aim, mine if mine is not None else aim,
                                       ancestry=ancestry)


# A0: the real wrapper is what the gates see — prove the boilerplate is there.
w_pong = _wrap("Reply with the single word PONG and nothing else")
check("A0 the wrapper really carries the artifact/evidence bait",
      "read/write files" in w_pong and "report what you DID" in w_pong)

# A1: a pure-reply delegation no longer demands a file.
check("A1 read-back stays silent on a pure-reply delegation",
      A.nothing_written(w_pong) is None, str(A.nothing_written(w_pong))[:120])

# A2: the evidence gate stays silent on the same delegation.
check("A2 evidence gate stays silent on a pure-reply delegation",
      AG._needs_evidence(w_pong) is False)

# A3: the unwrap keeps the AIM readable (no wrapper words leak in).
un = A.delegation_request(w_pong)
check("A3 unwrapped request is the aim+slice, wrapper words gone",
      "PONG" in un and "report what you DID" not in un and "Your assignment" not in un,
      un[:160])

# A4: regression — an aim that NAMES a file still earns the read-back.
w_file = _wrap("Analyse the repo and write REPORT.md")
check("A4 an aim naming a file still earns the read-back",
      A.nothing_written(w_file) is not None)

# A5: regression — a real information question still earns the evidence gate.
w_q = _wrap("What is the capital of France?")
check("A5 an aim asking a fact still earns the evidence gate",
      AG._needs_evidence(w_q) is True)

# A6: a plain (non-delegated) request is untouched by the unwrap.
check("A6 a plain request passes through unchanged",
      A.delegation_request("write REPORT.md") == "write REPORT.md"
      and A.nothing_written("write REPORT.md") is not None)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
