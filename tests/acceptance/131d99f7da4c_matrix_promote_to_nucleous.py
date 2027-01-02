#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Deterministic Matrix -> Nucleous promotion, line-number diagnostics, mandatory test gate & check) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""131d99f7da4c — Deterministic Matrix -> Nucleous promotion, line-number diagnostics, mandatory test gate & checkbox-only policy."""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

checks = []


def check(name, passed):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name)


with tempfile.TemporaryDirectory() as tmp:
    os.environ["LONGRUN_MATRIX_SRC"] = os.path.join(tmp, "src", "Matrix")
    os.environ["LONGRUN_MATRIX_DOT"] = os.path.join(tmp, ".Matrix")
    os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
    try:
        from longrun.core import api_v02, matrix
        from longrun.tools import matrix_guard, registry, tools
        registry._external_tools = lambda: {}

        matrix_guard.ensure_layout(tmp)
        os.makedirs(os.path.join(tmp, "src", "longrun", "tools"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "src", "longrun", "plan"), exist_ok=True)

        # A: Line-number error reporting in try/catch for both syntax and runtime errors
        bad_tool = os.path.join(tmp, "src", "Matrix", "tools", "line_bug.py")
        with open(bad_tool, "w", encoding="utf-8") as f:
            f.write(
                "# line 1\n"
                "# line 2\n"
                "TOOL_SCHEMA = {'description': 'buggy'}\n"
                "def execute(args, run_id=None):\n"
                "    x = 1 / 0  # line 5 boom\n"
            )
        hl = matrix.hotload(tmp)
        rt_out = matrix.execute_tool("line_bug", {}, repo_root=tmp)
        os.remove(bad_tool)
        check("A runtime exception in Matrix tool reports exact line number (line 5) for debugging",
              not rt_out.get("ok")
              and rt_out.get("line") == 5
              and "line 5" in str(rt_out.get("error", "")))

        # Write a valid tool fast_calc.py
        calc_tool = os.path.join(tmp, "src", "Matrix", "tools", "fast_calc.py")
        with open(calc_tool, "w", encoding="utf-8") as f:
            f.write(
                'TOOL_SCHEMA = {"description": "Add two ints", "type": "object", '
                '"properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}\n'
                "def execute(args, run_id=None):\n"
                '    return {"ok": True, "stdout": str(int(args.get("a", 0)) + int(args.get("b", 0)))}\n'
            )
        matrix.hotload(tmp)

        # B: Even approvals.mode == "full" NEVER authorizes promote_to_nucleous without allow_matrix_promote checkbox
        orig_load = registry.load_config
        cfg_full_no_cb = json.loads(json.dumps(orig_load()))
        cfg_full_no_cb.setdefault("approvals", {})["mode"] = "full"
        cfg_full_no_cb["approvals"]["allow_matrix_promote"] = False
        registry.load_config = lambda reload=False: cfg_full_no_cb
        dec_no_cb, reason_no_cb = registry.classify("matrix", {"action": "promote_to_nucleous", "kind": "tool", "name": "fast_calc"})
        prom_denied = matrix.promote_to_nucleous("tool", "fast_calc", repo_root=tmp)
        check("B approvals.mode='full' still DENIES promote_to_nucleous when allow_matrix_promote checkbox is unchecked",
              dec_no_cb == "denied"
              and "allow_matrix_promote" in reason_no_cb
              and not prom_denied.get("ok")
              and "PROMOTE_DENIED" in str(prom_denied.get("error", "")))

        # C: Enable the dedicated checkbox; promoting an UNTESTED tool must be rejected (PROMOTE_UNVERIFIED)
        cfg_full_with_cb = json.loads(json.dumps(cfg_full_no_cb))
        cfg_full_with_cb["approvals"]["allow_matrix_promote"] = True
        registry.load_config = lambda reload=False: cfg_full_with_cb
        dec_with_cb, _ = registry.classify("matrix", {"action": "promote_to_nucleous", "kind": "tool", "name": "fast_calc"})
        prom_untested = matrix.promote_to_nucleous("tool", "fast_calc", repo_root=tmp)
        check("C even with checkbox enabled, promote_to_nucleous refuses untested Matrix code (PROMOTE_UNVERIFIED)",
              dec_with_cb == "auto"
              and not prom_untested.get("ok")
              and "PROMOTE_UNVERIFIED" in str(prom_untested.get("error", "")))

        # D: Run test in .Matrix/trash targeting tool:fast_calc -> green -> promote_to_nucleous moves to Nucleous & deletes from Matrix
        test_res = matrix.run_test(
            "test_fast_calc.py",
            code=(
                "from Matrix.tools import fast_calc\n"
                "r = fast_calc.execute({'a': 7, 'b': 5})\n"
                "assert r['ok'] and r['stdout'] == '12'\n"
            ),
            target="tool:fast_calc",
            repo_root=tmp,
        )
        prom_ok = matrix.promote_to_nucleous("tool", "fast_calc", repo_root=tmp)
        promoted_path = os.path.join(tmp, "src", "longrun", "tools", "promoted", "fast_calc.py")
        exec_promoted = matrix.execute_promoted_tool("fast_calc", {"a": 10, "b": 20}, repo_root=tmp)
        check("D after passing test, promote_to_nucleous auto-commits, moves tool to Nucleous, deletes from Matrix, and runs as Nucleous",
              test_res.get("ok") is True
              and prom_ok.get("ok") is True
              and prom_ok.get("deleted_from_matrix") is True
              and bool(prom_ok.get("pre_commit"))
              and not os.path.exists(calc_tool)
              and os.path.isfile(promoted_path)
              and exec_promoted.get("ok") is True
              and exec_promoted.get("stdout") == "30"
              and exec_promoted.get("origin") == "nucleous")

        # E: Promote a subpackage hook (src/Matrix/plan/hooks.py) -> moves to src/longrun/plan/matrix_promoted_hooks.py & deletes from Matrix
        plan_hook = os.path.join(tmp, "src", "Matrix", "plan", "hooks.py")
        with open(plan_hook, "w", encoding="utf-8") as f:
            f.write(
                "def score_candidate(text, base_score):\n"
                "    return round(min(1.0, float(base_score) + 0.11), 3)\n"
            )
        t_hook = matrix.run_test(
            "test_plan_hook.py",
            code=(
                "from Matrix.plan import hooks\n"
                "assert hooks.score_candidate('x', 0.5) == 0.61\n"
            ),
            target="hook:plan",
            repo_root=tmp,
        )
        prom_hook = matrix.promote_to_nucleous("hook", "plan", repo_root=tmp)
        hook_val = matrix.call_hook("plan", "score_candidate", "x", 0.5, default=0.5, repo_root=tmp)
        check("E promoting hook:plan moves it to Nucleous matrix_promoted_hooks.py, deletes from Matrix, and stays active",
              t_hook.get("ok") is True
              and prom_hook.get("ok") is True
              and not os.path.exists(plan_hook)
              and os.path.isfile(os.path.join(tmp, "src", "longrun", "plan", "matrix_promoted_hooks.py"))
              and hook_val == 0.61)

        registry.load_config = orig_load

        # F: WebUI Settings > Tools & approvals has #apMatrixPromote checkbox and api_v02 persists allow_matrix_promote
        html = _read_spa(REPO)
        with open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8") as f:
            api_src = f.read()
        check("F WebUI Tools & approvals renders #apMatrixPromote checkbox and api_v02 persists allow_matrix_promote",
              'id="apMatrixPromote"' in html
              and "allow_matrix_promote" in html
              and "allow_matrix_promote" in api_src)

        # G: The promotion is RECORDED in the checkout repo. The destination used
        # to be committed together with the deleted, gitignored Matrix source, so
        # every promoted file stayed untracked (git clean -fd would erase it).
        registry.load_config = lambda reload=False: cfg_full_with_cb
        subprocess.run(["git", "init", "-q", tmp], capture_output=True, timeout=30)
        subprocess.run(["git", "-C", tmp, "config", "user.email", "131d99f7da4c@longrun.local"],
                       capture_output=True, timeout=15)
        subprocess.run(["git", "-C", tmp, "config", "user.name", "131d99f7da4c"], capture_output=True, timeout=15)
        repo_probe = os.path.join(tmp, "src", "Matrix", "tools", "repo_probe.py")
        with open(repo_probe, "w", encoding="utf-8") as f:
            f.write(
                'TOOL_SCHEMA = {"description": "promotion record probe", "type": "object", '
                '"properties": {}}\n'
                "def execute(args, run_id=None, subtool=None):\n"
                '    return {"ok": True, "stdout": "probe"}\n'
            )
        matrix.hotload(tmp)
        matrix.run_test(
            "test_repo_probe.py",
            code="from Matrix.tools import repo_probe\nassert repo_probe.execute({})['ok']\n",
            target="tool:repo_probe",
            repo_root=tmp,
        )
        prom_rec = matrix.promote_to_nucleous("tool", "repo_probe", repo_root=tmp)
        tracked = subprocess.run(
            ["git", "-C", tmp, "ls-files", "--", "src/longrun/tools/promoted/repo_probe.py"],
            capture_output=True, text=True, timeout=15)
        glog = subprocess.run(["git", "-C", tmp, "log", "--oneline"],
                              capture_output=True, text=True, timeout=15)
        check("G promotion commits the promoted file in the checkout repo (dst only)",
              prom_rec.get("ok") is True
              and (prom_rec.get("nucleous_commit") or {}).get("committed") is True
              and bool(tracked.stdout.strip())
              and "promoted tool:repo_probe" in glog.stdout)

        # H: A copy that does not LOAD from the promoted path is refused and moved
        # back to Matrix - "imported fine in Matrix" is not "imports in Nucleous".
        bad_depth = os.path.join(tmp, "src", "Matrix", "tools", "bad_depth.py")
        with open(bad_depth, "w", encoding="utf-8") as f:
            f.write(
                "import os\n"
                'TOOL_SCHEMA = {"description": "loads only from Matrix", "type": "object", '
                '"properties": {}}\n'
                "def execute(args, run_id=None, subtool=None):\n"
                '    return {"ok": True}\n'
                'if os.path.sep + "promoted" + os.path.sep in os.path.abspath(__file__):\n'
                '    raise RuntimeError("cannot load from the promoted path")\n'
            )
        matrix.hotload(tmp)
        matrix.run_test(
            "test_bad_depth.py",
            code="from Matrix.tools import bad_depth\nassert bad_depth.execute({})['ok']\n",
            target="tool:bad_depth",
            repo_root=tmp,
        )
        prom_bad = matrix.promote_to_nucleous("tool", "bad_depth", repo_root=tmp)
        check("H a copy that cannot load from the promoted path is refused and moved back to Matrix",
              prom_bad.get("ok") is False
              and "PROMOTE_UNVERIFIED" in str(prom_bad.get("error", ""))
              and prom_bad.get("rolled_back") is True
              and os.path.isfile(bad_depth)
              and not os.path.exists(os.path.join(tmp, "src", "longrun", "tools", "promoted", "bad_depth.py")))
        registry.load_config = orig_load
    finally:
        os.environ.pop("LONGRUN_MATRIX_SRC", None)
        os.environ.pop("LONGRUN_MATRIX_DOT", None)
        os.environ.pop("LONGRUN_DATA_DIR", None)

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
