#!/usr/bin/env python3
"""491204f3b8af — gap P5: devices are a declared, permissioned tool surface.

Before: reaching the phone/tablet meant re-deriving the Termux/SSH bridge
from skill prose. Now tools/devices.py declares devices + actions in
config/devices.yaml and refuses anything undeclared BEFORE any network call.

  B1 list_devices returns the shipped phone/tablet with their actions
  B2 battery on a stub ssh returns parsed percentage/status
  B3 an undeclared action (location on tablet) is refused and the ssh stub
     is NEVER invoked (marker file absent)
  B4 notify is refused while allow_notify is off, stub never invoked
  B5 an unreachable device (stub exits 255) yields {ok: False, error}
     naming the failure — an honest state, not an exception
  B6 unknown device / unknown action are refused without any call

Deterministic: LONGRUN_DEVICES_SSH points at a shell stub; no real device.
"""
import json
import os
import stat
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

TMP = tempfile.mkdtemp(prefix="devices-pin-")
MARKER = os.path.join(TMP, "invoked")
STUB = os.path.join(TMP, "fake-ssh")
STUB_BODY = """#!/bin/sh
echo called >> MARKER_PATH
for a in "$@"; do last="$a"; done
case "$*" in
  *" tab "*) echo refused >&2; exit 255 ;;
esac
case "$last" in
  *termux-battery-status*) printf '%s\\n' '{"percentage": 73, "status": "DISCHARGING", "plugged": "UNPLUGGED"}' ;;
  *uptime*) printf '%s\\n' 'ok'; printf '%s\\n' ' 10:00 up 3 days' ;;
  *) echo 'connection refused' >&2; exit 255 ;;
esac
"""
with open(STUB, "w", encoding="utf-8") as f:
    f.write(STUB_BODY.replace("MARKER_PATH", MARKER))
os.chmod(STUB, os.stat(STUB).st_mode | stat.S_IEXEC)
os.environ["LONGRUN_DEVICES_SSH"] = STUB

from longrun.tools import devices  # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append(bool(ok))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


names = {d["name"] for d in devices.list_devices()}
check("B1", names == {"phone", "tablet"}, str(names))

r = devices.run_action("phone", "battery")
check("B2", r.get("ok") and r.get("percentage") == 73
      and r.get("status") == "DISCHARGING", json.dumps(r))

if os.path.exists(MARKER):
    os.remove(MARKER)
r = devices.run_action("tablet", "location")
check("B3", not r.get("ok") and not os.path.exists(MARKER),
      "refused pre-network: %s" % r.get("error"))

r = devices.run_action("phone", "notify", {"text": "hi"})
check("B4", not r.get("ok") and not os.path.exists(MARKER),
      "notify gated off: %s" % r.get("error"))

r = devices.run_action("tablet", "status")
check("B5", r.get("ok") is False and "error" in r,
      "honest unreachable: %s" % r.get("error"))

r = devices.run_action("fridge", "battery")
r2 = devices.run_action("phone", "root_shell")
check("B6", not r.get("ok") and not r2.get("ok"), "unknown device/action refused")

print("devices pin: %d/%d" % (sum(CHECKS), len(CHECKS)))
sys.exit(0 if all(CHECKS) else 1)
