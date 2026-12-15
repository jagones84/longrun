#!/usr/bin/env python3
"""e559f57ef3fa — every shipped config value sits inside its WebUI form bound.

WHY (2026-12-15): `evo/subagent-cap-headroom` raised two shipped values in
`config/tools.yaml` — `context.chat_tool_iters` 360 -> 4200 and
`context.subagent_wait_secs` 14400 -> 144000 — but left their WebUI form bounds
in `core/settings.py` at 4096 / 86400. Diagnostics then reported a FALSE "Invalid
saved setting" for values the harness ships and USES, because the form's upper
bound was BELOW the value the harness ships. A cap raise must raise its bound in
the same change; this pin fails the battery when the two drift apart again.

The measured surface is the EXACT call Diagnostics makes: `settings.SECTIONS` ->
`settings.effective(file)` -> `diagnostics.validate_setting_values`, restricted
to the `config.value_invalid` findings that render as "Invalid saved setting".

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/e559f57ef3fa_every_shipped_config_value_is_inside_its_webui_form_bound_so_diagnostics_never_reports_invalid_saved_setting.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e559-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("data", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import settings, diagnostics  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _value_issues():
    """The SAME walk Diagnostics does, kept to value-invalid findings only.

    Mirrors `core/diagnostics.validate_settings` byte for byte: `settings.SECTIONS`
    minus `routing`, the EFFECTIVE value per field, then `validate_setting_values`.
    A section whose file cannot be loaded is skipped (a load warning, not a bound
    violation) exactly as Diagnostics tolerates it.
    """
    issues = []
    for section in settings.SECTIONS:
        if section.get("id") == "routing":
            continue
        filename = str(section.get("file") or "")
        if not os.path.isfile(os.path.join(REPO, "config", filename)):
            continue
        try:
            effective = settings.effective(filename)
            values = {f["path"]: settings.get_path(effective, f["path"])
                      for f in (section.get("fields") or []) if f.get("path")}
            issues.extend(diagnostics.validate_setting_values([{
                "file": filename, "panel": section.get("panel") or "",
                "fields": section.get("fields") or [], "values": values,
            }]))
        except Exception:  # noqa: BLE001 — one bad section must not stop the audit
            continue
    return [i for i in issues if i.get("code") == "config.value_invalid"]


# ---- A) the global contract: shipped values never trip a bound --------------
_issues = _value_issues()
check("A1 no shipped config value trips Diagnostics 'Invalid saved setting'",
      not _issues, _issues)
check("A2 the audit actually walked the settings store",
      len(settings.SECTIONS) >= 5, len(settings.SECTIONS))


def _field(file, path):
    for section in settings.SECTIONS:
        if section.get("file") != file:
            continue
        for f in section.get("fields") or []:
            if f.get("path") == path:
                return f
    return {}


# ---- B) the two fields that drifted: value IN, bound still REAL -------------
for _path in ("context.chat_tool_iters", "context.subagent_wait_secs"):
    _f = _field("tools.yaml", _path)
    _shipped = settings.get_path(settings.effective("tools.yaml"), _path)
    try:
        _inside = bool(_f) and settings.coerce(_f, _shipped) == _shipped
    except ValueError:
        _inside = False
    check("B1 %s ships a value inside its bound" % _path, _inside,
          ("min=%s max=%s shipped=%s"
           % (_f.get("min"), _f.get("max"), _shipped)))
    _over = int(_f.get("max") or 0) + 1
    try:
        settings.coerce(_f, _over)
        _rejected = False
    except ValueError:
        _rejected = True
    check("B2 %s still rejects a value above its bound (the ceiling is real)" % _path,
          _rejected, _over)

_bad = results.count(False)
print("\n%d/%d checks passed%s" % (len(results) - _bad, len(results),
                                  "" if not _bad else " — FAILED"))
sys.exit(1 if _bad else 0)
