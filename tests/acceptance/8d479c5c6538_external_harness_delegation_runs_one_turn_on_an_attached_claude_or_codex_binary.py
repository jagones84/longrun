#!/usr/bin/env python3
"""8d479c5c6538 — external harness delegation runs one turn on an attached claude or codex binary

WHY: HARNESS_PATH.md deferred #1 (execute a turn ON an external harness) shipped
with no pin: a later refactor could break driver resolution, the argv build, the
OFF gate, the stdin/stdout round-trip, or the chat seam, and nothing would go
red. The test uses a FAKE harness (a temp binary), so it needs no real auth and
spends no external quota — the live Claude Code / Codex login is an operator
concern, never a battery dependency.

Run: python3 tests/acceptance/8d479c5c6538_external_harness_delegation_runs_one_turn_on_an_attached_claude_or_codex_binary.py
"""
import os
import sys
import tempfile
import textwrap

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-extharness-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.harness.execution import external as ex

# ---- fixtures: a fake harness that echoes its stdin + argv, and one that dies ---
fake = os.path.join(_tmp, "fakeharness")
with open(fake, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        #!/usr/bin/env python3
        import sys
        data = sys.stdin.read()
        sys.stdout.write("EXT-ECHO:" + data.strip() + "|ARGV:" + " ".join(sys.argv[1:]) + "\\n")
        sys.exit(0)
        '''))
os.chmod(fake, 0o755)

boom = os.path.join(_tmp, "failharness")
with open(boom, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        #!/usr/bin/env python3
        import sys
        sys.stderr.write("boom\\n")
        sys.exit(3)
        '''))
os.chmod(boom, 0o755)

cfg_path = os.path.join(_tmp, "harness.yaml")
with open(cfg_path, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        delegate: true
        run_timeout_s: 20
        max_output_chars: 100000
        drivers:
          fake:
            match: [fakeharness]
            argv: ["--quiet"]
            prompt_via: stdin
          boom:
            match: [failharness]
            argv: []
            prompt_via: stdin
        '''))
os.environ["LONGRUN_EXTHARNESS_CFG"] = cfg_path

# ---- A: config + driver table ----------------------------------------------
c = ex.cfg()
check("A1 file `delegate: true` is honoured", c.get("delegate") is True, c.get("delegate"))
check("A2 the driver table is read in file order",
      [d["name"] for d in ex.drivers(c)] == ["fake", "boom"], ex.drivers(c))

os.environ["LONGRUN_EXTHARNESS_DELEGATE"] = "0"
check("A3 the env override wins over the file", ex.cfg().get("delegate") is False, ex.cfg().get("delegate"))
del os.environ["LONGRUN_EXTHARNESS_DELEGATE"]

# ---- B: driver_for resolves by basename ------------------------------------
name, drv = ex.driver_for(fake, c)
check("B1 a known basename resolves to its driver", name == "fake" and bool(drv), (name, drv))
check("B2 an unknown basename resolves to nothing", ex.driver_for("/no/such/thing", c) == ("", {}))
check("B3 matching is case-insensitive on the basename", ex.driver_for("/x/FAKEHARNESS", c)[0] == "fake")

# ---- C: build_command is pure and refuses the unknown -----------------------
built, why = ex.build_command(fake, "hello world", c=c)
check("C1 a known harness builds argv (name + fixed flags)", built and built["argv"][0] == fake and "--quiet" in built["argv"], built)
check("C2 the prompt travels on stdin", built and built["stdin"] == "hello world", built)
check("C3 an unknown harness is refused with a reason, nothing spawned",
      ex.build_command("/no/such/tool", "x", c=c)[0] is None
      and "no driver" in ex.build_command("/no/such/tool", "x", c=c)[1], ex.build_command("/no/such/tool", "x", c=c))

# ---- D: the OFF gate --------------------------------------------------------
_off = ex.cfg({"delegate": False})
check("D1 delegation off is skipped, not executed", ex.run_turn(fake, "x", c=_off).get("skipped") is True,
      ex.run_turn(fake, "x", c=_off))

# ---- E: the real spawn (fake binary, no tokens) -----------------------------
seen = []
res = ex.run_turn(fake, "hello world", c=c, on_delta=lambda t: seen.append(t))
check("E1 a good turn reports ok + exit 0", res.get("ok") is True and res.get("exit_code") == 0, res)
check("E2 stdout carries the reply AND the fixed argv reached the child",
      "EXT-ECHO:hello world" in res.get("stdout", "") and "ARGV:--quiet" in res.get("stdout", ""), res.get("stdout"))
check("E3 the reply is streamed to on_delta", "".join(seen).count("EXT-ECHO:hello world") == 1, seen)

bad = ex.run_turn(boom, "x", c=c)
check("E4 a failing harness is an honest dict, never a raise",
      bad.get("ok") is False and bad.get("exit_code") == 3 and "boom" in bad.get("stderr", ""), bad)

missing = ex.run_turn("/no/such/harness", "x", c=c)
check("E5 a missing harness is an honest dict, never a raise",
      missing.get("ok") is False and "not found" in missing.get("error", ""), missing)

# ---- F: the chat seam delegate_turn -----------------------------------------
check("F1 no harness attached -> not applicable (None)", ex.delegate_turn({}, "x") is None)
os.environ["LONGRUN_EXTHARNESS_DELEGATE"] = "0"
check("F2 harness attached but delegation off -> None",
      ex.delegate_turn({"harness_path": fake}, "x") is None)
del os.environ["LONGRUN_EXTHARNESS_DELEGATE"]
seam = ex.delegate_turn({"harness_path": fake, "workspace": _tmp}, "ping")
check("F3 harness attached + on -> the external harness owns the turn",
      seam is not None and seam.get("ok") is True and seam.get("harness_path") == fake, seam)

# ---- G: the slice is wired where the CLI / API / chat reach it ---------------
from longrun.core import forge

check("G1 forge ROUTES carries the run endpoint", "api_sessions_harness_run" in getattr(forge, "ROUTES", {}))
check("G2 forge has the harness-path command", hasattr(forge, "cmd_harness_path"))

import inspect
from longrun.agent import agent as _agent
check("G3 chat_once delegates through external.delegate_turn",
      "delegate_turn" in inspect.getsource(_agent.chat_once))

from longrun.core import configfiles
check("G4 the Config-files panel knows harness.yaml",
      "harness.yaml" in getattr(configfiles, "OVERLAY_RULES", {}))

src = open(os.path.join(REPO, "src/longrun/core/httpapi.py"), encoding="utf-8").read()
check("G5 the HTTP API serves /harness/run", "/harness/run" in src)

# ---- H: the SHIPPED config carries the real drivers --------------------------
os.environ.pop("LONGRUN_EXTHARNESS_CFG", None)     # read the repo file now
shipped = ex.load_config()
names = list((shipped.get("drivers") or {}).keys())
check("H1 the shipped config names the claude and codex drivers",
      "claude" in names and "codex" in names, names)
cl = (shipped.get("drivers") or {}).get("claude", {})
check("H2 the claude driver runs `-p` unattended with a permission guard",
      "-p" in (cl.get("argv") or []) and "--permission-prompts" in (cl.get("argv") or []), cl)
cx = (shipped.get("drivers") or {}).get("codex", {})
check("H3 the codex driver runs `exec` with the never-approve policy",
      "exec" in (cx.get("argv") or []) and any("approval_policy" in str(a) for a in (cx.get("argv") or [])), cx)
check("H4 the shipped config ships delegation OFF",
      shipped.get("delegate") is False, shipped.get("delegate"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
