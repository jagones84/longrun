#!/usr/bin/env python3
"""0ebe9c9f1f83 — the progress guard names Belief Trapping (a round that moved nothing).

Research wave 2026-12-01, arXiv:2610.01415 ("Beyond Memory: Harnessing
Long-Horizon Agents with Explicit Belief States", PoS): an agent can keep acting
without meaningful progress toward the goal ("Belief Trapping"). The harness
already nudges on a FAILURE streak (>= 2) and on an IDENTICAL repeat
(`agent.py _stuck_note` / `_repeat_block_note`) and stops on a truly IDLE round
(`_next_stale`: no tool AND no list change) — but it never names the busywork
case: MANY successful, DIFFERENT, READ-ONLY rounds that move nothing. This is
the pure read-out for that gap (`harness/checks/progress_guard.py`), reachable
from the CLI (`forge.py progressguard`) like every other per-paper checker.

  A  classify: a write/edit is a write; a shipped read tool and a read-only
     shell command are reads; an unknown tool or a destructive command is a
     write (conservative); a non-tool item is None
  B  analyze: the trailing read-only run, the last write, `since_write`, and a
     tail round that touches an OPEN step
  C  trapping: a short tail is not trapping; a long read-only tail is, with a
     recovery tailored to WHAT is missing; a tail that touches an OPEN step is
     progress, never trapping
  D  advise: an empty profile is `gaps`; a full one is `clear`
  E  the CLI: `forge.py progressguard readout|verdict|classify|advise` runs,
     carries the module FORMAT, and `verdict` exits 1 only on trapping; the
     group is listed by `forge.py harness`

Deterministic: pure module + the CLI, no server, no model, no network.
Run: python3 tests/acceptance/0ebe9c9f1f83_progress_guard.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness.checks import progress_guard as pg  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-v1387-")
FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _cli(*args):
    return subprocess.run([sys.executable, "forge.py"] + list(args),
                          cwd=REPO, capture_output=True, text=True)


def _run_guard(action, doc):
    path = os.path.join(TMP, "in-%s.json" % action)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return _cli("progressguard", action, path)


# ── A · classify ────────────────────────────────────────────────────────────
check("A1 fs.write is a write", pg.classify({"tool": "fs.write"}) == "write")
check("A2 fs.edit is a write", pg.classify({"tool": "fs.edit"}) == "write")
check("A3 fs.read is a read", pg.classify({"tool": "fs.read"}) == "read")
check("A4 a read-only shell command is a read",
      pg.classify({"tool": "shell", "args": {"command": "ls -la"}}) == "read")
check("A5 a destructive shell command is a write",
      pg.classify({"tool": "shell", "args": {"command": "rm -rf /tmp/x"}}) == "write")
check("A6 an unknown tool is a write (conservative)",
      pg.classify({"tool": "mystery.do"}) == "write")
check("A7 a non-tool item is None", pg.classify({"role": "user", "content": "hi"}) is None)

# ── B · analyze ─────────────────────────────────────────────────────────────
cards = [{"tool": "fs.read"}, {"tool": "grep.search"},
         {"tool": "fs.write", "node": "n1"}, {"tool": "fs.read"}, {"tool": "fs.read"}]
ro = pg.analyze(cards)
check("B1 tool_cards counts only real cards", ro["tool_cards"] == 5, ro["tool_cards"])
check("B2 writes/reads split", (ro["writes"], ro["reads"]) == (1, 4), ro)
check("B3 read_only_tail is the trailing run", ro["read_only_tail"] == 2, ro["read_only_tail"])
check("B4 last_write_at + since_write", (ro["last_write_at"], ro["since_write"]) == (2, 2), ro)
check("B5 the FORMAT is stamped", ro["format"] == pg.FORMAT)
ro2 = pg.analyze([{"tool": "fs.read", "node": "n9"}], ["n9"])
check("B6 a tail round on an OPEN step sets touched_open", ro2["touched_open"] is True, ro2)

# ── C · trapping ────────────────────────────────────────────────────────────
short = pg.trapping({"format": pg.FORMAT, "read_only_tail": 5, "since_write": 5, "writes": 0})
check("C1 a short tail is not trapping", short["trapping"] is False, short)
long_write = pg.trapping({"format": pg.FORMAT, "read_only_tail": 9, "since_write": 4, "writes": 2})
check("C2 a long read-only tail after a write IS trapping", long_write["trapping"] is True, long_write)
check("C3 the recovery names the read-only run",
      "read-only" in (long_write.get("recovery") or ""), long_write.get("recovery"))
never = pg.trapping({"format": pg.FORMAT, "read_only_tail": 12, "since_write": 12, "writes": 0})
check("C4 with nothing ever written the recovery says so",
      "no file has been written" in (never.get("recovery") or ""), never.get("recovery"))
touched = pg.trapping({"format": pg.FORMAT, "read_only_tail": 10, "since_write": 3,
                       "writes": 1, "touched_open": True})
check("C5 a tail on an OPEN step is progress, never trapping", touched["trapping"] is False, touched)
check("C6 a custom threshold is honoured",
      pg.trapping({"format": pg.FORMAT, "read_only_tail": 3, "since_write": 3, "writes": 1},
                  3)["trapping"] is True)

# ── D · advise ──────────────────────────────────────────────────────────────
empty = pg.advise({})
check("D1 an empty profile is `gaps` with three findings",
      empty["verdict"] == "gaps" and len(empty["findings"]) == 3, empty)
full = pg.advise({"monitors_progress": True, "distinguishes_open": True, "tailors_recovery": True})
check("D2 a full profile is `clear`", full["verdict"] == "clear" and not full["findings"], full)

# ── E · the CLI ─────────────────────────────────────────────────────────────
p = _run_guard("readout", {"cards": cards, "open_nodes": ["n1"]})
check("E1 CLI readout runs and stamps the FORMAT",
      p.returncode == 0 and json.loads(p.stdout).get("format") == pg.FORMAT, p.stderr[-200:])
check("E2 CLI readout matches the in-process read-out",
      json.loads(p.stdout)["read_only_tail"] == 2, p.stdout[:200])

clean = [{"tool": "fs.write"}, {"tool": "fs.read"}]
p = _run_guard("verdict", {"cards": clean, "threshold": 2})
check("E3 CLI verdict on a clean session exits 0", p.returncode == 0, p.stdout[:200])
trap = [{"tool": "fs.read"}] * 9
p = _run_guard("verdict", {"cards": trap, "threshold": 8})
check("E4 CLI verdict on a trapping session exits 1 and is trapping",
      p.returncode == 1 and json.loads(p.stdout)["trapping"] is True, p.stdout[:200])

p = _run_guard("classify", {"card": {"tool": "fs.edit"}})
check("E5 CLI classify names the kind", json.loads(p.stdout)["kind"] == "write", p.stdout[:200])
p = _run_guard("advise", {"profile": {}})
check("E6 CLI advise runs", p.returncode == 0 and json.loads(p.stdout)["verdict"] == "gaps")

p = _cli("harness")
check("E7 `forge.py harness` lists the group (docstring starts with Round N)",
      "progressguard" in p.stdout, p.stdout[-300:] if p.returncode else "(listed)")

print("---")
ok = len(CHECKS) - len(FAILED)
print("0ebe9c9f1f83: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
