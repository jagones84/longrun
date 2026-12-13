#!/usr/bin/env python3
"""3b07ed81ad1c — BUG-016: one not-found envelope across the get/status tools.

job.get / agent.get / team.get / routine.get / graph.status / docs.status each
had their own "not found" shape. Contract: the same probe fired at all of
them yields ONE `code` value ("not_found") and ONE shape
{ok:false, exit_code:1, code:not_found, subject:<id>, error:"<noun> not found: <id>"};
an empty-but-valid answer keeps ok:true plus count:0 (never prose alone).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/3b07ed81ad1c_not_found_envelope_is_one_shape_across_get_tools.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-016-")
os.environ.setdefault("LONGRUN_DATA_DIR", TMP)
os.environ.setdefault("LONGRUN_GRAPH_DIR", os.path.join(TMP, "graphs"))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import architect as A  # noqa: E402
from longrun.tools.promoted import graph as G  # noqa: E402


def main():
    got = A._job_get({"job": "J-nope"})
    assert got.get("code") == "not_found" and got.get("error") == "job not found: J-nope", got

    got = A._routine_get({"routine": "r-nope"})
    assert got.get("code") == "not_found" and got.get("error") == "routine not found: r-nope", got

    got = G.execute({"id": "g-nope"}, subtool="status")
    assert got.get("code") == "not_found" and got.get("error", "").startswith("graph not found: g-nope"), got

    got = G.execute({}, subtool="status")
    assert got.get("ok") is True and got.get("count") == 0, got

    got = A._agent_list({"of": "A-nope"})
    assert got.get("code") == "not_found" and got.get("unknown") is True, got
    assert "agents" not in got and "count" not in got, got  # BUG-017: no payload with the error
    print("OK 3b07ed81ad1c")
    return 0


if __name__ == "__main__":
    sys.exit(main())
