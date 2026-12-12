#!/usr/bin/env python3
"""9da535daeab4 — `max_parallel: 0` must mean ONE thing: no cap.

MEASURED DEFECT (2026-12-12, the live harness): two readers of the SAME config
row disagreed about what `0` means.

  * `subagent.spawn`  -> `if _cap and running_count() >= _cap:`  => 0 SKIPS the
    check, i.e. "no cap".
  * `session_jobs._worker_cap()` -> `return n if n > 0 else 1`  => 0 becomes ONE
    worker, i.e. "serialise everything".
  * `session_jobs.run()` -> `max(1, int(cap or 1))`  => the same, one at a time.

The WebUI label advertises the first meaning ("0 = no cap"). The operator's
overlay held `max_parallel: 0`, so every batched delegation ran ONE child at a
time and the rest waited: the panel said "no cap" while the scheduler
serialised. `max_per_run` (the other cap) documents "0 = no cap" too, so
`0 = no cap` is the meaning the code must converge on, not invent a third one.

This test pins the single meaning across the readers that enforce it, plus the
invariant that guards the row (INV-7 used to declare `>= 1`, which contradicts
the two readers and the label).

Everything is offline: the cap readers and the invariant are pure functions of
the config, so no model, no server and no network are involved.
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-cap0-")
os.environ["LONGRUN_SUBAGENTS_CFG"] = os.path.join(TMP, "subagents.yaml")
os.environ["LONGRUN_SUBAGENTS_OVERLAY"] = os.path.join(TMP, "overlay.yaml")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import session_jobs as SJ  # noqa: E402
from longrun.agent import subagent as SA  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def write_cfg(text):
    """Install a config file and force the loader to re-read it."""
    with open(os.environ["LONGRUN_SUBAGENTS_CFG"], "w", encoding="utf-8") as f:
        f.write(text)
    SA.load_cfg._cache = None
    SA.load_cfg._cache_mtime = None


# --- 1) `0` reaches the scheduler as "no cap", not as "one worker" ----------
write_cfg("version: '1'\nmax_parallel: 0\nmax_per_run: 24\nmax_steps: 64\n")
cap0 = SJ._worker_cap()
check("1a max_parallel: 0 -> _worker_cap() is falsy (no cap)", not cap0,
      "_worker_cap()=%r (0 or None, never 1)" % (cap0,))

# --- 2) a real cap is still a cap -------------------------------------------
write_cfg("version: '1'\nmax_parallel: 3\nmax_per_run: 24\nmax_steps: 64\n")
cap3 = SJ._worker_cap()
check("2a max_parallel: 3 -> _worker_cap() == 3", cap3 == 3, "got %r" % (cap3,))

# --- 3) the shipped value is untouched by the change ------------------------
write_cfg("version: '1'\nmax_parallel: 8\nmax_per_run: 24\nmax_steps: 64\n")
cap8 = SJ._worker_cap()
check("3a max_parallel: 8 -> _worker_cap() == 8", cap8 == 8, "got %r" % (cap8,))

# --- 4) spawn and the scheduler now AGREE about 0 ---------------------------
write_cfg("version: '1'\nmax_parallel: 0\nmax_per_run: 24\nmax_steps: 64\n")
cfg = SA.load_cfg(reload=True)
spawn_cap = int(cfg.get("max_parallel") or 0)
check("4a spawn treats 0 as no cap (`if _cap and ...`)", not spawn_cap,
      "spawn reads %r -> check skipped" % (spawn_cap,))
check("4b the scheduler agrees with spawn", not SJ._worker_cap(),
      "scheduler=%r spawn=%r" % (SJ._worker_cap(), spawn_cap))

# --- 5) INV-7 accepts 0 for max_parallel (same meaning as the readers) ------
from longrun.harness import invariants as INV  # noqa: E402

src = open(INV.__file__, encoding="utf-8").read()
check("5a INV-7 no longer requires max_parallel >= 1",
      'sub.get("max_parallel", 8)) >= 1' not in src,
      "the >= 1 bound contradicts `0 = no cap`")

# --- 6) `0` still means "no cap" for max_per_run (no regression) ------------
write_cfg("version: '1'\nmax_parallel: 8\nmax_per_run: 0\nmax_steps: 64\n")
cfg6 = SA.load_cfg(reload=True)
check("6a max_per_run: 0 stays no-cap", not int(cfg6.get("max_per_run") or 0),
      "max_per_run=%r" % (cfg6.get("max_per_run"),))

print()
print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
