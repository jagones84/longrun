#!/usr/bin/env python3
"""61f8650d2472 — `forge.py tools ls` shows the operator's APPROVALS posture.

`/api/tools` carries the approvals policy (`mode`, `outside_workspace`, and the
dangerous opt-ins `allow_nucleous_write`/`allow_matrix_promote`/`matrix_enabled`/
`auto_implement_documents`), reachable through the WebUI Settings. A `mode=full`
(never asks) or an ON `allow_nucleous_write` (the agent may rewrite the framework)
is exactly what an operator must SEE from the terminal. `tools ls` already reads
that payload for the tool list + sandbox; it now prints the approvals line too.

Contract:
  A) a full policy dict prints every listed key, booleans lowercased;
  B) a partial policy prints only the keys present;
  C) no `policy` -> no approvals line, no crash;
  D) a non-bool value is printed as-is.

Deterministic: `forge.req` is stubbed, stdout captured; no server, no model.
Run: python3 tests/acceptance/61f8650d2472_tools_ls_approvals_posture.py
"""
import io
import os
import sys
import contextlib
import tempfile
import types

TMP = tempfile.mkdtemp(prefix="sf-v1432-")
os.environ["LONGRUN_DATA_DIR"] = TMP
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge as F  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def run_ls(tools_out):
    F.req = lambda *a, **k: tools_out
    args = types.SimpleNamespace(action="ls", value=None, value2=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        F.cmd_tools(args)
    return buf.getvalue()


def base(pol):
    out = {"tools": [], "sandbox": {"backend": "none", "isolated": False}}
    if pol is not None:
        out["policy"] = pol
    return out


# ---- A: the full posture -----------------------------------------------------
out = run_ls(base({
    "mode": "full", "outside_workspace": "auto", "allow_nucleous_write": False,
    "allow_matrix_promote": True, "matrix_enabled": True, "auto_implement_documents": True,
}))
check("A1 the line names the approval MODE", "approvals:" in out and "mode=full" in out,
      out.replace("\n", " | ")[:220])
check("A2 the dangerous opt-in is shown, lowercased",
      "allow_nucleous_write=false" in out and "allow_matrix_promote=true" in out)
check("A3 the other posture keys are shown",
      "outside_workspace=auto" in out and "auto_implement_documents=true" in out
      and "matrix_enabled=true" in out)

# ---- B: a partial posture ----------------------------------------------------
out2 = run_ls(base({"mode": "normal", "allow_nucleous_write": True}))
check("B1 only the present keys are printed",
      "mode=normal" in out2 and "allow_nucleous_write=true" in out2
      and "matrix_enabled" not in out2, out2.replace("\n", " | ")[:200])

# ---- D: a non-bool value is printed as-is ------------------------------------
out3 = run_ls(base({"mode": "normal"}))
check("D1 a non-bool value keeps its form", "mode=normal" in out3)

# ---- C: no policy -> no approvals line, no crash -----------------------------
out4 = run_ls(base(None))
check("C1 no policy -> no approvals line and no crash",
      "approvals:" not in out4 and "sandbox:" in out4, out4.replace("\n", " | ")[:160])

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
