#!/usr/bin/env python3
"""54145d0be179 (RED) — the workspace boundary sees the ATTACHED `-C<path>` shell form.

`registry._shell_paths` bounds the explicit directories a shell command names, and
`touches_outside` turns any path outside the session workspace into an approval
reason. It handled the SPACED forms (`cd /x`, `-C /x`, `--directory=/x`) but not
the ATTACHED short form git/make/tar accept — `git -C/etc clean`, `make -C/usr/src`
— so that spelling reached outside with NO boundary reason on the card. Same family
as the earlier fixes for `$VAR` (`cat $HOME/.ssh/id_rsa`) and `workspace` (ad4b0a4bc99f).

Contract:
  A) `_shell_paths` extracts the path from `-C<path>` (relative or absolute);
  B) `touches_outside` reports a shell command that `-C`s to a dir OUTSIDE the ws;
  C) a `-C` to a dir INSIDE the workspace is NOT reported (no false positive);
  D) the spaced forms and plain `cd` still work.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/54145d0be179_shell_attached_c_path.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


WS = tempfile.mkdtemp(prefix="sf-v1365-ws-")
os.makedirs(os.path.join(WS, "sub"), exist_ok=True)

# ---- A: extraction of the attached form ------------------------------------
check("A1 `git -C/etc clean` names /etc",
      "/etc" in R._shell_paths("git -C/etc clean"),
      str(R._shell_paths("git -C/etc clean")))
check("A2 `git -C/etc/repo status` names /etc/repo",
      "/etc/repo" in R._shell_paths("git -C/etc/repo status"),
      str(R._shell_paths("git -C/etc/repo status")))
check("A3 `make -C/usr/src build` names /usr/src",
      "/usr/src" in R._shell_paths("make -C/usr/src build"),
      str(R._shell_paths("make -C/usr/src build")))
check("A4 the attached RELATIVE form is named too",
      "../outside" in R._shell_paths("git -C../outside clean"),
      str(R._shell_paths("git -C../outside clean")))

# ---- B: outside -> a reason ------------------------------------------------
reason = R.touches_outside("shell.exec", {"command": "git -C/etc clean"}, WS)
check("B1 `-C/etc` outside the workspace IS reported",
      isinstance(reason, str) and "outside" in reason, repr(reason))

# ---- C: inside -> no reason (no false positive) ----------------------------
inside = R.touches_outside("shell.exec", {"command": "git -C%s/sub status" % WS}, WS)
check("C1 `-C<ws>/sub` (inside) is NOT reported", inside is None, repr(inside))

# ---- D: the existing forms still work --------------------------------------
check("D1 `cd /etc` still names /etc", "/etc" in R._shell_paths("cd /etc"),
      str(R._shell_paths("cd /etc")))
check("D2 `git -C /etc clean` (spaced) still names /etc",
      "/etc" in R._shell_paths("git -C /etc clean"),
      str(R._shell_paths("git -C /etc clean")))
check("D3 `--directory=/x` still names /x",
      "/x" in R._shell_paths("tar --directory=/x -xf a"),
      str(R._shell_paths("tar --directory=/x -xf a")))

passed = sum(1 for r in results if r)
print("\nv1365: %d/%d" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
