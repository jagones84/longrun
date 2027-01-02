#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a restore point is never silently overwritten by `prepare()`.) — pins wording/structure/call-shape in core, m.py; drift reddens it with the behaviour intact
"""f4c9387828fb — a restore point is never silently overwritten by `prepare()`.

Found in the self-evolution controller: `prepare()` names its save point
`evo/restore-<YYYYmmdd-HHMMSS>` from `_stamp()`, one-second resolution, and tags it
with `git tag -f`. Two `prepare()` calls inside the SAME second therefore collide:
the second `-f` MOVES the first tag onto the newer commit, so the earlier restore
point disappears while `restore_points()` still reports a plausible list. The whole
"the previous configuration is always recoverable" guarantee rested on that tag.

`prepare()` now allocates a COLLISION-FREE name (`<base>`, `<base>-2`, `<base>-3`, …)
and never rewrites an existing save point.

The clock is pinned (`_stamp` monkeypatched) so the collision is reproduced in
microseconds — no sleep, no wall-clock race. Fixture repository, no network, no
model, no server.
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"),
           encoding="utf-8").read()
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    target = os.path.join(repo, "src", "longrun", "m.py")
    with open(target, "w") as f:
        f.write("v=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "one")
    first = _git(repo, "rev-parse", "HEAD").stdout.strip()

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402

    # Pin the clock: every save point in this run wants the SAME name.
    ev._stamp = lambda: "20260101-120000"

    a = ev.prepare("first")
    check("A the first restore point is torn", a.get("ok") is True, a)
    check("A2 it is named from the pinned clock",
          a.get("tag") == "evo/restore-20260101-120000", a.get("tag"))

    with open(target, "w") as f:
        f.write("v=2\n")
    _git(repo, "commit", "-aqm", "two")
    second = _git(repo, "rev-parse", "HEAD").stdout.strip()

    b = ev.prepare("second")
    check("B the second restore point is also torn", b.get("ok") is True, b)
    check("C the two save points have DIFFERENT tag names (no collision)",
          a.get("tag") != b.get("tag"), "%r vs %r" % (a.get("tag"), b.get("tag")))

    still = _git(repo, "rev-parse", "%s^{commit}" % a["tag"])
    check("D the FIRST tag still exists and still points at the OLD commit",
          still.returncode == 0 and still.stdout.strip() == first,
          "%r -> %r (wanted %s)" % (a.get("tag"), still.stdout.strip(), first))
    now = _git(repo, "rev-parse", "%s^{commit}" % b["tag"])
    check("E the second tag points at the newer commit",
          now.returncode == 0 and now.stdout.strip() == second,
          "%r -> %r (wanted %s)" % (b.get("tag"), now.stdout.strip(), second))

    pts = ev.restore_points(10)
    names = [p["tag"] for p in pts]
    check("F both save points are listed (nothing lost from the record)",
          a["tag"] in names and b["tag"] in names, names)

    c = ev.prepare("third")
    check("G a third call keeps growing the suffix instead of clobbering",
          c.get("ok") is True and c.get("tag") not in (a["tag"], b["tag"])
          and c.get("tag").startswith("evo/restore-20260101-120000"), c)

    check("H prepare() carries no force-tag path (the fix is in the CODE, not only in behaviour)",
          "_free_restore_tag(" in SRC and '["tag", "-f", tag]' not in SRC)

    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---\nv1506: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
