#!/usr/bin/env python3
"""ea72188fbeba — service restart keeps in-flight detached work alive via KillMode process

WHY: `deploy/longrun.service` set no KillMode, so systemd used the default
`KillMode=control-group`: on stop/restart it SIGTERMs the main process and THEN
SIGKILLs every process left in the cgroup. The harness runs long tools DETACHED
(`tools/bgjobs.py` spawns them with `start_new_session=True`, which escapes the
session but NOT the cgroup), so a detached job was killed mid-run on every landing
restart and the resumed turn, told its result was UNKNOWN, re-ran the whole tool.
Measured 2026-12-31 (all today, CET): 5 "was running when the service stopped"
observations across sessions 0996e7480d3f (x3), architect (x1), 0f3d55228d16 (x1),
killing 3 shell.exec + 1 python.run + 1 job.wait; 15 systemd restart events.
`KillMode=process` makes systemd signal ONLY the main process, so the detached job
survives and the resumed turn re-attaches. This pin guards the CONTRACT and the
neighbouring directives a future edit must not silently drop.

Run: python3 tests/acceptance/ea72188fbeba_service_restart_keeps_in_flight_detached_work_alive_via_killmode_process.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []

SERVICE = os.path.join(REPO, "deploy", "longrun.service")
INSTALLER = os.path.join(REPO, "deploy", "install-service.sh")


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _active_directives(text):
    """The `Key=Value` lines of a systemd unit, COMMENTS and blanks dropped.

    A pin must read the real directive, not a comment that MENTIONS it: the unit
    itself carries a `KillMode=…` explanation, so a naive substring match would
    stay green even if the live directive were removed.
    """
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            out.setdefault(k.strip(), []).append(v.strip())
    return out


print("=== ea72188fbeba: restart keeps detached in-flight work alive (KillMode=process) ===")

# 1. The tracked template exists and sets KillMode=process as a REAL directive.
assert os.path.isfile(SERVICE), "missing %s" % SERVICE
unit_text = open(SERVICE, encoding="utf-8").read()
unit = _active_directives(unit_text)
check("template deploy/longrun.service sets KillMode=process",
      unit.get("KillMode") == ["process"],
      "KillMode directives = %r" % (unit.get("KillMode"),))

# 2. The neighbouring directives the fix must NOT drop (the contract's other half):
#    an always-on unit that restarts promptly, with a bounded stop that never
#    stretches a restart.
check("template keeps Restart=always", unit.get("Restart") == ["always"],
      "Restart = %r" % (unit.get("Restart"),))
check("template keeps RestartSec=3", unit.get("RestartSec") == ["3"],
      "RestartSec = %r" % (unit.get("RestartSec"),))
check("template keeps TimeoutStopSec=25", unit.get("TimeoutStopSec") == ["25"],
      "TimeoutStopSec = %r" % (unit.get("TimeoutStopSec"),))

# 3. The directive lives in the [Service] section, where systemd would honour it
#    (a stray key under [Unit]/[Install] is not a kill mode at all).
_service_section = unit_text.split("[Service]", 1)
check("KillMode sits inside the [Service] section",
      len(_service_section) == 2 and "KillMode=process" in _service_section[1].split("[", 1)[0],
      "no [Service] section or directive outside it")

# 4. The installer ships THIS template: install-service.sh installs
#    `$DEPLOY_DIR/longrun.service` (the file pinned above), so a clone that runs
#    `bash deploy/install-service.sh` gets `KillMode=process` on its host too.
assert os.path.isfile(INSTALLER), "missing %s" % INSTALLER
inst = open(INSTALLER, encoding="utf-8").read()
check("install-service.sh sources deploy/longrun.service (the pinned template)",
      'SRC="$DEPLOY_DIR/longrun.service"' in inst and 'sed "s|@REPO@|$REPO|g" "$SRC" > "$DST"' in inst,
      "installer does not derive the installed unit from the pinned template")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
