#!/usr/bin/env python3
"""0d93d8edee33 — sandbox.run(ro_binds=...) exposes EXTRA host paths READ-ONLY.

RDD held-out judge (2026-12-19). `heldout.run()` runs the sealed judge via
`sandbox.run(..., workspace=suite, trust="locked")`, whose locked profile bounds
ONLY the suite dir — so the CANDIDATE the judge must evaluate (living under
/tmp) was invisible and every promotion was refused ("A0 no candidate
directory"). The fix adds a minimal, general read-only bind:
`run(..., ro_binds=[<path>, ...])`.

Pinned here at the argv level (no container, no host execution):
  * `run` accepts `ro_binds`; the DEFAULT keeps today's argv byte-for-byte;
  * docker: one `-v <p>:<p>:ro` per path, AFTER the `/work` rw bind and still
    before the image (a `docker run` option, not a command word);
  * bwrap: one `--ro-bind <p> <p>` per path, AFTER the `/tmp` tmpfs (so a
    candidate under /tmp is not shadowed) and before `/bin/sh`.

Deterministic: no server, no network, no model.
Run: python3 tests/acceptance/0d93d8edee33_sandbox_ro_binds_extra_host_paths_read_only.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import sandbox  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


CFG = {"sandbox": {"network": False, "memory_mb": 512, "pids_limit": 128, "cpus": "1"}}
WS = "/tmp/lr-ro-binds-ws"
CMD = "echo probe"
IMG = "longrun-sandbox:test"
P = "/tmp/lr-candidate-xyz"


def _values(argv, flag):
    """Every value that follows `flag` in argv (the option's argument)."""
    return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == flag]


# ---- A: the public contract, and the UNCHANGED default ---------------------------
sig = getattr(sandbox.run, "__code__", None)
check("A1 sandbox.run accepts ro_binds",
      sig is not None and "ro_binds" in sig.co_varnames)
d0 = sandbox._docker_argv(CFG, WS, CMD, IMG)
check("A2 default docker argv carries NO read-only bind",
      all(not v.endswith(":ro") for v in _values(d0, "-v")),
      repr(_values(d0, "-v")))
check("A3 default bwrap argv has no candidate bind", P not in sandbox._bwrap_argv(WS, CMD))

# ---- B: docker — one `:ro` bind per path, after /work, before the image ----------
d1 = sandbox._docker_argv(CFG, WS, CMD, IMG, ro_binds=[P])
vols = _values(d1, "-v")
bind = "%s:%s:ro" % (P, P)
check("B1 docker adds the path read-only at the SAME absolute path",
      bind in vols, repr(vols))
check("B2 the ro bind comes AFTER the /work rw bind",
      vols.index(WS + ":/work:rw") < vols.index(bind), repr(vols))
check("B3 the ro bind is a `docker run` option, before the image",
      d1.index(bind) < d1.index(IMG))

# ---- C: bwrap — one `--ro-bind p p` per path, after /tmp tmpfs, before /bin/sh ---
b1 = sandbox._bwrap_argv(WS, CMD, ro_binds=[P])
ro_i = next((i for i, a in enumerate(b1[:-2])
             if a == "--ro-bind" and b1[i + 1] == P and b1[i + 2] == P), -1)
check("C1 bwrap adds the path read-only at the SAME absolute path",
      ro_i != -1, repr(b1))
check("C2 the ro bind comes AFTER the /tmp tmpfs (candidate not shadowed)",
      ro_i != -1 and ro_i > b1.index("--tmpfs"),
      "tmpfs@%s ro_bind@%s" % (b1.index("--tmpfs"), ro_i))
check("C3 the ro bind lands BEFORE the command (/bin/sh)",
      ro_i != -1 and ro_i < b1.index("/bin/sh"))

# ---- D: several paths at once ------------------------------------------------
d2 = sandbox._docker_argv(CFG, WS, CMD, IMG, ro_binds=[P, "/tmp/other"])
v2 = _values(d2, "-v")
check("D1 every path gets its own read-only bind",
      (P + ":" + P + ":ro") in v2 and "/tmp/other:/tmp/other:ro" in v2, repr(v2))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
