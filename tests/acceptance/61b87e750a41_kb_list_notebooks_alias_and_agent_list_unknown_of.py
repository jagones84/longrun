#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (BUG-018 (+ BUG-015, BUG-013 guards): notebook namespace,) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""61b87e750a41 — BUG-018 (+ BUG-015, BUG-013 guards): notebook namespace,
hotload schema gap, tunnelled-action refusal.

BUG-018: the notebook API was split (`kb.notebook_delete` vs
`knowledge.list_notebooks`). Contract: `kb.list_notebooks` is registered and
returns the same payload as `knowledge.list_notebooks`.

BUG-015: an execute() branch with no TOOL_SCHEMAS row was a silent no-op.
Contract: hotload reports it in errors[] ("never advertises it").

BUG-013: a harness action returned as a TOOL result vanished silently.
Contract: the agent loop turns it into a loud note in the observation
("was NOT applied").

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/61b87e750a41_kb_list_notebooks_alias_and_agent_list_unknown_of.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-018-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import architect as A  # noqa: E402


def main():
    # BUG-018: alias registered in schema + dispatch, same payload.
    assert "kb.list_notebooks" in A.TOOL_SCHEMAS, "kb.list_notebooks not registered"
    assert "kb.list_notebooks" in A._SUBTOOL_MAP, A._SUBTOOL_MAP.keys()
    got = A._SUBTOOL_MAP["kb.list_notebooks"]({})
    from longrun.memory import knowledge as kb
    assert got.get("notebooks") == kb.list_notebooks(), got

    # BUG-015: hotload must report an unadvertised execute branch.
    from longrun.core import matrix as M
    src_path = os.path.join(TMP, "src", "Matrix", "tools", "gaptest.py")
    os.makedirs(os.path.dirname(src_path), exist_ok=True)
    with open(src_path, "w", encoding="utf-8") as f:
        f.write('TOOL_SCHEMAS = {"gaptest.known": {"type": "object", "properties": {}, "required": []}}\n'
                'def execute(args, run_id=None, subtool=None):\n'
                '    sub = (args or {}).get("action")\n'
                '    if sub == "known":\n'
                '        return {"ok": True}\n'
                '    if sub == "secret":\n'
                '        return {"ok": True}\n'
                '    return {"ok": False, "error": "unknown subtool %r" % sub}\n')
    out = M.hotload(repo_root=TMP)
    errs = [e for e in (out.get("errors") or []) if "secret" in str(e)]
    assert errs and "never advertises it" in str(errs[0]), out

    # BUG-013: tunnelled harness action refused loudly in agent.py source.
    agent_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                     encoding="utf-8").read()
    assert "tunnelled harness action" in agent_src, "tunnel note missing"
    assert "was NOT applied" in agent_src, "tunnel note must say NOT applied"
    print("OK 61b87e750a41")
    return 0


if __name__ == "__main__":
    sys.exit(main())
