#!/usr/bin/env python3
"""6d35061da37d — selective sandbox locked trust on untrusted surfaces codemode heldout miner docker uid match

WHY: Measured 2026-12-17 (convergence session muse-gaps123): the three
surfaces that execute FOREIGN code — mcp_codemode.run_code (composes code,
stages a token coords file), plan/heldout's production runner (evaluates
candidate proposals) and skills_miner._run_check (runs a candidate-authored
check.py) — called sandbox.run with NO trust, so with the global
sandbox.backend=none (JAG-59) they ran on the HOST. trust='locked' alone
was not enough: the docker argv ran as uid 65534 while sandbox workspaces
are owned by the host uid (0o755), so a locked run died with Permission
denied, and alpine has no python3. This pin locks the selective fix:
locked trust at exactly those three sites, docker argv running as the
host uid:gid (coords 0o600 stays owner-only, workspace stays writable),
and an image that carries python3 — while the global backend stays none.

Run: python3 tests/acceptance/6d35061da37d_selective_sandbox_locked_trust_on_untrusted_surfaces_codemode_heldout_miner_docker_uid_match.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ---- config: global backend untouched (JAG-59), image carries python3 ----
cfg_text = _src("config/tools.yaml")
check("global sandbox backend stays none (JAG-59)",
      "\n  backend: none" in cfg_text)
check("sandbox image carries python3 (python:3.12-alpine)",
      "image: python:3.12-alpine" in cfg_text)

# ---- docker argv runs as the host uid:gid, never 65534 ----
from longrun.tools import sandbox

argv = sandbox._docker_argv({"sandbox": {"network": True, "memory_mb": 256,
                                         "pids_limit": 128, "cpus": "1.0"}},
                            "/tmp/ws", "true", "python:3.12-alpine")
uid_pair = "%d:%d" % (os.getuid(), os.getgid())
check("docker argv --user matches the host uid:gid",
      "--user" in argv and argv[argv.index("--user") + 1] == uid_pair,
      repr(argv))
check("docker argv never runs as 65534", "65534:65534" not in argv)

# ---- the three untrusted call sites pass trust='locked' ----
codemode = _src("src/longrun/interop/mcp_codemode.py")
check("mcp_codemode.run_code passes trust='locked'",
      'trust="locked"' in codemode or "trust='locked'" in codemode)
heldout = _src("src/longrun/plan/heldout.py")
check("heldout production runner passes trust='locked'",
      'trust="locked"' in heldout or "trust='locked'" in heldout)
miner = _src("src/longrun/util/skills_miner.py")
check("skills_miner._run_check passes trust='locked'",
      'trust="locked"' in miner or "trust='locked'" in miner)

# ---- trusted surfaces stay standard (no locked leak) ----
verify = _src("src/longrun/plan/verify.py")
check("plan/verify stays standard (no trust='locked')",
      'trust="locked"' not in verify and "trust='locked'" not in verify)

# ---- behaviour: a locked run is isolated AND can run python3 ----
probe = sandbox.probe()
check("docker is the available isolated backend", bool(
    (probe.get("available") or {}).get("docker", {}).get("ok")), repr(probe))
if (probe.get("available") or {}).get("docker", {}).get("ok"):
    res = sandbox.run("python3 -c 'print(40 + 2)'", run_id="pin-locked",
                      trust="locked", timeout=120)
    check("locked run executes python3 in the sandbox",
          res.get("sandboxed") is True and res.get("exit_code") == 0
          and "42" in (res.get("stdout") or ""), repr(res)[:400])
    host_secret = os.path.expanduser("~/.longrun/data/operator_memory.jsonl")
    res2 = sandbox.run("cat %s" % host_secret, run_id="pin-locked",
                       trust="locked", timeout=120)
    check("locked run cannot read a host data file",
          res2.get("sandboxed") is True and res2.get("exit_code") != 0,
          repr(res2)[:400])
    res3 = sandbox.run("touch wrote_inside.txt && ls", run_id="pin-locked",
                       trust="locked", timeout=120)
    check("locked run can write inside its own workspace",
          res3.get("exit_code") == 0
          and "wrote_inside.txt" in (res3.get("stdout") or ""),
          repr(res3)[:400])

# ---- fail-closed: an unknown backend under locked refuses, never hosts ----
bad = sandbox.run("true", run_id="pin-locked", trust="locked",
                  backend="bogus", timeout=30)
check("unknown backend under locked refuses with 126",
      bad.get("exit_code") == 126 and bad.get("sandboxed") is False,
      repr(bad)[:300])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
