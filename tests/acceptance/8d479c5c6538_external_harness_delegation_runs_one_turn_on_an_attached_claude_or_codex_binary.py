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

# A fake `kind: harness` provider catalogue (the provider IS the switch now):
# providers.py reads LONGRUN_PROVIDERS once at import, so point it at a temp
# catalogue naming the fake binaries created below.
_fake_bin = os.path.join(_tmp, "fakeharness")
_fakejson_bin = os.path.join(_tmp, "fakejsonharness")
_providers_path = os.path.join(_tmp, "providers.yaml")
with open(_providers_path, "w", encoding="utf-8") as _f:
    _f.write("providers:\n"
             "  - id: fake-harness\n    name: Fake Harness\n    kind: harness\n"
             "    harness: %s\n    models: []\n"
             "  - id: fake-json\n    name: Fake JSON Harness\n    kind: harness\n"
             "    harness: %s\n    models: []\n"
             "  - id: missing-harness\n    name: Missing Harness\n    kind: harness\n"
             "    harness: /no/such/extharness-binary\n    models: []\n"
             % (_fake_bin, _fakejson_bin))
os.environ["LONGRUN_PROVIDERS"] = _providers_path
os.environ["LONGRUN_PROVIDERS_LOCAL"] = os.path.join(_tmp, "providers.local.yaml")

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

fakejson = os.path.join(_tmp, "fakejsonharness")
with open(fakejson, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        #!/usr/bin/env python3
        import json, sys
        data = sys.stdin.read()
        print(json.dumps({"result": "JSON-ECHO:" + data.strip() + "|ARGV:" + " ".join(sys.argv[1:]), "session_id": "sid-42"}))
        sys.exit(0)
        '''))
os.chmod(fakejson, 0o755)

cfg_path = os.path.join(_tmp, "harness.yaml")
with open(cfg_path, "w", encoding="utf-8") as f:
    f.write(textwrap.dedent('''\
        run_timeout_s: 20
        max_output_chars: 100000
        drivers:
          fake:
            match: [fakeharness]
            argv: ["--quiet"]
            prompt_via: stdin
            resume_flag: "--resume"
          fakejson:
            match: [fakejsonharness]
            argv: []
            prompt_via: stdin
            resume_flag: "--resume"
            session_id_key: "session_id"
            reply_key: "result"
          boom:
            match: [failharness]
            argv: []
            prompt_via: stdin
        '''))
os.environ["LONGRUN_EXTHARNESS_CFG"] = cfg_path

# ---- A: config + driver table ----------------------------------------------
c = ex.cfg()
check("A1 there is no `delegate` switch any more", "delegate" not in c, sorted(c.keys()))
check("A2 the driver table is read in file order",
      [d["name"] for d in ex.drivers(c)] == ["fake", "fakejson", "boom"], ex.drivers(c))

os.environ["LONGRUN_EXTHARNESS_DELEGATE"] = "0"
check("A3 the old env switch is inert", "delegate" not in ex.cfg(), sorted(ex.cfg().keys()))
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

_built_r, _why_r = ex.build_command(fake, "x", resume="prev-9", c=c)
check("C4 a resume id is inserted with the driver's resume_flag",
      _built_r and "--resume" in _built_r["argv"] and "prev-9" in _built_r["argv"], _built_r)

# ---- D: there is no OFF gate (the provider pick IS the switch) --------------
check("D1 a stale `delegate: false` override no longer skips a turn",
      ex.run_turn(fake, "x", c=ex.cfg({"delegate": False})).get("ok") is True,
      ex.run_turn(fake, "x", c=ex.cfg({"delegate": False})))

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
check("F1 no model named -> not applicable (None)", ex.delegate_turn({}, "x") is None)
check("F2 the old session harness_path field is ignored (no model -> None)",
      ex.delegate_turn({"harness_path": fake}, "x") is None)
check("F2b a non-harness model -> not applicable (None)",
      ex.delegate_turn({}, "x", model="openai:gpt-5") is None)
seam = ex.delegate_turn({"workspace": _tmp}, "ping", model="fake-harness")
check("F3 a kind:harness provider model -> the external harness owns the turn",
      seam is not None and seam.get("ok") is True and seam.get("provider") == "fake-harness"
      and "EXT-ECHO:ping" in seam.get("stdout", ""), seam)
seam2 = ex.delegate_turn({"workspace": _tmp, "harness_session": "prev-9"}, "again", model="fake-json")
check("F4 the harness session id is read back and the resume id was passed",
      seam2 is not None and seam2.get("ok") is True and seam2.get("harness_session") == "sid-42"
      and "--resume prev-9" in seam2.get("stdout", "")
      and "JSON-ECHO:again" in seam2.get("stdout", ""), seam2)

# Operator order 2026-12-26 ("Fallisca no fallback"): a selected-but-broken
# harness (binary not installed / not on PATH) must FAIL the turn at the seam —
# a dict, never `None` (which would silently drop to the in-process LLM loop).
_miss = ex.delegate_turn({}, "x", model="missing-harness")
check("F5 a harness provider whose binary is MISSING -> a FAILED dict, never None (no fallback)",
      isinstance(_miss, dict) and _miss.get("ok") is False
      and "not installed" in str(_miss.get("error", "")), _miss)

# ---- G: the slice is wired where the CLI / API / chat reach it ---------------
from longrun.core import forge

check("G1 forge ROUTES carries no harness endpoint", "api_sessions_harness_run" not in getattr(forge, "ROUTES", {})
      and "api_sessions_harness" not in getattr(forge, "ROUTES", {}))
check("G2 forge has no harness-path command", not hasattr(forge, "cmd_harness_path"))

import inspect
from longrun.agent import agent as _agent
check("G3 chat_once delegates through external.delegate_turn",
      "delegate_turn" in inspect.getsource(_agent.chat_once))

from longrun.core import configfiles
check("G4 the Config-files panel knows harness.yaml",
      "harness.yaml" in getattr(configfiles, "OVERLAY_RULES", {}))

src = open(os.path.join(REPO, "src/longrun/core/httpapi.py"), encoding="utf-8").read()
check("G5 the HTTP API serves no /harness/run route", "/harness/run" not in src)

# The no-fallback contract lives in the chat seam: the delegated branch must
# RETURN before control reaches the in-process LLM path, and a failure must
# name itself ("failed:") instead of pretending the harness "ran quietly".
_agentsrc = open(os.path.join(REPO, "src/longrun/agent/agent.py"), encoding="utf-8").read()
# Scope to the delegated block: from `if _delegated is not None:` up to the LLM
# path's own tool-context assembler (there is an EARLIER same-named line in
# another function, so a bare `.index` would compare the wrong occurrence).
_blk = _agentsrc[_agentsrc.index("if _delegated is not None:"):]
_llm = _blk.index("tool_ctx = _server().chat_tool_context()")
check("G6 the delegated branch RETURNS before the in-process LLM path (no silent fallback)",
      "return _dtext" in _blk[:_llm],
      "no return before the LLM path in the delegated block" if "return _dtext" not in _blk[:_llm] else "")
check("G7 a failed harness leads its message with 'failed:' (reason stated clearly)",
      "external harness %s failed: %s" in _agentsrc)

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
check("H4 the shipped config carries no delegate switch",
      "delegate" not in shipped, sorted(shipped.keys()))
check("H5 the shipped drivers declare their resume shapes",
      cl.get("resume_flag") == "--resume" and cl.get("session_id_key") == "session_id"
      and cl.get("reply_key") == "result"
      and cx.get("resume_subcommand") == "resume" and cx.get("session_id_key") == "session_id", (cl, cx))
_prov = open(os.path.join(REPO, "config", "providers.yaml"), encoding="utf-8").read()
check("H6 the shipped providers.yaml offers kind:harness entries",
      "kind: harness" in _prov and "harness: claude" in _prov and "harness: codex" in _prov, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
