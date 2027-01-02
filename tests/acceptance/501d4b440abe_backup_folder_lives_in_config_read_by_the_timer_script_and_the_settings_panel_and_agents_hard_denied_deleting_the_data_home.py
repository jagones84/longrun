#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (backup folder lives in config read by the timer script and the Settings panel, and agents hard-d) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""501d4b440abe — backup folder lives in config read by the timer script and the Settings panel, and agents hard-denied deleting the data home

WHY: operator, 2026-12-13 (data loss): "i dati vanno bakuppati in un afodler
specifica ongi 15 minuti sovrascritti nel backup in folder specificata nei
config (e wbui sycned)" + "dobbiao ocapire chi ha cancellato quella directory
e come ci si protegge". Three locks on the 2026-12-13 incident (home recreated
empty, no copy after 2026-10-23):
 (a) the backup folder is one config key (`backup_dir`) the Settings panel
     writes and the 15-min script reads — panel and cron can never disagree,
     and the API refuses it inside the data home (a wipe would take it);
 (b) agent shell/python may never delete the data home — `_CRITICAL_DENY`
     carries the `rm`/`rmtree` spellings (reads stay open via fs.* tools);
 (c) the panel shows the folder, the file and the last snapshot.

Static pins + a live regex self-check: no browser, server or network.
Run: python3 tests/acceptance/501d4b440abe_backup_folder_lives_in_config_read_by_the_timer_script_and_the_settings_panel_and_agents_hard_denied_deleting_the_data_home.py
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
api_src = io.open(os.path.join(REPO, "src/longrun/core/api_v02.py"), encoding="utf-8").read()
reg_src = io.open(os.path.join(REPO, "src/longrun/tools/registry.py"), encoding="utf-8").read()

# (a) one config key: server reads/writes it, the panel shows and saves it.
check("A1 paths.backup_dir reads the config key with the ~/backups default",
      'read_config().get("backup_dir")' in paths_src
      and '"backups"' in paths_src and "longrun-15min-latest.tar.gz" in paths_src)
check("A2 the API refuses the backup folder inside the data home / checkout",
      '"/api/home/backup"' in api_src
      and '_inside(_t, _bp.DATA_DIR)' in api_src
      and 'cannot live inside the data home' in api_src
      and '_cfg["backup_dir"] = _t' in api_src)
check("A3 the Settings panel shows + saves the folder (same key)",
      'id="backupPath"' in spa and 'data-call="homeBackup"' in spa
      and 'api("POST", "/api/home/backup"' in spa
      and '["backup folder", h.backup_dir]' in spa
      and '["backup file", h.backup_file]' in spa
      and "homeBackup," in spa)
check("A4 home_status carries the last-snapshot truth",
      '"backup_dir": backup_dir()' in paths_src
      and '"backup_last": backup_last' in paths_src)

# (b) the deny, live against the shipped patterns — every data-home spelling
# hits, every legit neighbour does not.
from longrun.tools.registry import _CRITICAL_DENY  # noqa: E402
_hits = ["rm -rf ~/.longrun", "rm -rf /home/jagones/.longrun/data",
         'rm -rf "$HOME/.longrun"', "shutil.rmtree('/home/jagones/.longrun')",
         'rmtree("~/.longrun/data")',
         "shutil.rmtree(os.path.expanduser('~/.longrun'))"]
_misses = ["rm -rf build", "rm -rf ~/.longrun.bak", "rm -rf /tmp/x",
           "rm notes.txt", "rmtree('/tmp/x')", "rmtree('/home/jagones/.longrun.bak')"]
check("B1 every data-home deletion spelling is hard-denied",
      all(any(re.search(p, s) for p in _CRITICAL_DENY) for s in _hits))
check("B2 legit neighbours stay open (no .longrun.bak, no scratch rm)",
      not any(any(re.search(p, s) for p in _CRITICAL_DENY) for s in _misses))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
