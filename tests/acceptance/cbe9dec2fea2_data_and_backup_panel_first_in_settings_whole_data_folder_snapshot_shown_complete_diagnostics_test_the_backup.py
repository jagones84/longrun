#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (data and backup panel first in settings, whole data folder snapshot shown complete, diagnostics) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""cbe9dec2fea2 — data and backup panel first in settings, whole data folder snapshot shown complete, diagnostics test the backup

WHY: operator, 2026-12-13: "data & backup shall be the name of the panel and
shall be put in first positions… and shall show the latest backup if correctly
done (also diag tool shall analyze that part of the code and test)… shall
backup the whole data folder so whatever file inside is dynamically saved and
shown in data panel". The panel is now Data & Backup, second in the menu
(right behind Diagnostics — its own earlier "mettilo on top"); the snapshot
is the WHOLE data folder (only the rebuildable codebase index is excluded),
the panel shows the last snapshot WITH its top-level contents and a
complete/incomplete verdict, and Diagnostics carries a backup check
(location, freshness, completeness, timer).

Static pins + a live self-check: no browser, server or network.
Run: python3 tests/acceptance/cbe9dec2fea2_data_and_backup_panel_first_in_settings_whole_data_folder_snapshot_shown_complete_diagnostics_test_the_backup.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))


def _read_spa(_root):
    with io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


spa = _read_spa(REPO)
paths_src = io.open(os.path.join(REPO, "src/longrun/util/paths.py"), encoding="utf-8").read()
diag_src = io.open(os.path.join(REPO, "src/longrun/core/diagnostics.py"), encoding="utf-8").read()

# (a) panel identity + front position.
check("A1 the panel is Data & Backup, second after Diagnostics",
      '["data", "Data & Backup"]' in spa
      and spa.index('["data", "Data & Backup"]') > spa.index('["diagnostics", "Diagnostics"]')
      and spa.index('["data", "Data & Backup"]') < spa.index('["appearance", "Appearance"]')
      and "<h2>Data &amp; Backup</h2>" in spa)
# (b) the panel shows the latest snapshot correctly done: size, age, inside.
check("B1 the panel reads the snapshot truth from /api/home",
      "backup_entries" in spa
      and "complete (data + config)" in spa
      and "incomplete" in spa
      and '"backup_entries": backup_entries()' in paths_src)
# (c) whole folder dynamic: the script tars data/ as a dir, no closed list.
_script = os.path.expanduser("~/.config/longrun/backup-data-15min.sh")
_script_txt = io.open(_script, encoding="utf-8").read() if os.path.exists(_script) else ""
check("C1 the snapshot tars the whole data folder, only codebase out",
      "--exclude=data/codebase" in _script_txt
      and "data config/config.json" in _script_txt
      and 'ITEMS="data/sessions' not in _script_txt)
# (d) diagnostics test the backup, live against the real snapshot.
from longrun.core import diagnostics  # noqa: E402
_from = [i["code"] for i in diagnostics.backup_issues()]
check("D1 the backup check exists and is registered",
      "def backup_issues()" in diag_src
      and '("backup", backup_issues)' in diag_src
      and '"data",' in diag_src)
check("D2 the live snapshot passes the backup check today",
      not any(c.startswith("backup.") for c in _from)
      and not any(c in ("backup.incomplete", "backup.stale", "backup.none") for c in _from),
      detail=_from)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
