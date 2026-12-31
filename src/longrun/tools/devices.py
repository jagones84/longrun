"""Devices as a first-class tool surface (gap P5/G2).

The DGX already reaches the operator's Android devices over Tailscale SSH
into Termux (aliases in ~/.ssh/config.d/android.conf, skills/android). Until
now that bridge existed only as skill prose an agent had to re-derive. This
module makes it a declared tool surface:

  * devices and their ssh aliases are CONFIG (config/devices.yaml), not code;
  * every action is declared per device — an action not listed for a device
    is REFUSED before any network call is made;
  * every call has a timeout and returns an honest error dict when a device
    is asleep or unreachable (the tablet-asleep case is a state, not a
    crash);
  * the one write action (notify) is gated by its own per-device flag,
    default off.

Actions: status (ssh + uptime), battery (termux-battery-status), location
(termux-location, provider gps/network), notify (termux-notification).
"""
from __future__ import annotations

import json
import os
import subprocess

from longrun.util import paths

_ACTIONS = ("status", "battery", "location", "notify")
_DEFAULT_TIMEOUT = 20


def _config_path() -> str:
    return os.path.join(paths.REPO_ROOT, "config", "devices.yaml")


def _local_path() -> str:
    return paths.config_overlay_path(os.path.join(paths.REPO_ROOT, "config"),
                                      "devices.local.yaml")


def load_config() -> dict:
    """Shipped devices.yaml with the gitignored local overlay on top."""
    import yaml

    cfg: dict = {"devices": [], "timeout_seconds": _DEFAULT_TIMEOUT}
    for path in (_config_path(), _local_path()):
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                if isinstance(data, dict):
                    if isinstance(data.get("devices"), list):
                        existing: list = cfg["devices"]
                        by_name = {d.get("name"): d for d in existing}
                        for d in data["devices"]:
                            if isinstance(d, dict) and d.get("name"):
                                by_name[d["name"]] = d
                        cfg["devices"] = list(by_name.values())
                    if data.get("timeout_seconds"):
                        cfg["timeout_seconds"] = int(data["timeout_seconds"])
            except Exception:  # noqa: BLE001 — a broken overlay must not kill the tool
                continue
    return cfg


def list_devices() -> list[dict]:
    """Declared devices with their allowed actions. No network touched."""
    out = []
    for d in load_config()["devices"]:
        out.append({"name": d.get("name"), "ssh_alias": d.get("ssh_alias"),
                    "actions": list(d.get("actions") or []),
                    "allow_notify": bool(d.get("allow_notify", False))})
    return out


def _device(name: str) -> dict | None:
    for d in load_config()["devices"]:
        if d.get("name") == name:
            return d
    return None


def _ssh_bin() -> str:
    return os.environ.get("LONGRUN_DEVICES_SSH") or "ssh"


def _run(alias: str, remote_cmd: str, timeout: int) -> dict:
    try:
        proc = subprocess.run(
            [_ssh_bin(), "-o", "BatchMode=yes", "-o",
             "ConnectTimeout=%d" % min(timeout, 15), alias, remote_cmd],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout after %ds" % timeout}
    except OSError as e:
        return {"ok": False, "error": "ssh failed to start: %s" % e}
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()
        return {"ok": False,
                "error": "unreachable or refused: %s" % (tail[-1] if tail else "exit %d" % proc.returncode)}
    return {"ok": True, "stdout": proc.stdout}


def run_action(name: str, action: str, payload: dict | None = None) -> dict:
    """Run one declared action on one device. Permission is checked FIRST."""
    if action not in _ACTIONS:
        return {"ok": False, "error": "unknown action: %s" % action}
    dev = _device(name)
    if dev is None:
        return {"ok": False, "error": "unknown device: %s" % name}
    allowed = list(dev.get("actions") or [])
    if action == "notify" and not dev.get("allow_notify", False):
        return {"ok": False, "error": "notify not allowed for %s (allow_notify off)" % name}
    if action not in allowed:
        return {"ok": False, "error": "action %s not declared for %s" % (action, name)}
    cfg = load_config()
    timeout = int(cfg.get("timeout_seconds") or _DEFAULT_TIMEOUT)
    alias = dev.get("ssh_alias") or name
    payload = payload or {}
    if action == "status":
        res = _run(alias, "echo ok && uptime", timeout)
        if not res["ok"]:
            return res
        lines = res["stdout"].strip().splitlines()
        return {"ok": True, "device": name, "action": action,
                "uptime": lines[-1].strip() if lines else ""}
    if action == "battery":
        res = _run(alias, "termux-battery-status", timeout)
        if not res["ok"]:
            return res
        try:
            data = json.loads(res["stdout"])
        except ValueError:
            return {"ok": False, "error": "battery reply was not JSON"}
        return {"ok": True, "device": name, "action": action,
                "percentage": data.get("percentage"),
                "status": data.get("status"), "plugged": data.get("plugged")}
    if action == "location":
        provider = str(payload.get("provider") or "network")
        res = _run(alias, "termux-location -p %s" % provider, timeout)
        if not res["ok"]:
            return res
        try:
            data = json.loads(res["stdout"])
        except ValueError:
            return {"ok": False, "error": "location reply was not JSON"}
        return {"ok": True, "device": name, "action": action,
                "latitude": data.get("latitude"),
                "longitude": data.get("longitude"),
                "accuracy": data.get("accuracy")}
    # notify (write, gated above)
    title = str(payload.get("title") or "Longrun")
    text = str(payload.get("text") or "")
    if not text:
        return {"ok": False, "error": "notify needs a text"}
    import shlex

    res = _run(alias, "termux-notification -t %s -c %s"
               % (shlex.quote(title), shlex.quote(text)), timeout)
    if not res["ok"]:
        return res
    return {"ok": True, "device": name, "action": action, "sent": True}
