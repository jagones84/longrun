"""Home tripwire — the battery's GENERIC guard against writing the LIVE data home.

Loaded by Python's `site` at interpreter start for every process the battery
spawns: `tests/battery.sh` `_isolated_py` puts this directory on `PYTHONPATH`
and sets `LONGRUN_HOME_TRIPWIRE=1`. It installs a `sys.addaudithook` that
REFUSES any write/rename/delete under the operator's REAL home root, so an
"isolated" test that reaches the live `~/.longrun` fails LOUDLY instead of
silently corrupting user data.

WHY a guard, not just a fixed env list (2026-12-19). The battery already sets
every `LONGRUN_*` store knob, and `_isolated_py` now points the HOME ROOT under
the throwaway dir too — but that list is hand-maintained. A NEW knob that derives
from the home root, or a code path that ignores the knobs, would leak again the
same way. This catches the LEAK ITSELF regardless of which knob is missing.

Protected root = `$LONGRUN_HOME_TRIPWIRE_ROOT` or the platform home
(`~/.longrun`). Reads are never blocked; only mutations. A clean battery run
never triggers it — it is a safety net, not part of normal execution.
"""
import os
import sys

if os.environ.get("LONGRUN_HOME_TRIPWIRE") == "1":
    _ROOT = os.path.realpath(os.path.abspath(
        os.environ.get("LONGRUN_HOME_TRIPWIRE_ROOT")
        or os.path.join(os.path.expanduser("~"), ".longrun")))
    _PREFIX = _ROOT + os.sep
    # The checkout this tripwire itself lives in. It is EXCLUDED from the guard
    # because an evolve worktree is created UNDER the live data home by design
    # (`~/.longrun/data/evo-worktrees/<hash>/<branch>`) — so every scratch path a
    # test makes inside its own worktree shares the protected prefix. Measured
    # 2026-12-31 (worktree battery, 233 phantom failures): `shutil.rmtree(TMP)`
    # inside such a worktree was blocked on its own temp tree.
    _SELF = os.path.realpath(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
    _SELF_PREFIX = _SELF + os.sep

    # Rename/delete/creating events that can damage the live home. `os.replace`
    # raises the `os.rename` event; `shutil.rmtree`/`copy*` raise their own.
    # NOTE: this is a bug net, not an adversarial sandbox — a cheap `abspath`
    # (no syscall) decides, so a symlink is not chased.
    _MUTATIONS = frozenset((
        "os.rename", "os.remove", "os.rmdir", "os.mkdir", "os.link",
        "os.symlink", "os.truncate", "os.chmod", "os.utime",
        "shutil.rmtree", "shutil.move", "shutil.copyfile", "shutil.copytree",
        "shutil.copymode", "shutil.copystat", "shutil.chown",
    ))
    _WRITE_FLAGS = (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
                    | os.O_APPEND)

    def _under_live_home(path):
        """True when `path` names the live home root or something under it.

        ABSOLUTE paths only. A RELATIVE path (a bare `entry.name`, or any
        `dir_fd=`-relative call — exactly what `shutil.rmtree` does internally)
        carries no anchor the audit hook can resolve: guessing the CWD turned the
        guard into the source of 233 false failures on 2026-12-31. The real leak
        this net exists for is always reached through an absolute store path.
        """
        if not isinstance(path, (str, bytes, os.PathLike)):
            return False
        try:
            raw = os.fspath(path)
        except (TypeError, ValueError):
            return False
        if not os.path.isabs(raw):
            return False
        try:
            p = os.path.abspath(raw)
        except (TypeError, ValueError):
            return False
        if p == _SELF or p.startswith(_SELF_PREFIX):
            return False
        return p == _ROOT or p.startswith(_PREFIX)

    def _block(reason, path):
        raise RuntimeError(
            "home-tripwire: %s the LIVE data home is blocked (%r). A test must "
            "write under its OWN throwaway LONGRUN_* dirs, never the operator's "
            "~/.longrun. See tests/battery.sh _isolated_py."
            % (reason, os.fspath(path)))

    def _hook(event, args):
        if event == "open":
            path = args[0]
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) \
                or (isinstance(flags, int) and bool(flags & _WRITE_FLAGS))
            if writing and _under_live_home(path):
                _block("writing", path)
        elif event in _MUTATIONS:
            for a in args:
                if _under_live_home(a):
                    _block(event, a)

    sys.addaudithook(_hook)
