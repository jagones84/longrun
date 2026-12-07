#!/usr/bin/env python3
"""a9a41f9136de — the optimizer's policy snapshot never lets the byte cap drop a named tool.

`optimizer._policy_snapshot` shows the LIVE values of the tools the evidence names,
so the model may only propose an `add`/`remove` for a rule it was SHOWN. It ends
with `"\\n".join(rows)[:9000]`. Each tool contributed its row line followed by its
`deny why` / `deny proof` detail lines, so a tall detail section (7af14fe34f48 gave the
store-deny family its proofs) pushed the tail past 9000 and TRUNCATED a whole tool
row away — the 4th named tool vanished from the snapshot (found on the live data:
`_policy_snapshot` returned exactly 9000 chars, `fs.edit`'s row gone).

Contract:
  A  with five fired tools, the cap still yields four named tool rows;
  B  the 5th is capped out (the `[:4]` cap is unchanged);
  C  every named tool ROW precedes every detail line (so the byte cap can only
     truncate the detail tail, never a tool the evidence named);
  D  the snapshot stays bounded by the 9000-char cap.

Deterministic: temp dirs, no model, no server.
Run: python3 tests/acceptance/a9a41f9136de_optimizer_snapshot_rows_first.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1424-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server          # noqa: E402,F401
from longrun.tools import registry       # noqa: E402
from longrun.evolve import optimizer as O  # noqa: E402

registry._external_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:200]) if detail else ""))


_many = {"firings": {"%s:deny:x" % t: {"n": 10 - i}
                     for i, t in enumerate(("shell.exec", "fs.read", "fs.write",
                                            "fs.edit", "git.run"))},
         "retired_rules": []}

snap = O._policy_snapshot(_many)
lines = snap.split("\n")
row_idx = [i for i, ln in enumerate(lines) if ln and not ln.startswith("  ")]
det_idx = [i for i, ln in enumerate(lines) if ln.startswith("  ")]
tools = [lines[i].split(":", 1)[0] for i in row_idx]

check("A the cap yields four named tool rows", len(row_idx) == 4, tools)
check("B the 5th tool is capped out", not any(ln.startswith("git.run:") for ln in lines))
check("C every named tool row precedes every detail line",
      (not det_idx) or max(row_idx) < min(det_idx),
      {"rows": row_idx, "details": det_idx[:3]})
check("D the snapshot is still bounded", len(snap) <= 9000, len(snap))
check("E the four rows are the top tool by firings, in order",
      tools[:4] == ["shell.exec", "fs.read", "fs.write", "fs.edit"], tools)

print("\n---\nv1424: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
