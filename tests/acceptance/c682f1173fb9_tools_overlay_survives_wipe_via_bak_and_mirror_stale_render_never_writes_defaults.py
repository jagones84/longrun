#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (tools overlay survives wipe via bak and mirror, stale render never writes defaults) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""c682f1173fb9 — tools overlay survives wipe via bak and mirror, stale render never writes defaults

WHY: 2026-12-13 the data home was recreated empty (cause unknown) and every
operator-approved checkbox silently became the shipped default after a code
change + restart — the overlay had ONE copy and no heal, and a stale WebUI
render could write DOM defaults back over the overlay. This pin proves:
(1) save keeps `<overlay>.bak` + mirror in the bootstrap config dir;
(2) a wiped live file heals from `.bak` (and from the mirror when the whole
    data home is gone) instead of silently serving shipped defaults;
(3) diagnostics reports a healed/absent overlay LOUDLY;
(4) the approvals autosave only fires after a real policy payload rendered;
(5) APPROVAL_DEFAULTS covers every switch the panel owns.

Run: python3 tests/acceptance/c682f1173fb9_tools_overlay_survives_wipe_via_bak_and_mirror_stale_render_never_writes_defaults.py
"""
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


tmp = tempfile.mkdtemp(prefix="overlay-pin-")
try:
    os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
    os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "config")
    os.makedirs(os.environ["LONGRUN_DATA_DIR"])
    # Point the registry at the temp data dir BEFORE first import.
    import longrun.tools.registry as reg
    reg.OVERLAY_YAML = os.path.join(os.environ["LONGRUN_DATA_DIR"], "tools.overlay.yaml")
    reg.OVERLAY_JSON = reg.OVERLAY_YAML.replace(".yaml", ".json")
    # config_dir() honours LONGRUN_CONFIG_DIR — confirm it resolves to tmp.
    from longrun.util import paths
    check("config dir is the temp dir", os.path.abspath(paths.config_dir()) == os.path.abspath(os.environ["LONGRUN_CONFIG_DIR"]), paths.config_dir())

    # (1) write an approved overlay twice -> .bak + mirror exist
    cfg = reg._merged(reg._load_raw()[0], {})
    cfg["approvals"]["allow_nucleous_write"] = True
    cfg["approvals"]["matrix_enabled"] = False
    reg.save_config(cfg)
    check("live overlay written", os.path.isfile(reg.OVERLAY_YAML))
    mirror = os.path.join(paths.config_dir(), "tools.overlay.yaml.bak")
    check("mirror written next to bootstrap config", os.path.isfile(mirror), mirror)
    # second save so a near `.bak` exists
    cfg["approvals"]["mode"] = "full"
    reg.save_config(cfg)
    check("near .bak written", os.path.isfile(reg.OVERLAY_YAML + ".bak"), reg.OVERLAY_YAML + ".bak")
    want = reg.load_config(reload=True)["approvals"]
    check("approved values live before wipe",
          want.get("allow_nucleous_write") is True and want.get("matrix_enabled") is False and want.get("mode") == "full", want)

    # (2a) partial loss: live gone, .bak survives -> heal (to the PREVIOUS version)
    os.remove(reg.OVERLAY_YAML)
    got = reg._load_overlay()
    check("wiped overlay heals from .bak", got.get("approvals", {}).get("allow_nucleous_write") is True, got)
    check("heal is reported", reg.overlay_status() == "restored", reg.overlay_status())

    # (2b) whole-home loss: live + .bak gone, mirror survives -> heal from mirror
    os.remove(reg.OVERLAY_YAML)
    os.remove(reg.OVERLAY_YAML + ".bak")
    reg._OVERLAY_RESTORED_AT = ""
    got = reg._load_overlay()
    check("whole-home wipe heals from mirror", got.get("approvals", {}).get("mode") == "full", got)
    check("mirror heal is reported", reg.overlay_status() == "restored", reg.overlay_status())
    check("near .bak re-seeded after mirror heal", os.path.isfile(reg.OVERLAY_YAML + ".bak"))

    # (2c) corrupt live file heals too (write garbage over live)
    with open(reg.OVERLAY_YAML, "w", encoding="utf-8") as f:
        f.write("approvals: [unclosed\n  oops: {\n")
    reg._OVERLAY_RESTORED_AT = ""
    got = reg._load_overlay()
    check("corrupt overlay heals from .bak", got.get("approvals", {}).get("mode") == "full", got)

    # (2d) fresh install: no overlay, no bak, no mirror -> absent (not an error)
    reg._OVERLAY_RESTORED_AT = ""
    for p in (reg.OVERLAY_YAML, reg.OVERLAY_YAML + ".bak", mirror):
        if os.path.isfile(p):
            os.remove(p)
    check("fresh install reads absent", reg.overlay_status() == "absent", reg.overlay_status())
    check("fresh install loads shipped defaults", isinstance(reg._load_overlay(), dict))

    # (3) diagnostics: healed state is LOUD, absent on lived-in home is LOUD
    from longrun.core import diagnostics
    os.makedirs(os.path.join(os.environ["LONGRUN_DATA_DIR"], "sessions"), exist_ok=True)
    codes = [i.get("code") for i in diagnostics.overlay_issues()]
    check("absent overlay on lived-in home warns", "overlay.absent" in codes, codes)
    reg._OVERLAY_RESTORED_AT = "2026-12-13 17:30:00"
    with open(reg.OVERLAY_YAML, "w", encoding="utf-8") as f:
        f.write("approvals:\n  mode: full\n")
    codes = [i.get("code") for i in diagnostics.overlay_issues()]
    check("healed overlay warns in diagnostics", "overlay.healed" in codes, codes)

    # (4) webui: autosave gated on a real policy payload
    js = open(os.path.join(REPO, "webui", "assets", "app", "16-tools-panels.js"), encoding="utf-8").read()
    check("autosave gated on _policyLoaded", "_policyLoaded" in js and "if (!el._policyLoaded)" in js)
    check("render arms the gate only with a real policy",
          "el._policyLoaded = Boolean(d && d.policy" in js)

    # (5) defaults cover every panel switch
    from longrun.core import settings
    keys = {"mode", "timeout_secs", "outside_workspace", "allow_nucleous_write",
            "allow_matrix_promote", "auto_implement_documents", "matrix_enabled"}
    check("APPROVAL_DEFAULTS covers all panel switches", keys <= set(settings.APPROVAL_DEFAULTS), settings.APPROVAL_DEFAULTS)
    check("matrix_enabled default matches the gate", settings.APPROVAL_DEFAULTS["matrix_enabled"] is True)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
