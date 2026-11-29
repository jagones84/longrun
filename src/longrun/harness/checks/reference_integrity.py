#!/usr/bin/env python3
"""Reference integrity — every reference to an agent id resolves to a live agent.

Round 174. Source: the IIT-vs-harness report
(`Reserach/data/AI/Consciousness_Theory/reports/2026-11-30_iit-agent-harness.md`),
whose verdict is that the engineering reach of the integration argument is not a
Φ score but *coherence* — one truth per fact, and a contradiction SURFACED rather
than tolerated. This module is that reach, applied to the harness's own registries.

The orchestration layers point at agents by string id: a job names its workers
(`agents`) and its `coordinator`; a team names its `members`. Those references are
deliberately tolerant — deleting an agent FILTERS the id out of every job and team
(`orchestrate/jobs.scrub_agent`, the teams delete path) and reports nothing, and
`jobs.create` accepts any id — so a job can be created pointing at an agent that
does not exist and no surface says so. The graph census cannot: it node-ifies every
team member precisely so a membership edge "has no orphan"
(`harness/graph_topology._teams_graph`). Only a check that KNOWS the roster can.

Three kinds of finding, each carrying a locator (the owning job/team and the ref):

  * `dangling-job-worker`      — a job lists a worker absent from the roster;
  * `dangling-job-coordinator` — a job's coordinator is absent from the roster;
  * `dangling-team-member`     — a team lists a member absent from the roster.

Pure: a plain-data payload in, findings out, no app import (ADR-0003). The only
adapter is `core/forge.py` (`python3 forge.py refcheck audit FILE.json`), which reads
the LIVE registries through the census seam `longrun.harness.graph_topology.sources`.

  audit(payload) -> {"format", "verdict": "clean"|"defects", "findings": [...]}
"""
from __future__ import annotations

FORMAT = "longrun-reference-integrity/1"
MAX_FINDINGS = 200


def _roster(agents):
    """The set of live agent ids (strings), from a roster list."""
    ids = set()
    for a in agents or ():
        if isinstance(a, dict) and a.get("id"):
            ids.add(str(a["id"]))
    return ids


def audit(payload):
    """The dangling references a registry snapshot carries.

    `payload` = {"agents": [...], "jobs": [...], "teams": [...]}; any key may be
    absent and is then treated as empty. `verdict` is `clean` when every reference
    resolves against the agent roster.
    """
    payload = payload if isinstance(payload, dict) else {}
    roster = _roster(payload.get("agents"))
    findings = []

    for j in payload.get("jobs") or ():
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id") or "?")
        for wid in j.get("agents") or ():
            if str(wid) not in roster:
                findings.append({"kind": "dangling-job-worker", "owner": jid, "ref": str(wid),
                                 "detail": "job %s lists worker %s, which is not in the agent roster"
                                           % (jid, wid)})
        coord = j.get("coordinator")
        if coord and str(coord) not in roster:
            findings.append({"kind": "dangling-job-coordinator", "owner": jid, "ref": str(coord),
                             "detail": "job %s names coordinator %s, which is not in the agent roster"
                                       % (jid, coord)})

    for t in payload.get("teams") or ():
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "?")
        for m in t.get("members") or ():
            if str(m) not in roster:
                findings.append({"kind": "dangling-team-member", "owner": tid, "ref": str(m),
                                 "detail": "team %s lists member %s, which is not in the agent roster"
                                           % (tid, m)})

    if len(findings) > MAX_FINDINGS:
        findings = findings[:MAX_FINDINGS]
    return {"format": FORMAT,
            "verdict": "defects" if findings else "clean",
            "findings": findings}
