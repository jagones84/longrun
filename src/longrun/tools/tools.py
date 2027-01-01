#!/usr/bin/env python3
"""Longrun tool implementations (shell, fs.read, fs.write, git, http, web, browser).

Each `execute(tool, args, run_id)` returns a normalised dict:
    {tool, ok, backend, sandboxed, exit_code, stdout, stderr, duration_ms, ...}

Policy (allowlist / approval) is enforced by the caller (server.py) via
registry.classify(); `execute` normally only *runs* an already-permitted action.
It DOES re-assert the hard deny (`registry.deny_hit`) on every call, because it
is also reachable directly: a self-evolved Matrix tool runs each of its steps
through `execute`, so a step naming a hard-denied action (e.g. `shell.exec` on
`LONGRUN_TOKEN`) would otherwise slip past the gate its own docstring promises
to respect. The hard deny is the ONE boundary `approvals.mode=full` never lifts.
"""

import difflib
import ipaddress
import json
import os
import re
import shlex
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from longrun.util import osutil
from longrun.util import paths as _paths
from longrun.util import provenance
from longrun.tools import registry
from longrun.tools import sandbox
from longrun.model import context_limits as ctx_limits
from longrun.util.fswrite import path_under, write_text

REPO = registry.REPO

from longrun.util import delivery as _delivery

# Single truth lives in `util.delivery` (one engine for the message-box,
# `sessions.*` and `agentcall.*`); these names stay so existing readers and
# pins keep working against the SAME objects, never a copy.
_SESSION_SENDS = _delivery.SENDS
_SESSION_SENDS_LOCK = _delivery.LOCK
_SESSION_SENDS_KEEP = _delivery.SENDS_KEEP

# I-3: `sessions.send` idempotency. A retried send (same sender, same target,
# same `idempotency_key`) returns the ORIGINAL message_id with `idempotent: true`
# instead of delivering the text a second time. The map is per sender, on disk
# so a restart does not resurrect the double delivery, bounded by _IDEM_KEEP and
# _IDEM_TTL. `checkpoints.create(idempotency_key=...)` is the same contract.
_IDEM_KEEP = _delivery.IDEM_KEEP
_IDEM_TTL = _delivery.IDEM_TTL


#: A brief a delegation cites: a scratch `.md` path or a "brief at <path>" phrase.
#: Measured 2026-12-29 (A10, J45.1): A25's message said "Read the full brief at
#: .longrun/scratch/J45.1-fanout-hint-brief.md" and NO such file existed anywhere
#: (the scratch is gitignored, so a brief written in one checkout never travels to
#: a linked worktree). The engineer had to rebuild the spec from the short version.
_BRIEF_PATH_RE = re.compile(r'(?:[\w.~/-]*/)?\.longrun/scratch/[\w.\-/]+\.md')
_BRIEF_AT_RE = re.compile(r'brief\s+(?:at|in)\s+[`\'\"]?([^\s`\'\"]+\.[A-Za-z0-9]{1,6})', re.I)


def _missing_brief_paths(text, workspace=None):
    """Cited brief paths in `text` that do NOT resolve on disk (bounded).

    Only paths for which the phrase claims the file ALREADY holds the brief
    (a `.longrun/scratch/*.md` citation or "brief at <path>") are checked — a
    message may legitimately name a file the peer is asked to CREATE.
    """
    import os as _os
    s = str(text or "")
    if not s:
        return []
    cands = set(m.group(0) for m in _BRIEF_PATH_RE.finditer(s))
    for m in _BRIEF_AT_RE.finditer(s):
        cands.add(m.group(1))
    if not cands:
        return []
    roots = [workspace or "", _os.getcwd()]
    try:
        roots.append(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.dirname(__file__)))))
    except Exception:  # noqa: BLE001 — a path probe must never break a send
        pass
    missing = []
    for c in sorted(cands):
        p = c.strip().strip("`'").rstrip('.,;:)' )
        if not p or "*" in p:
            continue
        if any(_os.path.exists(_os.path.join(r, p)) for r in roots if r):
            continue
        if _os.path.exists(p):
            continue
        missing.append(p)
    return missing


def _idem_path(sender):
    return _delivery.idem_path(sender)


def _idem_read(sender):
    return _delivery.idem_read(sender)


def _idem_lookup(sender, key, target):
    """The original message_id for (sender, key, target), or "" when none is live."""
    return _delivery.idem_lookup(sender, key, target)


def _idem_store(sender, key, target, message_id):
    """Remember `key -> message_id` for this sender (TTL-pruned, bounded, atomic)."""
    return _delivery.idem_store(sender, key, target, message_id)


def _truncate(s, n):
    if not isinstance(s, str):
        s = str(s)
    return s if len(s) <= n else s[:n] + "\n…[truncated %d chars]" % (len(s) - n)


def _host_allowed(url, allow_hosts):
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False, "unparseable url"
    if host in allow_hosts:
        return True, host
    for entry in allow_hosts:
        try:  # support CIDR entries like 10.0.0.0/8
            net = ipaddress.ip_network(entry, strict=False)
            if ipaddress.ip_address(host) in net:
                return True, host
        except ValueError:
            continue
    return False, host


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Re-run the guard on EVERY redirect hop (f103ce67d18b).

    `urlopen` follows a 3xx to any target, so a public host could answer
    `302 Location: <the router's own base>/…` and hand the router's page back —
    `_public_host` / `_host_allowed` only ever saw the FIRST url. `check` is the
    per-tool predicate: `_public_host` for `web`/`browser`, the allow-list for
    `http`.
    """

    def __init__(self, check):
        super().__init__()
        self._check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, why = self._check(newurl)
        if not ok:
            raise urllib.error.URLError(
                "redirect to %s blocked (%s)" % (newurl, why))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(check):
    """An opener whose redirects are re-checked by `check`."""
    return urllib.request.build_opener(_CheckedRedirect(check))


# ------------------------------------------------------------------ shell ----

def _session_trust(sid):
    """Resolve the session trust profile (`locked`/`standard`/`open`).

    P3 (Codex `sandbox_mode` direction): sessions carry a trust name
    (`stores.set_session_trust`); the shell/python tools honor it. Unknown
    or unreadable values fall back to `standard` (today's global-config
    path) — only `locked` ever restricts, never a corrupt value.
    """
    try:
        from longrun.memory import stores as _st
        s = _st.load_session(sid) if sid else None
        t = str((s or {}).get("trust") or "standard").strip().lower()
        sandbox.trust_profile(t)  # raises on unknown names — fall back
        return t
    except Exception:  # noqa: BLE001 — trust must never break execution
        return "standard"


def _shell_terminal(sid, cwd):
    """The shared per-session terminal, but only when this host would run the
    command anyway (sandbox backend `none`). Returns None otherwise.

    JAG-2.9: under docker/bwrap/nsjail the agent MUST stay inside the sandbox, so a
    host terminal is never used — the isolation would be silently lost.
    """
    if not sid:
        return None
    try:
        if sandbox.probe().get("backend") != "none":
            return None
    except Exception:  # noqa: BLE001 — a broken probe falls back to the sandbox
        return None
    from longrun.tools import term
    return term.get(sid, cwd)


#: A failed command whose shell spoke the WRONG dialect, by the text the shell
#: itself emitted. Measured 2026-11-18 from the failure register: 6 commands in a
#: Windows workspace died on "non è riconosciuto come comando interno" (`ls`,
#: `Get-Item`) and 4 on `set: Illegal option -o pipefail` (an `sh`/`dash` shell,
#: not bash) — each retried in the same shape because nothing named the dialect.
_DIALECT_HINTS = (
    (("is not recognized as an internal or external command",
      "non è riconosciuto come comando interno"),
     "the host shell did not recognize this command — it speaks the Windows "
     "syntax (cmd/PowerShell), not POSIX: use the host's own words "
     "(`Get-ChildItem` for `ls`, `Get-Content` for `cat`), or run the command "
     "as `bash -lc \"<command>\"` only if bash exists on that host"),
    (("illegal option -o pipefail", "set: illegal option"),
     "this shell is sh/dash, not bash: drop `set -o pipefail`, or invoke bash "
     "explicitly (`bash -lc \"<command>\"`) when the host has it"),
)


def _status_hint(res):
    """Explain a non-zero exit that carries NO error text (round 54).

    Measured 2026-11-18: the register's `shell.exec · nonzero-exit` row is ONE
    class, `exit=<n> (no error text)`, 15 events in 11 sessions — and reading the
    commands behind it showed compound lookups (`grep … | head`, `which pylint`,
    `ls -la notes 2>/dev/null`) whose LAST verb exits non-zero to say "not
    there". The model had its answer; the observation said only `exit=1`, so the
    call read as an unexplained failure.

    The harness cannot know intent, so it names the convention where the model
    reads it. Returns "" when the case does not apply (a success, a real error,
    stderr, a zero exit or an existing hint are all left alone).
    """
    if not isinstance(res, dict) or res.get("ok") or res.get("hint"):
        return ""
    try:
        code = int(res.get("exit_code") or 0)
    except (TypeError, ValueError):
        return ""
    if not code or res.get("error") or str(res.get("stderr") or "").strip():
        return ""
    if str(res.get("stdout") or "").strip():
        return ("exit %d with output and no error text: for a lookup that found "
                "nothing (`grep` with no match, `which`/`ls` on a missing path, "
                "`diff` on different files, `test` false) a non-zero status is "
                "the ANSWER, not a fault — read the output above. Correct the "
                "command only if the output is wrong." % code)
    return ("the command printed nothing and exited %d. That can be a lookup "
            "that found nothing (`grep`/`which`/`ls`/`test` exit non-zero on "
            "purpose) or a silent crash; re-run it with `2>&1` when you need "
            "the reason." % code)


# 2026-12-31 (tool-efficiency): a `shell` call that is UNAMBIGUOUSLY one read-only
# verb (`cat F`, `ls [D]`, `grep [-n] [-r] PAT TARGET`, `find [D]`) is served by the
# native tool instead of spawning bash — no process, the same working directory, and
# the reply names the tool that served it (`rewritten_to`). Gated by
# `limits.shell_rewrite_reads` (Settings ▸ Harness, default OFF = today's behavior
# byte-for-byte). ANY doubt — a shell metacharacter, an unmodelled flag, a glob we
# cannot reproduce, a `cd` — runs the command through the real shell exactly as
# before, so nothing that used to work can regress.

#: Shell syntax that makes a command more than one plain read: control operators,
#: redirections, command substitution, a background `&`, a heredoc or a newline.
#: Present anywhere ⇒ do NOT rewrite — let the shell decide.
_REWRITE_SHELL_OPERATORS = ("&&", "||", ";", "|", ">", "<", "`", "$(", "${",
                            "\n", "\r")

#: A token may not carry a glob / brace / tilde / env expansion: each needs the
#: shell to expand it, and the native tools do not (`grep '[0-9]' f` is a regex the
#: SHELL would try to glob, so it keeps its real shell).
_REWRITE_TOKEN_GLOB = "*?[]{}~$`"


def _rewrite_read_tokens(command):
    """`shlex` tokens of a read-only command with no shell syntax, else None."""
    s = str(command or "").strip()
    if not s:
        return None
    if any(op in s for op in _REWRITE_SHELL_OPERATORS):
        return None
    try:
        toks = shlex.split(s)
    except ValueError:
        return None
    if not toks:
        return None
    for t in toks:
        if any(ch in t for ch in _REWRITE_TOKEN_GLOB):
            return None
    return toks


def _rewrite_read_grep(rest):
    """`grep <flags> PATTERN TARGET` → `grep.search`, or None when not plain.

    Only `-n`/`-r`/`-R`/`-i` (and their combos) are modelled: `-n`/`-r` change
    nothing (`grep.search` always prints line numbers and walks directories) and
    `-i` becomes `ignore_case`. Any other flag means we cannot reproduce the real
    output, so the command keeps its shell.
    """
    flags = set()
    i = 0
    while i < len(rest) and rest[i].startswith("-") and rest[i] != "-":
        if rest[i] == "--":
            i += 1
            break
        body = rest[i][1:]
        if not body or any(ch not in "nrRi" for ch in body):
            return None
        flags |= set(body)
        i += 1
    args = rest[i:]
    if len(args) != 2:
        return None
    out = {"pattern": args[0], "path": args[1]}
    if "i" in flags:
        out["ignore_case"] = True
    return {"tool": "grep.search", "args": out}


def _rewrite_read_command(command):
    """The native `{tool, args}` a read-only `command` maps to, or None.

    Only the narrow, unambiguous forms are rewritten (see the note above);
    everything else — including any flag we do not model — returns None so the
    command runs through the real shell unchanged.
    """
    toks = _rewrite_read_tokens(command)
    if not toks:
        return None
    verb = os.path.basename(toks[0])
    if verb == "cat":
        if len(toks) == 2 and not toks[1].startswith("-"):
            return {"tool": "fs.read", "args": {"path": toks[1]}}
        return None
    if verb in ("ls", "find"):
        pat = "*" if verb == "ls" else "**/*"
        if len(toks) == 1:
            return {"tool": "glob.list", "args": {"pattern": pat, "root": "."}}
        if len(toks) == 2 and not toks[1].startswith("-"):
            return {"tool": "glob.list", "args": {"pattern": pat, "root": toks[1]}}
        return None
    if verb == "grep":
        return _rewrite_read_grep(toks[1:])
    return None


def _maybe_rewrite_read(args, run_id):
    """Serve a plain read-only `command` natively, or None to run the shell.

    Returns the native tool's result plus `rewritten_to` (the tool name) and the
    original `shell_command`. Returns None — so `_shell` runs unchanged — when the
    switch is off, the command is not unambiguous, or dispatch cannot be resolved.
    Never raises: a rewrite must be no worse than the real shell.
    """
    if not isinstance(args, dict):
        return None
    try:
        if not ctx_limits.limitb("shell_rewrite_reads"):
            return None
    except Exception:  # noqa: BLE001 — a config read must never break a call
        return None
    spec = _rewrite_read_command(args.get("command"))
    if not spec:
        return None
    merged = dict(spec["args"])
    # Same working directory the shell would use (mirrors `_shell`): an explicit
    # `cwd` wins, a relative one joins the injected workspace, else the workspace.
    # The native fs/glob/grep tools resolve their relative target against
    # `workspace`, so setting it here reproduces the shell's cwd.
    base = args.get("workspace")
    cwd = args.get("cwd")
    if cwd and base and not os.path.isabs(str(cwd)):
        cwd = os.path.join(str(base), str(cwd))
    cwd = cwd or base
    if cwd:
        merged["workspace"] = cwd
    merged["_session"] = args.get("_session") or run_id
    try:
        res = _dispatch_execute_raw(spec["tool"], merged, run_id)
    except Exception:  # noqa: BLE001 — fall back to the real shell
        return None
    if not isinstance(res, dict):
        return None
    res = dict(res)
    res["rewritten_to"] = spec["tool"]
    res["shell_command"] = str(args.get("command") or "")
    return res


def _shell_hinted(args, run_id):
    """Dispatch entry for `shell`: a failed call explains the likely cause.

    Measured 2026-10-31: 3 of 18 `shell.exec` calls in one benchmark session died
    as `python3 - <<'PY' …` patch scripts (EV-50). The exit code and the stdout
    were correct, but nothing told the model that the FILE route is the way out —
    it retried the same shape. The hint is added only on a failure and only when
    the command used a heredoc, so it cannot fire on a working call.

    Round 23 adds the other measured class (2026-11-18): a command the host shell
    could not parse because it was written for a DIFFERENT dialect. `stderr` is
    matched against `_DIALECT_HINTS`; the first hint that applies wins, the
    heredoc rule keeps precedence, and a failure that matches neither comes back
    byte-identical.

    Round 25 puts the ROOT CAUSE first: a call killed at `timeout_secs` carries
    the `background: true` + `action=status` escape hatch (10 such failures in 6
    sessions), and a timed-out heredoc is a timeout, not a quoting problem.

    Round 54 answers the last measured residue: a failed call with output, no
    error text and a non-zero exit — the register's whole `nonzero-exit` row —
    gets `_status_hint`, which names the lookups whose non-zero status IS the
    answer (`grep` no match, `which`/`ls` missing, `diff` different).

    The rule lives here, not inside `_shell`, because `_shell` is pinned by 6cd274236971
    as the function that resolves the session trust and skips the host terminal
    for a locked session; a wrapper keeps that source contract intact.

    2026-12-14 (session `telegram`): a `command` that IS a JSON object (the turn
    action smuggled into the wrong field) is refused HERE, by name, before `_shell`
    ever spawns bash — otherwise bash answers `action:batch: command not found`
    (exit 127) and the model retries the same shape. See `_bare_json_object_command`.
    """
    obj = _bare_json_object_command((args or {}).get("command")
                                    if isinstance(args, dict) else None)
    if obj is not None:
        shown = ", ".join(sorted(str(k) for k in obj)[:4]) or "keys"
        return {"ok": False, "exit_code": 1, "backend": "host", "sandboxed": False,
                "error": (
                    "`command` is a JSON object (%s), not a shell command — a JSON "
                    "object is never runnable here, bash would only answer "
                    "`command not found` (exit 127). If this was a turn ACTION it is "
                    "in the WRONG field: emit it as your action "
                    "(`{\"action\":\"…\"}`, e.g. fs.read / todo.write / batch), not "
                    "inside the `command` field of shell.exec." % shown)}
    # 2026-12-31 (tool-efficiency): a plain read-only command is served by the
    # native tool (see `_maybe_rewrite_read`); None means "run the real shell".
    _rw = _maybe_rewrite_read(args, run_id)
    if _rw is not None:
        return _rw
    res = _shell(args, run_id)
    try:
        cmd = str(args.get("command") or "")
        failed = isinstance(res, dict) and not res.get("ok")
        # Round 25: the measured loop behind `shell.exec · timeout` (10 in 6
        # sessions). The call was killed at `timeout_secs` and the retry did the
        # same thing; the observation now names the escape hatch the register's
        # own remedy already states. The ROOT CAUSE goes first: a timed-out
        # heredoc is a timeout, not a quoting problem.
        if failed and res.get("timed_out"):
            if res.get("reset"):
                # Round 57: the shell was KILLED, not merely interrupted. The
                # register's 8 `terminal was reset` cards are the ones where a
                # `cd`/export died with it and the command's effect is unknown;
                # "was interrupted" did not say either.
                res.setdefault(
                    "hint", "the command hit `timeout_secs` and the terminal had "
                            "to be RESET: the shell process is gone, so any `cd`, "
                            "export or background job of this session is lost and "
                            "the next command starts in the workspace root. The "
                            "effect of the killed command is UNKNOWN — it may have "
                            "finished (read the output above), been cut halfway "
                            "(re-read the file it wrote), or never started. Verify "
                            "with a read before assuming it ran. For work that "
                            "needs longer, start it with `background: true` and "
                            "poll it with `{action:\"status\", job:\"<id>\"}`")
            else:
                res.setdefault(
                    "hint", "the command hit `timeout_secs` and was interrupted; the "
                            "partial output above is what it printed. For work that "
                            "needs longer, start it with `background: true` (the call "
                            "returns a job id at once) and poll it with "
                            "`{action:\"status\", job:\"<id>\"}`")
        if failed and "<<" in cmd and not res.get("hint"):
            res.setdefault(
                "hint", "a heredoc in `command` failed and its program was never "
                        "run: write the script with fs.write to a FILE, then run "
                        "`python3 <file>` (or use python.run)")
        if failed and not res.get("hint"):
            said = ("%s %s %s" % (res.get("stderr") or "", res.get("stdout") or "",
                                  res.get("error") or "")).lower()
            for needles, hint in _DIALECT_HINTS:
                if any(n in said for n in needles):
                    res["hint"] = hint
                    break
        if failed and not res.get("hint"):
            hint = _status_hint(res)
            if hint:
                res["hint"] = hint
    except Exception:  # noqa: BLE001 — a hint must never break the call
        pass
    return res


# 2026-12-09 (operator, live: "i steered but get no response" while an 11-minute
# poll ran): a FOREGROUND wait/poll loop makes the turn deaf to steer/Stop for its
# whole `timeout_secs`, because the agent loop drains steers only at a boundary
# BETWEEN tool calls. Such a loop is clamped to a short wait; if it needs longer the
# model must background it (`background:true`) and poll with {action:"status"}. A
# build with no `sleep`, or a bare short `sleep`, is untouched.
_WAIT_POLL_CAP_SECS = 120
_WAIT_POLL_RE = re.compile(r"\b(for|while|until|seq)\b")


def _looks_like_wait_poll(cmd):
    """True for a foreground wait/poll LOOP (`for/while/until/seq` + `sleep`)."""
    s = str(cmd or "")
    return "sleep" in s and bool(_WAIT_POLL_RE.search(s))


def _bare_json_object_command(cmd):
    """The dict when the WHOLE command is one JSON object, else None.

    2026-12-14 (measured, session `telegram`): the model put its turn ACTION in
    the `command` field of `shell.exec` three times — `{"action":"batch",…}`,
    `{"action":"todo.write",…}`, `{"action":"todo.update",…}` — and bash answered
    the only thing it can for a JSON blob used as a command:
    `action:batch: command not found` (exit 127). Nothing named the real mistake,
    so the model retried the same shape. A JSON object is never a shell command.
    Only an EXACT object counts (the trimmed text parses as a dict); a command
    that merely CONTAINS JSON — quoted, piped, an argument — is a real command
    and is left untouched.
    """
    s = str(cmd or "").strip()
    if not (s.startswith("{") and s.endswith("}")):
        return None
    try:
        val = json.loads(s)
    except (ValueError, TypeError):
        return None
    return val if isinstance(val, dict) else None


def _shell(args, run_id):
    """Run a command, or manage the session terminal.

    JAG-2.9 — the command runs in the SAME persistent terminal the human sees in
    the RH Terminal panel (when the sandbox would run on the host anyway). So the
    agent's commands appear there, the operator's `cd`/exports are still in effect,
    and the agent can read or reset that session with `action`.
    """
    action = str(args.get("action") or "run").strip().lower()
    sid = str(run_id or "")
    # JAG-1602: which TERMINAL to act on. `sid` stays the SESSION/run id — it is
    # what `_session_trust()` loads a record for, so it must never be repurposed
    # as a shell key (a `locked` session would silently fall back to `standard`).
    # `tkey` is only the shell key, and it may differ from `sid` when the operator
    # opened an extra tab with the panel's "+".
    tkey = sid
    _term = str(args.get("terminal") or "").strip()
    if _term and _term != sid:
        # The tab keys the panel creates are `t_<sessionId>_<n>`. Accepting an
        # arbitrary name would be a cross-session door: `/api/term/list` shows
        # EVERY live shell in the process, so `terminal:"<other session>"` would
        # run a command in someone else's shell. Only this caller's own tab
        # namespace is reachable, and the answer says why when it is not.
        if not _term.startswith("t_" + sid + "_"):
            return {"ok": False, "error": (
                "terminal %r is not one of this session's tabs: the accepted names "
                "are the session's own shell, or the extra tabs the Terminal panel "
                "opens ('+' -> t_<session>_<n>). Omit `terminal` to use the session "
                "shell." % _term)}
        tkey = _term

    # 2026-11-05: background job controls. `status` polls, `stop` terminates the
    # process group; neither executes a command, so neither is a second door
    # around the policy (they only touch a job this process started).
    if action in ("status", "stop", "poll", "kill"):
        from longrun.tools import bgjobs
        return bgjobs.action(action, args.get("job"))

    if action in ("read", "tail", "history"):
        from longrun.tools import term
        sh = term.peek(tkey)
        if not sh:
            return {"ok": True, "stdout": "", "terminal": True,
                    "note": "no terminal session for this session yet"}
        try:
            n = int(args.get("lines") if args.get("lines") is not None else 80)
        except (TypeError, ValueError):
            n = 80
        return {"ok": True, "stdout": sh.tail(n), "terminal": True,
                "cwd": sh.cwd, "shell": sh.kind}
    if action in ("reset", "clear"):
        from longrun.tools import term
        return {"ok": True, "reset": bool(term.reset(tkey)), "terminal": True}

    command = str(args.get("command", ""))
    if not command.strip():
        return {"ok": False, "error": "empty command"}
    # JAG-386/388: honour an explicit working directory. `cwd` is the advertised
    # name (mirrors the `git` tool) and WINS over `workspace`; `workspace` stays
    # supported for back-compat (the chat loop injects the session workspace under
    # that key — the sensible default cwd). A RELATIVE `cwd` resolves against the
    # session workspace, matching the boundary `registry.touches_outside` checks.
    # Validated up front so a bad dir returns a clear error, not a traceback.
    base = args.get("workspace")
    cwd = args.get("cwd")
    if cwd and base and not os.path.isabs(str(cwd)):
        cwd = os.path.join(str(base), str(cwd))
    cwd = cwd or base
    if cwd and not os.path.isdir(cwd):
        return {"ok": False, "error": "cwd not found: %s" % cwd}
    from longrun.tools import matrix_guard
    ok_cmd, err_cmd = matrix_guard.check_shell_command(command, cwd=cwd)
    if not ok_cmd:
        return {"ok": False, "exit_code": 126, "error": err_cmd,
                "backend": "host", "sandboxed": False}
    # 2026-11-05 (operator: "Yes shell may be backgrounded … when the command is
    # unfinished the agent shall know"): a long command returns a job handle at
    # once instead of parking the turn for up to `timeout_secs`. Host execution
    # only — a detached host process under docker/bwrap/nsjail would escape the
    # isolation, so it is refused rather than silently run outside.
    if bool(args.get("background")):
        from longrun.tools import bgjobs
        try:
            _backend = sandbox.probe().get("backend") or "none"
        except Exception:  # noqa: BLE001 — a broken probe is not a reason to lie
            _backend = "none"
        if _backend != "none":
            return {"ok": False, "error": (
                "background mode runs on the HOST, which would escape the %s "
                "sandbox — run this command in the foreground" % _backend)}
        if _session_trust(sid) == "locked":
            return {"ok": False, "error": (
                "background mode is host execution; this session is LOCKED to the "
                "sandbox")}
        return bgjobs.start(command, cwd=cwd or os.getcwd(), session=sid)
    # 2026-12-09: a foreground WAIT/POLL loop is clamped to a short wait so it can
    # never make the turn deaf to steer/Stop for minutes (see _WAIT_POLL_CAP_SECS).
    _wait_capped = False
    if _looks_like_wait_poll(command):
        try:
            _asked = int(args.get("timeout_secs")) if args.get("timeout_secs") is not None else None
        except (TypeError, ValueError):
            _asked = None
        if _asked is None or _asked > _WAIT_POLL_CAP_SECS:
            args = dict(args, timeout_secs=_WAIT_POLL_CAP_SECS)
            _wait_capped = True

    def _cap_hint(res):
        if _wait_capped and isinstance(res, dict) and res.get("timed_out"):
            res["hint"] = (
                "this foreground wait/poll loop hit the %ds foreground cap (a long "
                "foreground call blocks steering and Stop while it runs). For a longer "
                "wait use `background:true`, then poll with {action:\"status\", job:<id>}."
                % _WAIT_POLL_CAP_SECS)
        return res

    # JAG-2.9: run in the session's persistent terminal when the command would hit
    # the host anyway — the panel and the agent then share ONE shell.
    # P3 trust: a `locked` session must never touch the host terminal, even
    # when the global backend is `none` — it goes through the isolated sandbox.
    _trust = _session_trust(sid)
    sh = None if _trust == "locked" else _shell_terminal(tkey, cwd or os.getcwd())
    if sh is not None:
        # JAG-1: stream each output line to the UI as it arrives, so a running
        # `shell` card shows what the command prints instead of a blank
        # "running…" until the whole call returns. The active turn's own render
        # sink (registered by the chat stream) PUBLISHES and puts the frame on
        # the page's own-turn stream; with no live turn (a sync POST / MCP call)
        # `publish` alone still feeds the durable log, the global feed and any
        # re-attach stream. Exactly one publish either way.
        def _stream(line, _sid=sid):
            try:
                from longrun.core.events import publish, turn_sink
                sink = turn_sink(_sid)
                if sink:
                    sink("tool.output", session=_sid, tool="shell", text=line)
                else:
                    publish("tool.output", session=_sid, tool="shell", text=line)
            except Exception:  # noqa: BLE001 — a live sink must never fail the tool
                pass
        r = sh.run_capture(command, timeout=args.get("timeout_secs"),
                           origin="agent", cwd=cwd, on_output=_stream)
        res = {"ok": bool(r.get("ok")),
               "exit_code": (int(r["exit_code"]) if r.get("exit_code") is not None else 1),
               "stdout": r.get("stdout") or "", "stderr": "",
               "backend": "terminal", "sandboxed": False, "terminal": True,
               "workspace": sh.cwd, "command": command}
        if r.get("error"):
            res["error"] = r["error"]
        if r.get("timed_out"):
            res["timed_out"] = True
        if r.get("reset"):
            # Round 57: the shell this call used is DEAD. The next call spawns a
            # fresh one in the workspace root, so that is the honest `workspace`
            # for this observation — `sh.cwd` is where the dead shell was
            # created, and reporting it reads as if its state had survived.
            res["reset"] = True
            res["workspace"] = cwd or os.getcwd()
        return _cap_hint(res)
    # Deny-only, never revert: what passes the gate runs untouched, and no
    # whole-tree diff runs afterwards (it could not attribute a concurrent
    # edit to this command and destroyed legitimate work).
    res = sandbox.run(command, run_id=run_id,
                      timeout=args.get("timeout_secs"),
                      workspace=cwd, trust=_trust)
    res["ok"] = res.get("exit_code") == 0
    return _cap_hint(res)


# --------------------------------------------------- JAG-426 baseline tools ---
# Three primitives every standard harness ships that Longrun was missing natively
# (python was only reachable through the external pmcp MCP client).

def _python_workspace(run_id):
    """The directory `python.run` executes in: the SESSION WORKSPACE.

    2026-12-13 (measured, session `architect`): python.run staged the snippet in the
    per-run SANDBOX scratch dir (`~/.longrun/data/sandbox/<sid>/`) and ran
    `python3 <file>` THERE, so a snippet doing `sys.path.insert(0, 'src')` died with
    `ModuleNotFoundError: No module named 'longrun'` — `src` was resolved against the
    scratch dir, not the project. `shell` runs in the session workspace; python.run
    must too, so the relative imports a snippet expects resolve. Resolved the SAME way
    the other tools do (`rules.resolve_workspace`); None when it cannot be resolved, so
    the caller falls back to the sandbox scratch dir.
    """
    try:
        from longrun.memory import stores, rules
        sid = str(run_id or "").strip()
        sess = stores.load_session(sid) if sid else None
        ws = rules.resolve_workspace(sess)
        if ws and os.path.isdir(ws):
            return os.path.realpath(ws)
    except Exception:  # noqa: BLE001 — a resolution hiccup must not break the tool
        pass
    return None


def _python(args, run_id):
    """Run a Python snippet in the session workspace (native REPL substitute).

    The code is written to a file inside the workspace and executed as
    `python3 <file>` — no inline quoting, so it works identically under the
    docker and `none` backends (the workspace is /work or the host dir).
    """
    code = str((args or {}).get("code") or "")
    if not code.strip():
        return {"ok": False, "error": "code required"}
    # 2026-12-13: run IN the session workspace (see `_python_workspace`), so a snippet's
    # relative `src` import resolves; the sandbox scratch dir is only the fallback.
    ws = _python_workspace(run_id)
    if not ws:
        try:
            ws = sandbox.workspace_for(run_id)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "no sandbox workspace: %s" % e}
    name = "_repl_%s.py" % os.urandom(4).hex()
    path = os.path.join(ws, name)
    from longrun.tools import matrix_guard
    # Deny-only: a literal Nucleous write target is refused BEFORE anything
    # runs. Nothing is snapshotted or reverted afterwards.
    ok_py, err_py = matrix_guard.check_python_write(code, workspace=ws)
    if not ok_py:
        return {"ok": False, "exit_code": 126, "error": err_py,
                "backend": "host", "sandboxed": False}

    def _run_snippet():
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(code)
            # P3 trust: the snippet honors the session trust like _shell does.
            return sandbox.run("python3 " + name, run_id=run_id,
                               timeout=args.get("timeout_secs"), workspace=ws,
                               trust=_session_trust(str(run_id or "")))
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    try:
        res = _run_snippet()
    except OSError as e:
        # JAG-431r4: the sandbox workspace can be missing/read-only; report the real
        # I/O error instead of a NameError on the (unbound) `res` below.
        return {"ok": False, "exit_code": 1, "error": "cannot stage the script: %s" % e,
                "backend": "host", "sandboxed": False}
    res["ok"] = res.get("exit_code") == 0
    return res


def _process(args, run_id):
    """List or terminate processes (Linux /proc; stdlib only)."""
    import signal
    action = str((args or {}).get("action") or "list").lower()
    if not os.path.isdir("/proc"):
        return {"ok": False, "error": "process management needs /proc (Linux only)"}
    if action in ("kill", "stop", "terminate"):
        try:
            pid = int((args or {}).get("pid"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "pid (int) required for action=kill"}
        if pid <= 1:
            return {"ok": False, "error": "refusing to signal pid %d" % pid}
        if pid == os.getpid():
            return {"ok": False, "error": "refusing to signal the harness itself"}
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as e:
            return {"ok": False, "error": "kill failed: %s" % e}
        return {"ok": True, "exit_code": 0, "stdout": "sent SIGTERM to %d" % pid,
                "backend": "host", "sandboxed": False}
    # action=list
    match = str((args or {}).get("match") or "").lower()
    try:
        limit = max(1, min(int((args or {}).get("limit") or 40), 500))
    except (TypeError, ValueError):
        limit = 40
    rows = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                cmd = f.read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
            with open("/proc/%d/statm" % pid, "r", encoding="utf-8") as f:
                rss_pages = int(f.read().split()[1])
        except (OSError, ValueError, IndexError):
            continue
        if not cmd or (match and match not in cmd.lower()):
            continue
        rows.append({"pid": pid, "cmd": cmd[:180], "rss_mb": round(rss_pages * 4096 / 1e6, 1)})
    rows.sort(key=lambda r: -r["rss_mb"])
    lines = ["%7d %8.1f MB  %s" % (r["pid"], r["rss_mb"], r["cmd"]) for r in rows[:limit]]
    return {"ok": True, "exit_code": 0, "count": len(rows), "processes": rows[:limit],
            "stdout": "\n".join(lines) or "(no match)", "backend": "host", "sandboxed": False}


_PLACEHOLDER_QUESTIONS = frozenset((
    "placeholder", "todo", "tbd", "n/a", "na", "none", "test", "testing",
    "question", "ask", "x", "-", "...", "?", "??",
))


def human_question_problem(question):
    """Why a `human.ask` question cannot become a card, or "" when it can.

    HITL-BATCH (2026-11-05): measured on session `architect` msg 138, a model
    emitted a batch whose last item was `human.ask {"question":"placeholder"}`;
    the harness opened a card with that word as the question and dropped the
    other three calls. A placeholder is not a decision, so it must be refused
    (one nudge) instead of parking the operator in front of nonsense.

    STRICT (operator, 2026-11-05: *"i don't want automatic human in the loop or
    agent calling humans if not strictly necessary, e.g. for a data need or a
    straight need"*): a card costs the operator a context switch, so it is only
    earned by a real question — a `?`, and at least three words saying what is
    being decided. "Continue?" decides nothing and is refused; "Which branch
    should the release cut from?" passes.
    """
    low = " ".join(str(question or "").strip().lower().split())
    core = low.strip(" ?!.,:;")
    if not core:
        return "the question is empty"
    if core in _PLACEHOLDER_QUESTIONS or low in _PLACEHOLDER_QUESTIONS:
        return "the question is a placeholder (%r), not a decision" % core
    if "?" not in str(question or ""):
        return "it is not phrased as a question (no '?')"
    if len(core.split()) < 3:
        return "the question is too short to be a decision (%r)" % core
    return ""


def _human(args, run_id):
    """`human.ask` — the agent's ONE way to ask the operator for a decision.

    The card itself is rendered by the chat turn that received this call (the
    agent loop turns it into `hitl.request` and ends the turn), so this handler
    stays pure: it validates the question and returns the observation the model
    sees. Called directly through `POST /api/tools/call` it is a no-op door, not
    a substitute for the turn-level gate.
    """
    question = str((args or {}).get("question") or "").strip()
    if not question:
        return {"ok": False,
                "error": "question required: say in one sentence what you need "
                         "the operator to decide"}
    _bad = human_question_problem(question)
    if _bad:
        return {"ok": False,
                "error": "%s — state the single decision you need from the "
                         "operator, e.g. 'Apply the migration now?'" % _bad}
    steps = [str(s).strip() for s in ((args or {}).get("steps") or [])
             if str(s).strip()]
    options = [str(o).strip() for o in ((args or {}).get("options") or [])
               if str(o).strip()]
    return {"ok": True,
            "backend": "harness",
            "observation": (
                "HUMAN IN THE LOOP requested: %s\n"
                "The operator now sees the decision card%s. The turn ENDS here — "
                "anything you write after this call is not shown."
                % (question,
                   (" with %d step(s): %s" % (len(steps), "; ".join(steps[:8])))
                   if steps else ""),
                ),
            "question": question,
            "steps": steps,
            "options": options}


def _glob(args, run_id):
    """List files matching a glob pattern, inside the allowed roots (read-only)."""
    import glob as _g
    pattern = str((args or {}).get("pattern") or "").strip()
    if not pattern:
        return {"ok": False, "error": "pattern required"}
    # An ABSOLUTE pattern makes os.path.join discard `root`, so `{"pattern":
    # "/etc/*"}` listed the whole filesystem regardless of the allow-list. Reject
    # it up front; a `../` pattern is caught by the confinement filter below.
    if os.path.isabs(pattern):
        return {"ok": False,
                "error": "pattern must be RELATIVE to the root (absolute paths escape the allow-list)"}
    try:
        roots = registry.tool_spec("glob")["roots"]
    except Exception:  # noqa: BLE001
        roots = ["."]
    root, err = registry.resolve_path(str((args or {}).get("root") or "."), roots,
                                      base=(args or {}).get("workspace"),
                                      session=((args or {}).get("_session") or run_id))
    if err:
        return {"ok": False, "error": err}
    if os.path.isfile(root):
        root = os.path.dirname(root)
    try:
        cap = max(1, min(int((args or {}).get("limit") or 200), 2000))
    except (TypeError, ValueError):
        cap = 200
    hits = []
    capped = False
    root_real = os.path.realpath(root)
    for m in _g.iglob(os.path.join(root, pattern), recursive=True):
        # Confinement: a `../` (or otherwise escaping) pattern may expand outside
        # `root`; keep only real paths that stay inside it. The tool is read-only,
        # but the roots are the advertised boundary — same rule as fs.read.
        if os.path.isfile(m) and path_under(os.path.realpath(m), root_real):
            if len(hits) >= cap:
                # 69d14c050674: the cap silently hid every match past `cap` (a big repo
                # matches far more than 200). Say so, and how to see more — the
                # same "truncating content in a way that hints at what else can be
                # accessed" rule the read path follows.
                capped = True
                break
            hits.append(os.path.relpath(m, root))
    files = sorted(hits)
    out = {"ok": True, "exit_code": 0, "root": root, "count": len(files), "files": files,
           "stdout": "\n".join(files) or "(no match)", "backend": "host", "sandboxed": False}
    if capped:
        out["truncated"] = True
        out["hint"] = ("showing %d match(es) — MORE exist (the `limit` cap, max 2000); "
                       "narrow the pattern or raise `limit`" % len(files))
    return out


# ------------------------------------------------------------------- fs ------

# JAG-509: how many bytes a LINE-RANGE read may scan. A range request must not
# pull a multi-hundred-MB file into memory just to return 20 lines; past this
# the read is marked truncated.
FS_LINE_SCAN_MAX_BYTES = 4 * 1024 * 1024


def _int_or_none(value):
    """Parse an int argument, or None when absent/not a number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _line_view(text, start_line=None, end_line=None, scan_capped=False):
    """A 1-based inclusive line window over `text` (JAG-509).

    `fs.read` could only return a BYTE prefix, so reading lines 40-60 of a large
    file meant guessing byte offsets and eye-filtering a truncated dump. This
    returns the exact window plus honest bounds: the file's line count, the
    first/last line actually returned, how many lines came back, and whether the
    window was clipped (EOF, or the scan cap — then `total_lines` is a LOWER
    bound of the file's real line count).
    """
    lines = str(text or "").splitlines(keepends=True)
    total = len(lines)
    first = max(1, _int_or_none(start_line) or 1)
    requested_end = _int_or_none(end_line)
    last = total if requested_end is None else min(max(first, requested_end), total)
    picked = lines[first - 1:last] if first <= total else []
    return {"content": "".join(picked), "total_lines": total, "start_line": first,
            "end_line": last, "returned_lines": len(picked),
            "truncated": bool(scan_capped
                              or (requested_end is not None and requested_end > last))}


# ---- read stamps: an edit never lands on a stale view (2026-11-06) -----------
# Claude Code's Edit refuses a file that changed on disk after the Read the edit
# was based on — the one guard a bare search/replace cannot give you. `fs.read`
# records (mtime_ns, size) here; `fs.edit`/`fs.write` compare before acting.
# No stamp means the file was never read in this process: "cannot know" -> allow,
# so scripted callers are not forced through a read they do not need.
_READ_STAMPS = {}
_READ_STAMPS_LOCK = threading.Lock()
_READ_STAMPS_KEEP = 4096


def _file_stamp(path):
    """(mtime_ns, size) of `path`, or None when it cannot be stat'ed."""
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _remember_read(path):
    """Remember what the model is looking at, for the stale-edit guard."""
    st = _file_stamp(path)
    if st is None:
        return
    with _READ_STAMPS_LOCK:
        _READ_STAMPS[path] = st
        if len(_READ_STAMPS) > _READ_STAMPS_KEEP:
            for _k in list(_READ_STAMPS)[: _READ_STAMPS_KEEP // 2]:
                _READ_STAMPS.pop(_k, None)


def _stale_refusal(path, args):
    """The refusal dict when the file moved since `fs.read`, else None."""
    if args.get("force") or not ctx_limits.limitb("fs_edit_stale_guard"):
        return None
    with _READ_STAMPS_LOCK:
        seen = _READ_STAMPS.get(path)
    now = _file_stamp(path)
    if seen is None or now is None or seen == now:
        return None
    return {"ok": False, "stale": True, "path": path,
            "error": ("%s changed on disk after your last fs.read (mtime or size "
                      "differs): re-read it so the edit matches the current text, "
                      "or pass force=true to edit the version you already have."
                      % path)}


def _edit_rows(args):
    """Normalise `search`/`replace` and `edits: [...]` into (rows, error).

    One shape for both call styles: a row is (search, replace, replace_all). The
    batch form is applied in order, and NOTHING is written unless every row fits.
    """
    rows = []
    if args.get("search") is not None or args.get("replace") is not None:
        rows.append((str(args.get("search", "")), str(args.get("replace", "")),
                     bool(args.get("replace_all"))))
    raw = args.get("edits")
    if raw not in (None, ""):
        if not isinstance(raw, list):
            return [], "edits must be a list of {search, replace, replace_all} objects"
        for i, row in enumerate(raw):
            if not isinstance(row, dict):
                return [], "edits[%d] must be an object with search/replace" % i
            rows.append((str(row.get("search", "")), str(row.get("replace", "")),
                         bool(row.get("replace_all"))))
    return rows, ""


def _edit_window(content, start_line, end_line):
    """Split `content` into (head, body, tail, first, last) around a line window."""
    lines = content.splitlines(keepends=True)
    total = len(lines)
    try:
        first = max(1, int(start_line)) if start_line not in (None, "") else 1
        last = min(total, int(end_line)) if end_line not in (None, "") else total
    except (TypeError, ValueError):
        return None
    if last < first:
        return None
    return ("".join(lines[: first - 1]), "".join(lines[first - 1: last]),
            "".join(lines[last:]), first, last)


def _heal_search(body, search):
    """Char span of the ONE body block that equals `search` line-wise, else None.

    2026-12-31 (tool-efficiency): a model that pastes a block with the wrong
    leading indentation, or with a blank line the file does not have (or vice
    versa), used to get `search text not found` and had to re-read + restate the
    whole file. This is the conservative ONE re-anchor: split `search` into its
    SIGNIFICANT lines (trimmed, blank lines dropped) and find the single
    CONTIGUOUS run of body lines whose significant lines match. Internal
    whitespace is NOT normalised. UNIQUENESS is required — 0 or >1 candidate
    returns None, so the caller keeps its exact-match behavior (the not-found
    refusal) unchanged. Never raises.
    """
    try:
        want = [ln.strip() for ln in search.splitlines() if ln.strip()]
        if not want:
            return None
        sig = []  # (trimmed-line, char_start, char_end) for each NON-BLANK line
        pos = 0
        for ln in body.splitlines(keepends=True):
            if ln.strip():
                sig.append((ln.strip(), pos, pos + len(ln)))
            pos += len(ln)
        n = len(want)
        span = None
        for i in range(len(sig) - n + 1):
            if [sig[j][0] for j in range(i, i + n)] != want:
                continue
            if span is not None:      # a second candidate ⇒ ambiguous, refuse
                return None
            span = (sig[i][1], sig[i + n - 1][2])
        return span
    except Exception:  # noqa: BLE001 — a heal attempt must never break an edit
        return None


def _apply_edits(body, rows):
    """Apply rows in order to `body`; (new_body, counts, error, healed).

    On success `error` is None and `counts` is one replacement count per row;
    on failure `error` is the message and `counts` the failing row index (the
    historical shape). `healed` is True when at least one row's exact `search`
    was NOT found and a single unambiguous `_heal_search` block stood in for it.
    """
    counts = []
    healed = False
    for i, (search, replace, all_) in enumerate(rows):
        if not search:
            return None, "edit %d: empty search string" % (i + 1), i, healed
        count = body.count(search)
        if count == 0:
            span = _heal_search(body, search)
            if span is None:
                return None, "edit %d: search text not found" % (i + 1), i, healed
            body = body[:span[0]] + replace + body[span[1]:]
            counts.append(1)
            healed = True
            continue
        if count > 1 and not all_:
            return None, ("edit %d: search text matches %d times; pass replace_all=true "
                          "or use a more specific search" % (i + 1, count)), i, healed
        take = count if all_ else 1
        body = body.replace(search, replace, take)
        counts.append(take)
    return body, counts, None, healed


def _nearby_names(folder, want="", limit=6):
    """The `limit` names in `folder` closest to `want`: (names, more_count)."""
    try:
        names = sorted(n for n in os.listdir(folder) if not n.startswith("."))
    except OSError:
        return [], 0
    close = []
    if want:
        import difflib
        close = difflib.get_close_matches(want, names, n=limit, cutoff=0.5)
    pick = (close + [n for n in names if n not in close])[:limit]
    shown = [n + "/" if os.path.isdir(os.path.join(folder, n)) else n for n in pick]
    return shown, max(0, len(names) - len(pick))


def _missing_path_hint(path):
    """Round 46: a not-found refusal names what DOES exist near the path.

    Measured 2026-11-18 over the live store: 6 `fs.read` cards carried only
    `no such file: <abs path>`, and the model's next call was a guess
    (`jevarium/config.py` → `server/engine.py`) or a fallback to glob/grep —
    the remedy the register states ("confirm the path first") was unpaid for by
    the harness. The sentence is the result's `hint` (observation() already
    renders `hint:` on a failure), NOT part of `error`: `error_class` reads
    `error`, and a listing inside it would fork the class per folder. One capped
    `os.listdir` of the nearest existing folder, no recursion, never raises.
    """
    try:
        target = os.path.abspath(str(path or ""))
        if os.path.isdir(target):
            names, more = _nearby_names(target)
            if not names:
                return "that is an empty folder"
            return ("that is a folder, not a file; it has: %s%s"
                    % (", ".join(names), (" (+%d more)" % more) if more else ""))
        folder = os.path.dirname(target)
        absent = False
        while folder and not os.path.isdir(folder):
            absent = True
            up = os.path.dirname(folder)
            if up == folder:
                break
            folder = up
        names, more = _nearby_names(folder, os.path.basename(target))
        if not names:
            return "`%s` does not exist and no folder near it can be listed" % target
        listing = ", ".join(names) + ((" (+%d more)" % more) if more else "")
        if absent:
            return ("`%s` does not exist; the nearest existing folder is `%s`, "
                    "which has: %s" % (target, folder, listing))
        return "`%s` has: %s" % (folder, listing)
    except Exception:  # noqa: BLE001 — a hint is never worth a crash
        return ""


def _read_continuation(path, content, first_line=1):
    """8cfb173d462b: a TRUNCATED read says HOW to continue (Pi/OpenClaw pattern).

    The default `fs.read` returns a byte prefix; without a resume pointer the
    model only sees `truncated: true` and must GUESS a line number (and the
    prefix may end mid-line). Pi/OpenClaw append an explicit continuation nudge
    to every head-truncated read ("[Showing lines 1-2000 of N. Use offset=...]"),
    and Arize's context-management survey names "truncating content in a way that
    hints at what else can be accessed" as what the best harnesses do. The range
    path carried only the window's OWN bounds, which OVERSTATE what a byte cut
    returned; both paths carry the real resume point now.
    """
    try:
        total = os.path.getsize(path)
    except OSError:
        total = len(content or "")
    nxt = int(first_line) + max(1, str(content or "").count("\n"))
    # 2026-12-20 (session architect): name the WHOLE resume call, not just the
    # line. The old hint let a weak reader keep a tiny `max_bytes` of its own
    # choosing and repeat that same call verbatim (31 identical reads in one
    # turn); the resume that costs nothing is the one with `max_bytes`
    # OMITTED, and the default it then gets is the configured one — named
    # here from the same resolver `_fs_read` uses, never hardcoded.
    try:
        _dflt = int(ctx_limits.get("fs_read_max_bytes"))
    except Exception:  # noqa: BLE001 — a hint is never worth a crash
        _dflt = 65536
    # 2026-12-26 (operator, session telegram 07:57): the prose resume was
    # ignored — an identical `fs.read {max_bytes:200}` was re-issued 4x on a
    # 582735-byte file. The annotation must be a CALL the model can paste, so
    # the hint now also spells the exact next `fs.read` (path + start_line),
    # not only the number of the line to resume from.
    return {"total_bytes": total, "next_start_line": nxt,
            "hint": ("showing %d bytes (of %d); continue with start_line=%d, "
                     "max_bytes omitted — default %d; next call: "
                     'fs.read {"path": "%s", "start_line": %d}'
                     % (len(content or ""), total, nxt, _dflt, path, nxt))}


def _byte_continuation(path, content, start_byte=0):
    """2026-12-30 (operator, session telegram): the resume for a NEWLINE-FREE chunk.

    `_read_continuation` resumes by LINE, so a payload with no `\\n` — one huge
    JSON line (the offload reference the harness hands the model), a minified
    bundle, a single-line log — keeps `next_start_line` at the SAME value: every
    follow-up read returned the identical bytes and the agent could never reach
    the rest. The file was complete on disk, so it read as "truncated". A BYTE
    offset always advances, so a newline-free chunk resumes by `start_byte`
    (`_fs_read` accepts it). `first_line` has no meaning here — the whole point is
    that line arithmetic cannot move — so this never emits `next_start_line`.
    """
    try:
        total = os.path.getsize(path)
    except OSError:
        total = len(content or "")
    try:
        _dflt = int(ctx_limits.get("fs_read_max_bytes"))
    except Exception:  # noqa: BLE001 — a hint is never worth a crash
        _dflt = 65536
    nbytes = len(str(content or "").encode("utf-8", errors="replace"))
    nxt = int(start_byte) + nbytes
    return {"total_bytes": total, "next_start_byte": nxt,
            "hint": ("showing %d bytes (of %d); continue with start_byte=%d, "
                     "max_bytes omitted — default %d; next call: "
                     'fs.read {"path": "%s", "start_byte": %d}'
                     % (nbytes, total, nxt, _dflt, path, nxt))}


def _is_image_read(path):
    """True when `path` is an IMAGE file — `fs.read` must never transcribe it (2027-01-01).

    The ONE class this guards is "an image file read as a document". `fs.read` used
    to hand back a docio/OCR transcription as if it were the file's content, so the
    model answered from OCR text while the harness ALSO offers the ONE vision door
    (`image.view` -> `agent._vision_delivery`) — two truths for one need, chosen by
    accident (live 2026-12-31: the model preferred `fs.read`, right answer, wrong
    source). `model.imageprep.is_image` is the usability rule of that door; a docio
    image extension is OR-ed in so an image the preparation helper does not know is
    still never transcribed as if it were the file's text.
    """
    try:
        from longrun.model import imageprep as _imgprep
        if _imgprep.is_image(path):
            return True
    except Exception:  # noqa: BLE001 — an unusable probe is "not a known image"
        pass
    try:
        from longrun.memory import docio as _docio
        return os.path.splitext(str(path))[1].lower() in getattr(_docio, "IMAGE_EXT", set())
    except Exception:  # noqa: BLE001 — no docio means no image extension known here
        return False


def _fs_read(args, run_id):
    roots = registry.tool_spec("fs.read")["roots"]
    path, err = registry.resolve_path(str(args.get("path", "")), roots,
                                      base=args.get("workspace"),
                                      session=(args.get("_session") or run_id))
    if err:
        return {"ok": False, "error": err}
    if not os.path.isfile(path):
        res = {"ok": False, "error": "no such file: %s" % path}
        hint = _missing_path_hint(path)
        if hint:
            res["hint"] = hint
        return res
    _raw_max = args.get("max_bytes")
    # 2026-11-05: the default is a CONFIG value (operator: "no hardcoding").
    max_bytes = (int(_raw_max) if _raw_max not in (None, "")
                 else ctx_limits.get("fs_read_max_bytes"))
    start_line = args.get("start_line")
    end_line = args.get("end_line")
    # 2026-12-30: a BYTE offset is the only resume a newline-free file can use
    # (see `_byte_continuation`). A byte offset and a line range both point at
    # data; the byte offset wins, so a caller that carries it always advances.
    _raw_sb = args.get("start_byte")
    try:
        start_byte = max(0, int(_raw_sb)) if _raw_sb not in (None, "") else None
    except (TypeError, ValueError):
        start_byte = None
    want_range = (start_line is not None or end_line is not None) and start_byte is None

    def _window(text, scan_capped=False):
        """Shape a text blob into the reply: whole-file bytes, or a line window."""
        if not want_range:
            content = text[:max_bytes]
            out = {"content": content, "truncated": len(text) > len(content)}
            if out["truncated"]:
                # A newline-free chunk can only resume by BYTE (`_read_continuation`
                # is line-based and would stall); see `_byte_continuation`.
                out.update(_byte_continuation(path, content, start_byte or 0)
                           if "\n" not in content
                           else _read_continuation(path, content))
            return out
        view = _line_view(text, start_line, end_line, scan_capped=scan_capped)
        content = view.pop("content")
        if len(content) > max_bytes:
            # Keep the byte budget honest AND line-aligned: cut at the last
            # newline that still fits, never mid-line.
            cut = content.rfind("\n", 0, max_bytes)
            content = content[:cut + 1] if cut > 0 else content[:max_bytes]
            view["truncated"] = True
            # 8cfb173d462b: the byte cut shortened what actually came back, so the
            # window's own `returned_lines`/`end_line` now OVERSTATE it. Recompute
            # them from the borrowed content, then hand the real resume point so a
            # follow-up `start_line=…` continues without guessing.
            complete = content.count("\n")
            view["returned_lines"] = complete
            view["end_line"] = view["start_line"] + max(0, complete - 1)
            view.update(_read_continuation(path, content, view["start_line"]))
        view["content"] = content
        view["bytes"] = len(content)
        return view

    # 2027-01-01 (mandate fsread-imageview): an IMAGE is NOT a text read — the vision
    # door (`image.view` -> `agent._vision_delivery`) is the ONE truth for pixels, so
    # this tool must never answer it with a docio/OCR transcription. docio stays for
    # DOCUMENTS below; the image branch mirrors `image.view`'s result shape.
    if start_byte is None and _is_image_read(path):
        _remember_read(path)
        # The result MIRRORS `image.view` (tools/promoted/image.py): the harness
        # attaches the pixels to this turn through `agent._vision_delivery`, the ONE
        # subroutine an attachment, a prose path and the tool all use. The
        # `observation` carries the absolute path, so the agent loop's observation
        # door (`agent._inject_vision_blocks`) delivers the pixels exactly as it does
        # for a chat attachment — no second delivery implementation here.
        return {"ok": True, "path": path, "image": True,
                "recommend_visual": True, "backend": "host", "sandboxed": False,
                "exit_code": 0,
                "observation": ("looking at image %s — fs.read returns NO transcription "
                                "of an image: the harness attaches its pixels to this "
                                "turn through the same door as a chat attachment (the "
                                "`image.view` tool is the explicit door for the same "
                                "pixels). Base your description on the pixels only."
                                % path)}
    # JAG-490: a PDF/DOCX attached to the chat is a PATH the model is told to read.
    # Decoding its bytes as UTF-8 returned binary garbage, so binary DOCUMENTS go
    # through the same extractor the knowledge base uses.
    try:
        from longrun.memory import docio as _docio
    except Exception:  # noqa: BLE001
        _docio = None
    if _docio is not None and start_byte is None and _docio.supported(path):
        res = _docio.extract(path, max_kb=max(1024, max_bytes // 1024))
        text = res.get("text") or ""
        if not text:
            # A document with no extractable text is an honest failure, never an
            # invented reading. (An IMAGE never reaches here: it returned above.)
            return {"ok": False, "path": path,
                    "error": "no extractable text: %s" % (res.get("engine") or "?"),
                    "engine": res.get("engine"),
                    "recommend_visual": res.get("recommend_visual"),
                    "exit_code": 1}
        shaped = _window(text)
        shaped.update({"bytes": len(shaped["content"])})
        _remember_read(path)
        return {"ok": True, "path": path, "engine": res.get("engine"),
                "quality": res.get("quality"), "backend": "host", "sandboxed": False,
                "exit_code": 0, **shaped}
    if want_range:
        # A range may live far past the byte prefix, so scan further — bounded.
        size = os.path.getsize(path)
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(FS_LINE_SCAN_MAX_BYTES)
        shaped = _window(text, scan_capped=size > FS_LINE_SCAN_MAX_BYTES)
        _remember_read(path)
        return {"ok": True, "path": path, "backend": "host", "sandboxed": False,
                "exit_code": 0, **shaped}
    if start_byte is not None:
        # 2026-12-30 (operator, session telegram): a BYTE offset is the ONLY
        # resume a newline-free file can use — `_read_continuation` is line-based
        # and would hand back the SAME `next_start_line`, so the rest was
        # unreachable and the file read as truncated though it was complete on
        # disk. Read in BINARY so `start_byte` is a true byte offset and
        # `max_bytes` stays a byte budget.
        with open(path, "rb") as f:
            f.seek(start_byte)
            raw = f.read(max_bytes)
            more = bool(f.read(1))
        content = raw.decode("utf-8", errors="replace")
        _remember_read(path)
        out = {"ok": True, "path": path, "content": content, "bytes": len(content),
               "truncated": more, "backend": "host", "sandboxed": False, "exit_code": 0}
        if more:
            out.update(_byte_continuation(path, content, start_byte))
        return out
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read(max_bytes)
        more = f.read(1)
    _remember_read(path)
    out = {"ok": True, "path": path, "content": content, "bytes": len(content),
           "truncated": bool(more),
           "backend": "host", "sandboxed": False, "exit_code": 0}
    if more:
        # A newline-free chunk cannot resume by LINE: `_read_continuation` would
        # return the SAME `next_start_line` and the model could never reach the
        # rest. Fall to the BYTE resume (2026-12-30, operator session telegram).
        out.update(_byte_continuation(path, content, 0)
                   if "\n" not in content
                   else _read_continuation(path, content))
    return out


def _journal(run_id, path, before, after, action):
    """JAG-127: record the pre-image so the UI can diff and undo. Never raises.

    Returns the recorded entry (`{ok, add, del, action, ts}`) so the tool result
    can carry `ts`: the transcript's diff then opens THAT one edit, never the
    whole file's change (operator rule; the whole-file diff is the Source
    Control panel's).
    """
    try:
        from longrun.tools import edits
        return edits.record(run_id, path, before, after, action)
    except Exception:  # noqa: BLE001 — the journal must never break a write
        return None


def _edit_ref(jr):
    """The `data.edit` payload a tool result carries for the transcript card.

    A NO-CHANGE edit (the search text matched nothing) is NOT a failure and must
    still reach the UI: with no ref the transcript card rendered "edited" over an
    empty diff and no +A/−D stat, which reads as "the edit vanished". The journal
    still refuses to STORE it (there is no pre-image to undo), so the ref is
    synthesized from that refusal's own numbers and tagged `noop` — a zero-diff
    row that says WHY there is nothing to show.
    """
    if not isinstance(jr, dict):
        return None
    if jr.get("ok"):
        return {"ts": jr.get("ts"), "add": jr.get("add", 0), "del": jr.get("del", 0),
                "action": jr.get("action")}
    if jr.get("reason") == "no change" and jr.get("ts") is not None:
        # `ts` is the KEY the transcript opens the diff by (`edits.diff(..., at=ts)`),
        # so a refusal that carries no ts was not produced by the journal and there
        # is nothing to reference — stay None rather than paint an unopenable row.
        return {"ts": jr.get("ts"), "add": 0, "del": 0,
                "action": jr.get("action"), "noop": True}
    return None


def _with_edit(res, jr):
    """Attach the journal ref to a tool result whenever one can be painted.

    Merges into an existing `data` instead of replacing it: fields a later step
    puts there (verify report, diagnostics) must survive the edit marker.

    2026-12-13 (operator): the tool RESULT also carries the RESOLVED path the
    journal keyed the entry by — ABSOLUTE when the edit happened in a worktree.
    Forward it too, so the transcript card opens THAT entry: `args.path` is the
    model's (often relative) argument, which the journal may not carry verbatim,
    so the card's diff resolved it by a tail match and rebuilt a context-only,
    zero-change diff of the wrong entry.
    """
    ref = _edit_ref(jr)
    data = res.get("data")
    if not isinstance(data, dict):
        data = {}
    if ref:
        data["edit"] = ref
    if isinstance(res.get("path"), str) and res["path"]:
        data["path"] = res["path"]
    if data:
        res["data"] = data
    return res


def _verify_edit(tool, path, snap, res, args, run_id):
    """JAG-131: 'apply-only-if-green' on fs.write/fs.edit.

    If the verifier is active, it runs the verification command in the sandbox: if
    it fails, the change is rolled back (to the pre-image) and `res` becomes
    a failure with the check error. Never blocks on internal exceptions.
    """
    try:
        from longrun.plan import verify as _v
    except Exception:  # noqa: BLE001
        return res
    # F3 (Aider direction): the zero-config syntax gate runs FIRST — a file
    # that does not even parse never reaches the operator's verify command.
    try:
        gated, _grep = _v.syntax_gate(tool, path, snap, res)
        if _grep.get("ran") and not _grep.get("green", True):
            return gated
    except Exception:  # noqa: BLE001 — the gate must never break a write
        pass
    try:
        if not _v.should_verify(tool, path):
            return res
    except Exception:  # noqa: BLE001
        return res
    workspace = args.get("workspace") if isinstance(args, dict) else None
    try:
        out, report = _v.verify(tool, path, snap, res, workspace=workspace,
                               run_id=run_id)
    except Exception as e:  # noqa: BLE001 — the verifier must never break a write
        return res
    try:
        from longrun.core import server
        server.publish("verify.run", run=run_id, tool=tool, path=path, **report)
    except Exception:  # noqa: BLE001
        pass
    return out


def _fs_write(args, run_id):
    spec = registry.tool_spec("fs.write")
    roots = spec["roots"]
    path, err = registry.resolve_path(str(args.get("path", "")), roots,
                                      base=args.get("workspace"),
                                      session=(args.get("_session") or run_id))
    if err:
        return {"ok": False, "error": err}
    from longrun.tools import matrix_guard
    ok_mw, err_mw = matrix_guard.check_write_allowed(path)
    if not ok_mw:
        return {"ok": False, "exit_code": 126, "error": err_mw, "path": path}
    # J53 dirty-checkout guard: no NEW file at the workspace root (deliveries
    # go to .longrun/scratch/). Operator/architect/telegram turns exempt.
    _caller = str(run_id or "")
    _exempt = (_caller == "architect" or _caller.startswith("architect_")
               or _caller == "telegram")
    if not _exempt:
        _root = os.path.abspath(args.get("workspace") or os.getcwd())
        from longrun.util import fswrite as _fw_guard
        if not _fw_guard.guard_new_root_write(path, _root):
            return {"ok": False, "exit_code": 126, "path": path,
                    "error": ("refusing a NEW file at the workspace root (%s): "
                              "deliveries/reports go to .longrun/scratch/ "
                              "(J53 dirty-checkout guard)" % path)}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    content = str(args.get("content", ""))
    append = bool(args.get("append"))
    existed = os.path.isfile(path)
    if existed and not append:
        # Same stale-view guard as fs.edit: an overwrite based on a read that the
        # disk has since moved past would silently drop whatever landed in between.
        stale = _stale_refusal(path, args)
        if stale is not None:
            return stale
    before = ""
    if existed:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            before = f.read()
    # 2026-11-05: an overwrite is ATOMIC (unique temp + os.replace) so a crash
    # mid-write cannot leave a half file; `write_text` itself keeps the target's
    # mode (v1446), so no manual capture/restore is needed here. `append` stays a
    # plain append by definition (it cannot truncate what it adds to).
    if append:
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)
    else:
        write_text(path, content)
    after = (before + content) if append else content
    _jr = _journal(run_id, path, before, after, "modified" if existed else "created")
    res = _with_edit({"ok": True, "path": path, "bytes": len(content), "append": append,
                      "backend": "host", "sandboxed": False, "exit_code": 0}, _jr)
    return _verify_edit("fs.write", path, {"exists": existed, "content": before},
                        res, args, run_id)


def _fs_edit(args, run_id):
    """Surgical edit: replace exact search text with replacement text."""
    spec = registry.tool_spec("fs.edit")
    path, err = registry.resolve_path(str(args.get("path", "")), spec["roots"],
                                      base=args.get("workspace"),
                                      session=(args.get("_session") or run_id))
    if err:
        return {"ok": False, "error": err}
    from longrun.tools import matrix_guard
    ok_mw, err_mw = matrix_guard.check_write_allowed(path)
    if not ok_mw:
        return {"ok": False, "exit_code": 126, "error": err_mw, "path": path}
    if not os.path.isfile(path):
        res = {"ok": False, "error": "no such file: %s" % path}
        hint = _missing_path_hint(path)
        if hint:
            res["hint"] = hint
        return res
    stale = _stale_refusal(path, args)
    if stale is not None:
        return stale
    rows, row_err = _edit_rows(args)
    if row_err:
        return {"ok": False, "path": path, "error": row_err}
    if not rows:
        return {"ok": False, "path": path,
                "error": "nothing to edit: pass search+replace, or edits=[{search, replace}]"}
    cap = ctx_limits.limit("fs_edit_max_edits")
    if len(rows) > cap:
        return {"ok": False, "path": path,
                "error": ("%d edits in one call, cap is %d "
                          "(config/tools.yaml -> limits: fs_edit_max_edits): split the "
                          "batch" % (len(rows), cap))}
    with open(path, "r", encoding="utf-8") as f:
        try:
            content = f.read()
        except UnicodeDecodeError:
            # 2026-11-05: decoding with errors="replace" substituted U+FFFD for
            # every undecodable byte and the edit wrote that back — a silent
            # corruption of any latin-1/binary file. Editing text is the contract,
            # so refuse and name the two honest routes instead.
            return {"ok": False, "path": path,
                    "error": ("%s is not valid UTF-8 (binary or a legacy encoding). "
                              "fs.edit rewrites the whole file, so editing it would "
                              "corrupt it: use python.run for a byte-level change, or "
                              "fs.write with the full text if re-encoding is intended."
                              % path)}
    # An optional line window: the search text is matched ONLY inside lines
    # start_line..end_line of the current file, so a huge file can be patched
    # without the model having to hold (or restate) the whole text.
    windowed = args.get("start_line") not in (None, "") or args.get("end_line") not in (None, "")
    if windowed:
        split = _edit_window(content, args.get("start_line"), args.get("end_line"))
        if split is None:
            return {"ok": False, "path": path,
                    "error": ("bad window: start_line=%r end_line=%r (1-based, "
                              "start <= end)" % (args.get("start_line"),
                                                 args.get("end_line")))}
        head, body, tail, first, last = split
    else:
        head, body, tail, first, last = "", content, "", 1, content.count("\n") + 1
    new_body, counts, _bad, _healed = _apply_edits(body, rows)
    if new_body is None:
        where = (" (inside lines %d-%d)" % (first, last)) if windowed else ""
        return {"ok": False, "path": path, "error": "%s%s" % (counts, where)}
    new = head + new_body + tail
    total = sum(counts)
    if args.get("dry_run"):
        res = {"ok": True, "dry_run": True, "path": path, "edits": len(counts),
               "replacements": total, "per_edit": counts, "window": [first, last],
               "bytes_before": len(content), "bytes_after": len(new),
               "backend": "host", "sandboxed": False, "exit_code": 0}
        if _healed:
            res["healed"] = True
        return res
    # 2026-11-05: ATOMIC write (unique temp + os.replace); the old direct write
    # truncated the target first, so a crash mid-write left a half file. The file
    # keeps its mode — `write_text` now preserves it itself (v1446), so 0755
    # scripts are no longer reset to 0644.
    write_text(path, new)
    _jr = _journal(run_id, path, content, new, "modified")
    res = _with_edit({"ok": True, "path": path, "replacements": total, "per_edit": counts,
                      "edits": len(counts), "window": [first, last],
                      "bytes_before": len(content), "bytes_after": len(new),
                      "backend": "host", "sandboxed": False, "exit_code": 0}, _jr)
    if total == 0:
        # The call succeeded (nothing failed), but nothing CHANGED: the search
        # text did not match, so the file on disk is byte-identical. `ok: true`
        # alone let a caller believe its edit landed — the operator saw a card
        # that said "edited" over an untouched file. Say it in the result.
        res["changed"] = False
        res["noop"] = True
        res["note"] = ("no change: the search text was not found%s, so the file "
                       "was not modified (0 replacements)"
                       % (" inside lines %d-%d" % (first, last) if windowed else ""))
    else:
        res["changed"] = True
    if _healed:
        # 2026-12-31 (tool-efficiency): the exact `search` was NOT in the file;
        # ONE unambiguous whitespace/blank-line re-anchor matched it, so the edit
        # landed on a near-miss rather than a byte-exact block. Say so.
        res["healed"] = True
    return _verify_edit("fs.edit", path, {"exists": True, "content": content},
                        res, args, run_id)


# ------------------------------------------------------------------ git ------

def _git(args, run_id):
    # 2026-12-06: the structured `git.<verb>` reads route here through the
    # namespace fallback (`git.status` injects action="status"); the raw runner
    # stays the default.
    act = str(args.get("action") or "run").strip().lower()
    if act != "run":
        return _git_structured(act, args, run_id)
    raw = str(args.get("args", "")).strip()
    try:
        argv = shlex.split(raw)
    except ValueError as e:
        return {"ok": False, "error": "bad git args: %s" % e}
    if not argv:
        return {"ok": False, "error": "empty git args"}
    cwd = args.get("cwd") or args.get("workspace") or REPO
    # JAG-431r4b: a relative `cwd` resolved against the SERVER process cwd —
    # inconsistent with the shell tool (which resolves against the session
    # workspace) and surprising in production where the server is launched from
    # a different directory than the user. Mirror the shell: relative -> REPO.
    if not os.path.isabs(str(cwd)):
        cwd = os.path.join(REPO, str(cwd))
    if not os.path.isdir(cwd):
        return {"ok": False, "error": "cwd not found: %s" % cwd}
    # JAG-510: `git checkout/restore/rm/apply/...` writes working-tree files, so
    # the same Nucleous write-target gate as the shell tool must run first —
    # otherwise this tool is a second front door into `src/longrun/`.
    from longrun.tools import matrix_guard
    ok_git, err_git = matrix_guard.check_shell_command("git " + raw, cwd=cwd)
    if not ok_git:
        return {"ok": False, "exit_code": 126, "error": err_git,
                "backend": "host(git)", "sandboxed": False}
    t0 = time.time()
    import subprocess
    # Pinned identity (never inherited): the toolhost injects its own unless the
    # caller overrides per-command — the raw runner is the agent's commit path.
    _git_env = dict(os.environ, GIT_AUTHOR_NAME="jagones84",
                    GIT_AUTHOR_EMAIL="alabard84@hotmail.com",
                    GIT_COMMITTER_NAME="jagones84",
                    GIT_COMMITTER_EMAIL="alabard84@hotmail.com")
    try:
        p = subprocess.run(["git"] + argv, cwd=cwd, capture_output=True, text=True,
                           timeout=25, env=_git_env)
        return {"ok": p.returncode == 0, "exit_code": p.returncode,
                "stdout": p.stdout, "stderr": p.stderr, "cwd": cwd,
                "duration_ms": int((time.time() - t0) * 1000),
                "backend": "host(git)", "sandboxed": False}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "git failed: %s" % e, "exit_code": 1}


def _git_structured(verb, args, run_id):
    """The structured `git.<verb>` reads — the Source panel over the SAME backend.

    2026-12-06: ONE implementation with the WebUI (`core/repogit.py`) — the agent
    reads what the panel draws, and the checkout passes the SAME kind of fence the
    panel's `_git_target` applies: the session workspace, a root of the tool's
    `roots`, or a linked worktree of one. These verbs are READS; writes stay with
    `git.run` and its approval policy (stage/commit/push are never duplicated
    here — a second write door would be a second policy surface).
    """
    from longrun.core import repogit
    spec = registry.tool_spec("git." + verb) or {}
    bases = []
    for b in (spec.get("roots") or ["."]):
        b = os.path.expanduser(str(b))
        b = b if os.path.isabs(b) else os.path.join(REPO, b)
        b = os.path.realpath(b)
        if b not in bases:
            bases.append(b)
    ws = os.path.realpath(str(args.get("workspace") or REPO))
    if ws not in bases:
        bases.insert(0, ws)

    def _fence(raw):
        raw = str(raw or "").strip() or ws
        path = raw if os.path.isabs(raw) else os.path.join(REPO, raw)
        root = repogit.toplevel(path)
        real = os.path.realpath(root) if root else ""
        if not real:
            return None, {"ok": False, "is_repo": False,
                          "error": "not a git repository: %s" % raw}
        for b in bases:
            if real == b or real.startswith(b + os.sep) or b.startswith(real + os.sep):
                return real, None
        # A LINKED worktree of a fenced repository is a valid target (the same
        # admission `_git_target` makes for the panel).
        for b in bases:
            if real in repogit.worktree_paths(b):
                return real, None
        return None, {"ok": False, "is_repo": False,
                      "error": "repository outside the session workspace/roots: %s" % raw}

    def _i(key, default):
        try:
            return int(args.get(key) or default)
        except (TypeError, ValueError):
            return default

    def _b(key):
        v = args.get(key)
        if isinstance(v, bool):
            return v
        return str(v or "").strip().lower() in ("1", "true", "yes", "on")

    def _tri(key):
        """True/False/None — the tri-state `worktree_add.create` (None = create when missing)."""
        v = args.get(key)
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            return v
        return str(v).strip().lower() in ("1", "true", "yes", "on")

    if verb == "compare":
        # `refs` (2+) compares a SET of refs of ONE repository (GitLens' Search &
        # Compare, N-up): each vs the checkout's own line plus every PAIR. Plain
        # `a`/`b` still compares two checkouts (or two branches of one). The
        # operator's `instructions`/`messages` (or `mode:"ai"`) add ONE reviewer
        # analysis OVER the comparison — the message refines the analysis.
        instr = (args.get("messages") if args.get("messages") is not None
                 else args.get("instructions"))
        ai = bool(instr) or str(args.get("mode") or "").strip().lower() == "ai"
        if args.get("refs"):
            raw = args.get("refs")
            refs = raw if isinstance(raw, list) else str(raw or "").split(",")
            refs = [str(r).strip() for r in refs if str(r).strip()]
            root, err = _fence(args.get("repo") or args.get("a"))
            if err:
                return err
            if ai:
                return repogit.compare_ai(root, refs=refs, instructions=instr,
                                          model=args.get("model"))
            return repogit.compare_refs(root, refs, base=args.get("base") or None)
        ra, err = _fence(args.get("a"))
        if err:
            return err
        rb, err = _fence(args.get("b"))
        if err:
            return err
        if ai:
            return repogit.compare_ai(ra, repo_b=rb, ref_a=args.get("aref") or None,
                                      ref_b=args.get("bref") or None,
                                      instructions=instr, model=args.get("model"))
        return repogit.compare(ra, rb, ref_a=args.get("aref"), ref_b=args.get("bref"))

    root, err = _fence(args.get("repo"))
    if err:
        return err
    if verb == "status":
        return repogit.status(root)
    if verb == "log":
        return repogit.log(root, limit=_i("limit", repogit.MAX_LOG), skip=_i("skip", 0))
    if verb == "diff":
        da, db = args.get("a"), args.get("b")
        if da or db:
            fa, err = _fence(da)
            if err:
                return err
            fb, err = _fence(db)
            if err:
                return err
            da, db = fa, fb
        return repogit.diff(root, path=args.get("path") or None,
                            staged=str(args.get("staged") or "").lower() in ("1", "true", "yes"),
                            sha=str(args.get("sha") or "").strip() or None,
                            a=da or None, b=db or None)
    if verb == "branches":
        return repogit.branches(root)
    if verb == "tags":
        return repogit.tags(root, limit=_i("limit", repogit.MAX_LOG))
    if verb == "worktrees":
        # The OWNERSHIP table, not just the list: owner + alive + dirty + drift, so
        # an agent can decide HANDS-OFF vs ADOPT without a second probe (2026-12-07).
        try:
            from longrun.core import events as _ev
            _alive = _ev.active_sessions()
        except Exception:  # noqa: BLE001 — liveness is best-effort, never fatal
            _alive = None
        rep = repogit.worktrees_report(root, alive_sids=_alive)
        # 2026-12-08 (operator: *"i sporchi (non committati localmente) … voglio vedere
        # … ed avere come tool usabile dagli agenti"*): `dirty:true` narrows the SAME
        # table to the trees holding UNCOMMITTED files — work no ref shows, so it must
        # be seen and finished before the tree is pruned. No second implementation.
        if _b("dirty"):
            rep["worktrees"] = [w for w in rep["worktrees"] if w.get("dirty")]
            rep["dirty_only"] = True
        rep["root"] = root
        return rep
    if verb == "unmerged":
        # 2026-12-08: the branches carrying work NOT in the checkout's line — the SAME
        # `repogit.unmerged_branches` the Source panel reads, same default (the
        # checkout's own branch), so the tool and the panel can never disagree.
        return repogit.unmerged_branches(root, args.get("base") or None)
    if verb == "conflicts":
        # 2026-12-08 (operator: GitLens' *"Conflicts Detected"*): is a merge / rebase /
        # cherry-pick / revert PAUSED here, on which files, and the one-line summary to
        # relay — the SAME `repogit.history_state` the panel and the harness notice read.
        return repogit.history_state(root)
    if verb == "notes":
        # 2026-12-08: the agent notes under `refs/notes/longrun` — one target, or EVERY
        # note with the branches pointing at it, so a decision is discovered, not guessed.
        return repogit.notes(root, args.get("target") or None)
    if verb == "note_add":
        return repogit.note_add(root, args.get("target"), args.get("text"),
                                replace=_b("replace"))
    if verb == "salvage":
        # 2026-12-08 (operator): recover the UNCOMMITTED work a NON-RUNNING session left in
        # its worktree — commit it on that branch with a recovery message + a NOTE so
        # ANOTHER agent reviews before merge (never a silent merge of unread WIP).
        iu = _tri("include_untracked")
        return repogit.salvage_worktree(root, args.get("path"),
                                        reason=args.get("reason"),
                                        include_untracked=True if iu is None else iu)
    if verb == "sweep":
        # 2026-12-08: housekeeping as ONE tool ANY agent may run — prune the CLEAN worktrees
        # whose branch is already MERGED (never main/dirty/locked/unmerged, never a
        # DETACHED tree with a live owner; a clean MERGED tip is pruned even when its
        # session has a turn in flight elsewhere — `alive` names the session, not the tree).
        return repogit.sweep_worktrees(root, dry_run=_b("dry_run"))
    # 2026-12-07: the branch/worktree LIFECYCLE writes — the SAME repogit backend
    # the Source panel drives, so the agent and the panel do ONE thing (never a
    # second implementation). These mutate refs/the working tree; `classify` asks
    # for approval via the `_SUBTOOL_GATES` rows.
    if verb == "branch_create":
        return repogit.branch_create(root, args.get("name"), base=args.get("base"))
    if verb == "branch_delete":
        return repogit.branch_delete(root, args.get("name"), force=_b("force"))
    if verb == "branch_rename":
        return repogit.branch_rename(root, args.get("name"), args.get("new_name"),
                                     force=_b("force"))
    if verb == "branch_switch":
        return repogit.switch(root, args.get("name"), create=_b("create"))
    if verb == "worktree_add":
        # `session=run_id`: the creating session is recorded in the owner registry, so
        # `git.worktrees` can name the owner of a tree whose PATH carries no session
        # (`~/.config/superpowers/worktrees/<project>/<branch>`) instead of `null`.
        return repogit.worktree_add(root, args.get("name"), path=args.get("path"),
                                    create=_tri("create"), base=args.get("base"),
                                    session=run_id)
    if verb == "worktree_remove":
        return repogit.worktree_remove(root, args.get("path"), force=_b("force"))
    if verb == "worktree_prune":
        return repogit.worktree_prune(root)
    if verb == "fork":
        return repogit.fork(root, base=args.get("base"), branch=args.get("name"),
                            path=args.get("path"), session=run_id)
    if verb == "worktree_lock":
        return repogit.worktree_lock(root, args.get("path"), reason=args.get("reason"))
    if verb == "worktree_unlock":
        return repogit.worktree_unlock(root, args.get("path"))
    if verb == "tag_create":
        return repogit.tag_create(root, args.get("name"), ref=args.get("ref"),
                                  message=args.get("message"), force=_b("force"))
    if verb == "tag_delete":
        return repogit.tag_delete(root, args.get("name"))
    if verb == "tag_push":
        return repogit.tag_push(root, args.get("name"))
    if verb == "cherry_pick":
        return repogit.cherry_pick(root, args.get("sha"), mainline=args.get("mainline"))
    if verb == "revert":
        return repogit.revert(root, args.get("sha"), no_commit=_b("no_commit"))
    if verb == "reset":
        return repogit.reset(root, args.get("ref"), mode=args.get("mode") or "mixed",
                             force=_b("force"))
    if verb == "review":
        raw = args.get("shas")
        shas = raw if isinstance(raw, list) else str(raw or "").split(",")
        shas = [str(s).strip() for s in shas if str(s).strip()]
        # 2026-12-07: `scope="working"` reviews the UNCOMMITTED working changes (no
        # shas needed); default "commits" reviews the selection range.
        working = str(args.get("scope") or "").strip().lower() == "working"
        if not working and not shas:
            return {"ok": False,
                    "error": "review needs `shas` (commits) or `scope:\"working\"` "
                             "(uncommitted changes)"}
        # `messages` = the operator's one-or-more review instructions (list); it is
        # kept alongside `instructions` so an agent can specialize the review too.
        instr = args.get("messages") if args.get("messages") is not None else args.get("instructions")
        mode = str(args.get("mode") or "review").strip().lower()
        if mode == "orient":
            return repogit.review_orient(root, shas, instructions=instr,
                                         model=args.get("model"), working=working)
        if mode == "ai":
            return repogit.review_ai(root, shas, instructions=instr,
                                     model=args.get("model"), working=working)
        if working:
            return repogit.review_working(root)
        return repogit.review(root, shas)
    return {"ok": False, "error": "unknown git action %r" % verb}


# ----------------------------------------------------------------- http ------

def http_route(url, allow_hosts, approvals_full):
    """Where `http.fetch` may go: ('allow' | 'public' | 'deny', host).

    The allow-list is a capability boundary, not an approval gate — which is why
    `approvals.mode=full` alone used to leave `api.github.com` unreachable
    ("host not in allow_hosts [127.0.0.1, localhost]", live 2026-10-31, where the
    model then wasted turns on curl). FULL means the operator already said
    "never ask", so an unlisted host is served by the SAME SSRF-guarded public
    reader the `web`/`browser` tools use (private/loopback/link-local still
    blocked). Any other mode keeps the strict list — a restricted mode must not
    silently widen the network reach.
    """
    ok, host = _host_allowed(url, allow_hosts)
    if ok:
        return "allow", host
    if approvals_full or not allow_hosts:
        return "public", host
    return "deny", host


def _http_fetch(url, allow_hosts, max_bytes, method="GET"):
    ok, host = _host_allowed(url, allow_hosts)
    if not ok:
        # The allow-list is a security boundary and stays: what was missing was
        # the way OUT of it. Told only "not in allow_hosts", the model gave up on
        # the file and used a page reader instead (measured 2026-10-30).
        return None, ("host %r not in allow_hosts %s — this tool only reaches the "
                      "configured hosts; use web.fetch for the public internet"
                      % (host, allow_hosts))
    req = urllib.request.Request(url, method=method,
                                 headers={"User-Agent": "Longrun/0.2 (+harness)"})
    t0 = time.time()
    try:
        with _opener(lambda u: _host_allowed(u, allow_hosts)).open(req, timeout=15) as resp:
            body = resp.read(max_bytes).decode("utf-8", "replace")
            return {"status": resp.status, "body": body, "host": host,
                    "duration_ms": int((time.time() - t0) * 1000)}, None
    except Exception as e:  # noqa: BLE001
        return None, "fetch failed: %s" % e


def _http(args, run_id):
    spec = registry.tool_spec("http")
    url = str(args.get("url", ""))
    max_bytes = int(args.get("max_bytes", 32768))
    route, host = http_route(url, spec["allow_hosts"], registry.approvals_full())
    if route == "deny":
        return {"ok": False, "backend": "host(http)", "sandboxed": False,
                "error": ("host %r is not in this tool's allow_hosts %s — either "
                          "use web.fetch for the public internet, or select "
                          "approvals.mode=full (which lifts this list)"
                          % (host, spec["allow_hosts"]))}
    if route == "public":
        pub, perr = _web_fetch(url, max_bytes)
        if perr:
            return {"ok": False, "error": perr, "backend": "host(http/public)",
                    "sandboxed": False}
        body = _truncate(pub["text"], 8192)
        if pub.get("soft_404"):
            # 5094b4b513d5: the public reader reached a DIFFERENT page. Keep the bytes
            # (they may be useful) but do not report a clean HTTP 200 success.
            return {"ok": False, "exit_code": 1, "soft_404": True,
                    "error": ("soft-404: requested %s, the server served %s"
                              % (url, pub.get("final_url") or "?")),
                    "stdout": ("HTTP 200 (%s, public reader)\n"
                               "[!] SOFT-404: requested %s, the server served %s\n%s"
                               % (pub.get("host") or host, url,
                                  pub.get("final_url") or "?", body)),
                    "stderr": "", "status": 200, "bytes": len(pub["text"]),
                    "backend": "host(http/public)", "sandboxed": False}
        return {"ok": True, "exit_code": 0,
                "stdout": "HTTP 200 (%s, public reader)\n%s"
                          % (pub.get("host") or host, body),
                "stderr": "", "status": 200, "bytes": len(pub["text"]),
                "backend": "host(http/public)", "sandboxed": False}
    data, err = _http_fetch(url, spec["allow_hosts"], max_bytes,
                            args.get("method", "GET"))
    if err:
        return {"ok": False, "error": err, "backend": "host(http)", "sandboxed": False}
    body = _truncate(data["body"], 8192)
    return {"ok": True, "exit_code": 0, "stdout": "HTTP %s (%s)\n%s" % (
        data["status"], data["host"], body), "stderr": "",
        "status": data["status"], "bytes": len(data["body"]),
        "duration_ms": data["duration_ms"], "backend": "host(http)", "sandboxed": False}


def _browser(args, run_id):
    spec = registry.tool_spec("browser")
    if not spec["enabled"]:
        return {"ok": False, "error": "browser tool is disabled (set enabled: true in config/tools.yaml)"}
    url = str(args.get("url", ""))
    allow = list(spec["allow_hosts"] or [])
    if allow:
        # A non-empty list keeps the strict allow-list behaviour.
        data, err = _http_fetch(url, allow, int(args.get("max_bytes", 32768)))
    else:
        # Fix6: an empty allow-list used to reject EVERY host, so the tool was
        # dead even when enabled. Empty now means public internet only, fetched
        # through the SSRF-guarded reader (private/loopback/link-local stay
        # blocked, same model as the `web` tool).
        pub, perr = _web_fetch(url, int(args.get("max_bytes", 32768)))
        if perr:
            return {"ok": False, "error": perr,
                    "backend": "host(browser)", "sandboxed": False}
        data, err = {"status": 200, "body": pub["text"], "host": pub["host"],
                     "final_url": pub.get("final_url"),
                     "soft_404": pub.get("soft_404")}, None
    if err:
        return {"ok": False, "error": err, "backend": "host(browser)", "sandboxed": False}
    html = data["body"]
    text = _strip_html(html)
    if data.get("soft_404"):
        # 5094b4b513d5: the same reader as `web.fetch` — a redirect target is not the
        # requested page and must not be returned as a clean success.
        return {"ok": False, "exit_code": 1, "soft_404": True,
                "stdout": ("[!] SOFT-404: requested %s, the server served %s\n%s"
                           % (url, data.get("final_url") or "?", _truncate(text, 8192))),
                "error": ("soft-404: requested %s, the server served %s"
                          % (url, data.get("final_url") or "?")),
                "status": data["status"], "bytes": len(html),
                "backend": "host(browser)", "sandboxed": False}
    return {"ok": True, "exit_code": 0, "stdout": _truncate(text, 8192), "stderr": "",
            "status": data["status"], "bytes": len(html), "backend": "host(browser)",
            "sandboxed": False, "note": "lightweight HTML->text extractor, not a headless browser"}


# ------------------------------------------------------------------ web ------

_WEB_UA = "Mozilla/5.0 (X11; Linux aarch64) Longrun/0.7 (+harness)"


def _secret(name):
    """Env var, falling back to the repo .env (the one Settings > Keys writes)."""
    from longrun.model import keys as _keys
    return _keys.read_secret(name) or None


# Attributes that make an element INVISIBLE to a reader but still parsed into the
# text a model sees. `\shidden` cannot match `aria-hidden` (the char before
# "hidden" is `-`, not whitespace) and `class="hidden"` (a quote) is untouched.
_HIDDEN_ATTR = (r"\shidden(?=[\s=/>])"
                r"|aria-hidden\s*=\s*[\"']?true\b"
                r"|style\s*=\s*[\"'][^\"']*display\s*:\s*none\b")
# Zero-width + bidi embeddings/overrides + word joiners + BOM: invisible glue a
# page can use to smuggle a token past a reader (prompt-injection vector).
_ZERO_WIDTH = "[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"


def _strip_html(s):
    s = re.sub(r"(?is)<(script|style|noscript|nav|header|footer|aside|form)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?is)<template[^>]*>.*?</template>", " ", s)
    s = re.sub(r"(?is)<([a-z][\w:-]*)\b[^>]*(?:%s)[^>]*>.*?</\1\s*>" % _HIDDEN_ATTR, " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&quot;", '"'),
                 ("&#x27;", "'"), ("&#39;", "'"), ("&lt;", "<"), ("&gt;", ">")):
        s = s.replace(a, b)
    s = re.sub(_ZERO_WIDTH, "", s)
    return re.sub(r"\s+", " ", s).strip()


def _public_host(url):
    """SSRF guard for `web`: only public http(s) hosts are reachable.

    JAG-431r4b: a hostname-based URL (e.g. `evil.example.com`) passed the
    textual check, then `urlopen` resolved it at fetch time to a private
    IP — classic DNS rebind / name-smuggle bypass. Resolve the name NOW
    and reject any private/loopback address it points at.
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:  # noqa: BLE001
        return False, "unparseable url"
    if parsed.scheme not in ("http", "https"):
        return False, "only http/https is allowed"
    host = parsed.hostname or ""
    if not host:
        return False, "no host in url"
    if host.lower() in ("localhost", "localhost.localdomain"):
        return False, "localhost is not allowed"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, "private/loopback address %s is not allowed" % host
    except ValueError:
        # JAG-431r4b: DNS name -> resolve it and reject any private/loopback
        # record. Catches `internal.cdn.example` pointing at 10.x.
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            return False, "dns resolution failed: %s" % e
        for fam, *_rest, sockaddr in infos:
            try:
                ip = ipaddress.ip_address(sockaddr[0])
            except ValueError:
                continue
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False, "host %s resolves to private/loopback %s" % (host, sockaddr[0])
    return True, host


# --- web: stable hit ids, URL identity, per-query options --------------------

_WEB_IDS = {}
_WEB_IDS_LOCK = threading.Lock()


def _web_ids(run_id, count):
    """Hand out the next `count` citation ids for this run ([w1]…[wN]).

    Ids are monotonic per `run_id` (= the session id the chat loop passes), not
    per call: `_web` has no turn context, and a per-call `w1…wN` would make two
    search calls in ONE turn hand out two different `w1` — a citation the UI
    could not resolve. The counter therefore never resets; a `sessions.reset`
    keeps the numbering going instead of colliding with fresh ids.
    """
    key = str(run_id or "shared")
    count = max(0, int(count or 0))
    with _WEB_IDS_LOCK:
        start = int(_WEB_IDS.get(key) or 1)
        _WEB_IDS[key] = start + count
    return ["w%d" % (start + i) for i in range(count)]


def _web_host(url):
    try:
        return (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _web_norm_url(url):
    """Identity of a hit for de-duplication: host + path (query/fragment dropped)."""
    try:
        p = urllib.parse.urlsplit(str(url or ""))
        return ((p.hostname or "").lower() + ((p.path or "/").rstrip("/") or "/"))
    except Exception:  # noqa: BLE001
        return str(url or "")


def _web_opts(args):
    """Normalise the per-query options once, so every provider maps the same dict."""
    def _int(key):
        try:
            return max(1, int(args.get(key)))
        except (TypeError, ValueError):
            return None

    def _domains(key):
        raw = args.get(key) or []
        if isinstance(raw, str):
            raw = [raw]
        return [str(d).strip() for d in raw if str(d).strip()][:10]

    depth = str(args.get("search_depth") or "").strip().lower()
    return {"days": _int("days"),
            "include_domains": _domains("include_domains"),
            "exclude_domains": _domains("exclude_domains"),
            "search_depth": depth if depth in ("basic", "advanced") else ""}


def _web_domain_ops(query, opts):
    """Include/exclude domains for the engines that only understand operators."""
    inc = (opts or {}).get("include_domains") or []
    exc = (opts or {}).get("exclude_domains") or []
    if inc:
        query += " (" + " OR ".join("site:%s" % d for d in inc) + ")"
    for d in exc:
        query += " -site:%s" % d
    return query


def _search_tavily(query, n, opts=None):
    """Tavily provider: keyed API search. Raises when the key is absent.

    Raising (instead of returning None) is what lets `web_search` name the
    reason a provider produced nothing — `None` used to mean both "no key" and
    "no hits", so a dead key was indistinguishable from an empty result set.
    """
    tav = _secret("TAVILY_API_KEY")
    if not tav:
        raise RuntimeError("missing TAVILY_API_KEY")
    opts = opts or {}
    body = {"api_key": tav, "query": query, "max_results": n}
    if opts.get("days"):
        body["days"] = opts["days"]
    if opts.get("search_depth"):
        body["search_depth"] = opts["search_depth"]
    if opts.get("include_domains"):
        body["include_domains"] = opts["include_domains"]
    if opts.get("exclude_domains"):
        body["exclude_domains"] = opts["exclude_domains"]
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request("https://api.tavily.com/search", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    res = [{"title": it.get("title", ""), "url": it.get("url", ""),
            "snippet": _strip_html(it.get("content", ""))[:300]}
           for it in (data.get("results") or [])]
    return res or None


def _search_brave(query, n, opts=None):
    """Brave provider: keyed API search. Raises when the key is absent."""
    brave = _secret("BRAVE_API_KEY")
    if not brave:
        raise RuntimeError("missing BRAVE_API_KEY")
    opts = opts or {}
    u = ("https://api.search.brave.com/res/v1/web/search?q="
         + urllib.parse.quote(_web_domain_ops(query, opts)) + "&count=%d" % n)
    days = opts.get("days")
    if days:
        # Brave only understands coarse buckets, so the exact day count degrades
        # to the smallest bucket that still contains it.
        u += "&freshness=" + ("pd" if days <= 1 else
                              ("pw" if days <= 7 else ("pm" if days <= 31 else "py")))
    req = urllib.request.Request(u, headers={"Accept": "application/json",
                                             "X-Subscription-Token": brave})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    res = [{"title": it.get("title", ""), "url": it.get("url", ""),
            "snippet": _strip_html(it.get("description", ""))[:300]}
           for it in ((data.get("web") or {}).get("results") or [])]
    return res or None


def _search_duckduckgo(query, n, opts=None):
    """DuckDuckGo provider: keyless HTML scrape, the last-resort fallback."""
    u = ("https://html.duckduckgo.com/html/?q="
         + urllib.parse.quote(_web_domain_ops(query, opts)))
    req = urllib.request.Request(u, headers={"User-Agent": _WEB_UA,
                                             "Accept-Language": "it,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=25) as r:
        html = r.read(500000).decode("utf-8", "replace")
    links = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
    res = []
    for i, (href, title) in enumerate(links[:n]):
        if "uddg=" in href:
            found = re.search(r"uddg=([^&]+)", href)
            if found:
                href = urllib.parse.unquote(found.group(1))
        res.append({"title": _strip_html(title), "url": href,
                    "snippet": _strip_html(snips[i])[:300] if i < len(snips) else ""})
    return res or None


def _parse_bing_rss(xml, n):
    """Results out of Bing's RSS form (`<item><title/><link/><description/>`).

    Split out of the provider so the parser is testable without the network: the
    feed is the only input it has.
    """
    res = []
    for item in re.findall(r"<item>(.*?)</item>", xml or "", re.S)[:n]:
        title = re.search(r"<title>(.*?)</title>", item, re.S)
        link = re.search(r"<link>(.*?)</link>", item, re.S)
        desc = re.search(r"<description>(.*?)</description>", item, re.S)
        url = (link.group(1) if link else "").replace("&amp;", "&").strip()
        if not url.startswith("http"):
            continue
        res.append({"title": _strip_html(title.group(1)) if title else "",
                    "url": url,
                    "snippet": _strip_html(desc.group(1))[:300] if desc else ""})
    return res


def _search_bing(query, n, opts=None):
    """Bing RSS: the keyless resort that still answers.

    Measured 2026-11-01 from the DGX: BOTH DuckDuckGo endpoints answer every query
    with a 14 kB bot page (67 `anomaly` markers, zero `result__a` anchors), so the
    keyless path of `web.search` had been silently returning nothing — and inside the
    GAIA sandbox, which carries no Tavily/Brave key, that is the ONLY path. Bing's
    `&format=rss` form returns a 5 kB feed of real links from the same host; its HTML
    page hands back `ck/a` redirect wrappers that `web.fetch` cannot follow.
    """
    u = ("https://www.bing.com/search?q=%s&format=rss&count=%d"
         % (urllib.parse.quote_plus(_web_domain_ops(query, opts or {})), max(1, n)))
    req = urllib.request.Request(u, headers={"User-Agent": _WEB_UA})
    with urllib.request.urlopen(req, timeout=25) as r:
        xml = r.read(400000).decode("utf-8", "replace")
    return _parse_bing_rss(xml, n) or None


def web_search(query, n, providers=None, opts=None):
    """One tool, explicit ordered fall-through chain (93774768badc).

    Tavily/Brave when a key is present, then the keyless engines. `providers`
    overrides the configured order (researchcfg.search_providers); unknown names are
    ignored, a dead provider never kills the search, and Bing stays the LAST resort
    so a keyless install still has one engine that answers (2026-11-01).

    2026-11-16: returns `(results, engine, notes)`. `notes` names every engine
    that produced nothing and WHY — a missing key, a timeout, a bot page, or a
    genuinely empty result set — so the failure the model sees is diagnosable.
    """
    n = max(1, min(int(n or 5), 10))
    if not str(query or "").strip():
        return None, "empty query", [("query", "empty")]
    if providers is None:
        try:
            from longrun.research import researchcfg as _rc
            providers = _rc.search_providers()
        except Exception:  # noqa: BLE001
            providers = ["tavily", "brave", "duckduckgo"]
    fns = {"tavily": (_search_tavily, "tavily"),
           "brave": (_search_brave, "brave"),
           "duckduckgo": (_search_duckduckgo, "duckduckgo"),
           "bing": (_search_bing, "bing")}
    order = [str(p).strip().lower() for p in (providers or [])]
    order = [p for p in order if p in fns]
    if not order:
        order = ["tavily", "brave", "duckduckgo"]
    if "bing" not in order:
        # Not a configured provider: the last resort, never a preference.
        order.append("bing")
    last_engine, notes = "no results", []
    for name in order:
        fn, engine = fns[name]
        try:
            res = fn(query, n, opts)
        except Exception as e:  # noqa: BLE001 — a dead provider falls through
            notes.append((engine, str(e)[:120] or e.__class__.__name__))
            last_engine = engine
            continue
        if res:
            return res, engine, notes
        notes.append((engine, "0 hits"))
        last_engine = engine
    return [], last_engine, notes


def _web_search_many(queries, n, max_total, opts, providers=None):
    """Fan several queries out in parallel, then merge in QUERY order, de-duped.

    Parallelism is capped at 4 so a keyless engine is not hammered; the whole
    fan-out has a 25 s wall clock. A query that misses the clock is reported as
    `partial` instead of silently vanishing.
    """
    groups = {q: {"query": q, "engine": "", "results": []} for q in queries}
    notes, partial, seen = [], False, set()
    ex = ThreadPoolExecutor(max_workers=max(1, min(4, len(queries))))
    futs = {ex.submit(web_search, q, n, providers, opts): q for q in queries}
    try:
        for fut in as_completed(futs, timeout=25):
            q = futs[fut]
            try:
                res, engine, note = fut.result()
            except Exception as e:  # noqa: BLE001
                res, engine, note = [], "", [(q, str(e)[:120])]
            groups[q]["engine"] = engine if engine != "no results" else ""
            for r in res or []:
                key = _web_norm_url(r.get("url"))
                if key and key not in seen:
                    seen.add(key)
                    groups[q]["results"].append(r)
            notes.extend(note)
            if sum(len(g["results"]) for g in groups.values()) >= max_total:
                break
    except (TimeoutError, FutureTimeoutError):
        partial = True
        notes.append(("chain", "wall clock 25s"))
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    ordered, total = [], 0
    for q in queries:
        g = groups[q]
        room = max_total - total
        if room <= 0:
            partial = True
            break
        if len(g["results"]) > room:
            g["results"] = g["results"][:room]
            partial = True
        total += len(g["results"])
        ordered.append(g)
    return ordered, notes, partial


def _web_data(payload):
    """Cap the structured payload the UI stores and the event bus keeps.

    `publish()` writes every event payload verbatim to `events.db` and
    `save_session` re-writes the whole session JSON per card, so a 30-hit payload
    would cost twice. Snippets are trimmed first; URLs are never dropped.
    """
    payload = dict(payload or {})
    try:
        blob = json.dumps(payload, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return {"action": payload.get("action")}
    if len(blob) <= 6000:
        return payload
    for limit in (240, 160, 80, 0):
        for g in payload.get("groups") or []:
            for r in g.get("results") or []:
                r["snippet"] = str(r.get("snippet") or "")[:limit]
        try:
            blob = json.dumps(payload, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            break
        if len(blob) <= 6000:
            return payload
    for g in payload.get("groups") or []:
        g["results"] = (g.get("results") or [])[:5]
    return payload


_DATA_URL = re.compile(r"\.(csv|tsv|json|jsonl|xml|txt|yaml|yml|md|parquet)$", re.I)


def _raw_alternative(url):
    """The `raw` form of a file URL, when the host serves one (github blob)."""
    m = re.match(r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/(?:blob|raw)/"
                 r"([^/]+)/(.+)$", url)
    if m:
        return ("https://raw.githubusercontent.com/%s/%s/%s/%s"
                % (m.group(1), m.group(2), m.group(3), m.group(4)))
    return ""


def _same_target(requested, final):
    """True when `final` is the SAME page as `requested` (query/fragment ignored).

    5094b4b513d5: a soft-404 is a redirect or a catch-all page whose PATH is not the
    one asked for. A scheme change (http->https) or a query string is benign; a
    different host or path is not.
    """
    if not final:
        return True
    try:
        a, b = urllib.parse.urlsplit(requested), urllib.parse.urlsplit(final)
    except Exception:  # noqa: BLE001 — an unparseable URL is not a soft-404 proof
        return True
    if not a.hostname or not b.hostname:
        return True
    return ((a.hostname or "").lower() == (b.hostname or "").lower()
            and (a.path or "/").rstrip("/") == (b.path or "/").rstrip("/"))


def _reader_source(text):
    """The `URL Source:` line a page reader may prepend, or None."""
    for line in (text or "").splitlines()[:30]:
        match = re.match(r"^\s*URL\s+Source:\s*(\S+)\s*$", line, re.I)
        if match:
            return match.group(1)
    return None


def _web_page(requested, final, text, via, host):
    """One fetched page, with the redirect/soft-404 verdict attached."""
    soft = not _same_target(requested, final)
    return {"url": requested, "final_url": final or requested, "text": text,
            "via": via, "host": host, "soft_404": bool(soft),
            "redirected_to": (final or requested) if soft else None}


def _web_fetch(url, max_bytes):
    """Readable page text: try the keyless r.jina.ai reader, else direct HTML->text.

    A DATA file is never sent to the page reader: the reader renders a PAGE, so
    `.../blob/master/apparel.csv` came back as markdown with the CSV fields
    mashed into one paragraph, and the turn concluded that the row it needed was
    absent while the raw file contained it (measured 2026-10-30). For a
    data-looking URL the bytes are fetched directly, and if the server answers
    with HTML the observation says so and names the raw URL to ask for.
    """
    if not re.match(r"^https?://", url):
        url = "https://" + url
    ok, host = _public_host(url)
    if not ok:
        return None, host
    # f103ce67d18b: every redirect hop is re-checked by the same guard — a public host
    # could otherwise answer `302 Location: http://127.0.0.1:…` and the guard
    # would never see the second URL.
    _open = _opener(_public_host).open
    if _DATA_URL.search(url.split("?")[0].split("#")[0]):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _WEB_UA})
            with _open(req, timeout=25) as r:
                final = r.geturl() or url
                raw = r.read(max_bytes).decode("utf-8", "replace")
            if raw.strip() and not raw.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
                return _web_page(url, final, raw, "direct", host), None
            raw_url = _raw_alternative(url)
            return None, ("the server answered with an HTML PAGE, not the data file "
                          "%s — ask for the raw URL%s and fetch that instead"
                          % (url, (": " + raw_url) if raw_url else ""))
        except Exception as e:  # noqa: BLE001
            return None, "fetch failed: %s" % e
    try:
        req = urllib.request.Request("https://r.jina.ai/" + url,
                                     headers={"User-Agent": _WEB_UA})
        with _open(req, timeout=30) as r:
            text = r.read(max_bytes).decode("utf-8", "replace")
        if text.strip():
            # 5094b4b513d5: the reader may name the page it served; compare it when it does.
            return _web_page(url, _reader_source(text) or url, text, "jina", host), None
    except Exception:  # noqa: BLE001
        pass
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _WEB_UA})
        with _open(req, timeout=25) as r:
            final = r.geturl() or url
            raw = r.read(max_bytes).decode("utf-8", "replace")
        return _web_page(url, final, _strip_html(raw), "direct", host), None
    except Exception as e:  # noqa: BLE001
        return None, "fetch failed: %s" % e


def _web(args, run_id):
    """Harness-native public-internet tool: search (1–4 queries) + fetch (1–5 URLs).

    Read-only. The model-facing `stdout` keeps its numbered-text shape, so no
    prompt regresses; the `data` payload is what the WebUI renders (hit rows,
    engine, timings, citation ids) and never reaches the model prompt.
    """
    action = (args.get("action") or "search").strip().lower()
    t0 = time.time()
    if action in ("fetch", "get", "read"):
        return _web_open(args, t0)
    if action in ("deep_search", "deepsearch", "deep", "research"):
        return _web_deep_search(args, run_id, t0)
    return _web_search_call(args, run_id, t0)


def _web_deep_search(args, run_id, t0=None):
    """Deep WEB RESEARCH: plan → rounds of search+read → cited summary.

    2026-12-03 (operator: *"è un deep search"*): `web.search` returns 300-char
    snippets and `web.fetch` reads ONE page; a broad question ("which skill is
    best online?") therefore cost the agent many hand-run turns and it judged on
    snippets. This action reuses the shipped `research` executor
    (`longrun.research.run`: shallow=1 / medium=2 / deep=3 rounds of search, read
    each page, import into a knowledge notebook, then a CITED summary from the
    research model) and exposes it to the AGENT, which until now could only reach
    it through `POST /api/knowledge/research`.
    """
    t0 = t0 or time.time()
    query = str(args.get("query") or args.get("q") or "").strip()
    if not query:
        return {"ok": False, "error": "query required for action=deep_search",
                "backend": "host(web)", "sandboxed": False}
    notebook = str(args.get("notebook") or "default").strip() or "default"
    # Validate the target BEFORE spending rounds: the executor reaches the notebook
    # only at import time, so a typo used to burn every search+fetch and return
    # "imported 0 sources". A refusal that names the available notebooks is cheaper.
    try:
        from longrun.memory import knowledge as _kb0
        _ids, _names = [], set()
        for _nb in (_kb0.list_notebooks() or []):
            if _nb.get("id"):
                _ids.append(str(_nb["id"]))
                _names.add(str(_nb["id"]).lower())
            if _nb.get("name"):
                _names.add(str(_nb["name"]).lower())
        if notebook.lower() not in _names:
            return {"ok": False, "error": ("no such notebook %r; available: %s"
                                           % (notebook, ", ".join(sorted(_ids)) or "none")),
                    "backend": "host(web)", "sandboxed": False}
    except Exception:  # noqa: BLE001 — a notebook probe must never block the tool
        pass
    depth = str(args.get("depth") or "medium").strip().lower()
    if depth not in ("shallow", "medium", "deep"):
        depth = "medium"
    try:
        n = int(args.get("max_results") or 5)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(n, 10))
    try:
        max_rounds = int(args.get("max_rounds") or 4)
    except (TypeError, ValueError):
        max_rounds = 4
    max_rounds = max(1, min(max_rounds, 6))
    try:
        from longrun.research import executor as _rs
        res = _rs.run(query, notebook=notebook, depth=depth, n=n,
                      max_rounds=max_rounds)
    except Exception as e:  # noqa: BLE001 — a research failure is an observation
        return {"ok": False, "exit_code": 1, "stderr": str(e),
                "error": "deep_search failed: %s" % str(e)[:300],
                "backend": "host(web)", "sandboxed": False,
                "duration_ms": int((time.time() - t0) * 1000)}
    res = res if isinstance(res, dict) else {}
    sources = res.get("sources") or []
    summary = res.get("summary") or ""
    warning = res.get("warning") or ""
    lines = ["deep_search: %s  [%s, %d round(s), %d source(s) → notebook %r]"
             % (query, depth, int(res.get("rounds") or 0),
                len(sources), notebook)]
    for i, s in enumerate(sources, start=1):
        title = (s.get("title") or s.get("url") or "").strip()
        url = (s.get("url") or "").strip()
        lines.append("[s%d] %s\n   %s" % (i, title, url or (s.get("ref") or "")))
    if summary:
        lines.append("\nSummary:\n" + str(summary))
    if warning:
        lines.append("\n[!] " + str(warning))
    ok = bool(res.get("ok")) and bool(sources)
    return {"ok": ok, "exit_code": 0 if ok else 1, "stderr": "",
            "stdout": _truncate("\n".join(lines), 32768),
            "sources": sources, "summary": summary, "rounds": res.get("rounds"),
            "notebook": notebook, "depth": depth,
            "data": _web_data({"action": "deep_search", "query": query,
                               "depth": depth, "notebook": notebook,
                               "sources": sources,
                               "rounds": res.get("rounds")}),
            "duration_ms": int((time.time() - t0) * 1000),
            "backend": "host(web)", "sandboxed": False}


def _web_open(args, t0):
    """Fetch one URL or several (`urls`, max 5) in parallel."""
    raw = args.get("urls")
    if raw is None:
        raw = [args.get("url") or args.get("query") or ""]
    if isinstance(raw, str):
        raw = [raw]
    urls = [str(u).strip() for u in raw if str(u).strip()][:5]
    if not urls:
        return {"ok": False, "error": "url required for action=fetch",
                "backend": "host(web)", "sandboxed": False}
    try:
        mb = int(args.get("max_bytes") or 16384)
    except (TypeError, ValueError):
        mb = 16384
    mb = max(1024, min(mb, 65536))

    got = {}
    if len(urls) == 1:
        got[urls[0]] = _web_fetch(urls[0], mb)
    else:
        ex = ThreadPoolExecutor(max_workers=min(4, len(urls)))
        try:
            futs = {ex.submit(_web_fetch, u, mb): u for u in urls}
            for fut in as_completed(futs, timeout=45):
                u = futs[fut]
                try:
                    got[u] = fut.result()
                except Exception as e:  # noqa: BLE001
                    got[u] = (None, "fetch failed: %s" % e)
        except (TimeoutError, FutureTimeoutError):
            pass
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    pages, chunks, hard_ok = [], [], False
    for u in urls:
        data, err = got.get(u) or (None, "not fetched (wall clock)")
        if err or not data:
            msg = str(err or "fetch failed")[:200]
            pages.append({"url": u, "ok": False, "error": msg})
            chunks.append("## %s\n[error] %s" % (u, msg))
            continue
        text = str(data.get("text") or "")
        soft = bool(data.get("soft_404"))
        if not soft:
            hard_ok = True
        pages.append({"url": data.get("url") or u, "ok": True,
                      "via": data.get("via"), "host": data.get("host"),
                      "bytes": len(text), "final_url": data.get("final_url"),
                      "soft_404": soft,
                      "redirected_to": data.get("redirected_to")})
        if soft:
            # 5094b4b513d5: the content is the redirect target, not the requested page.
            # It is kept (the operator may want it) but never as a clean success.
            chunks.append("## %s (%s, %d bytes)\n[!] SOFT-404: requested %s, "
                          "the server served %s\n%s"
                          % (data.get("url") or u, data.get("via"), len(text),
                             data.get("url") or u, data.get("final_url") or "?", text))
        else:
            chunks.append("## %s (%s, %d bytes)\n%s"
                          % (data.get("url") or u, data.get("via"), len(text), text))
    first = next((p for p in pages if p.get("ok") and not p.get("soft_404")), {})
    out = {"ok": hard_ok, "exit_code": 0 if hard_ok else 1, "stderr": "",
           "stdout": _truncate("\n\n".join(chunks), 65536),
           "data": _web_data({"action": "fetch", "pages": pages,
                              "duration_ms": int((time.time() - t0) * 1000)}),
           "duration_ms": int((time.time() - t0) * 1000),
           "soft_404": any(p.get("soft_404") for p in pages),
           "backend": "host(web)", "sandboxed": False}
    if len(urls) == 1:
        out["url"] = first.get("url") or (pages[0].get("url") if pages else urls[0])
        out["via"] = first.get("via")
    if not hard_ok:
        bits = []
        for page in pages:
            if page.get("soft_404"):
                bits.append("%s: soft-404 (the server served %s)"
                            % (page.get("url"), page.get("final_url") or "?"))
            else:
                bits.append("%s: %s" % (page.get("url"),
                                        page.get("error") or "fetch failed"))
        out["error"] = "; ".join(bits)[:400]
    return out


def _web_search_call(args, run_id, t0):
    """Search one query or several (`queries`, max 4) and return hits with ids."""
    raw = args.get("queries")
    if raw is None:
        raw = [args.get("query") or ""]
    if isinstance(raw, str):
        raw = [raw]
    queries = [str(q).strip() for q in raw if str(q).strip()][:4]
    if not queries:
        return {"ok": False, "error": "query required for action=search",
                "backend": "host(web)", "sandboxed": False}
    try:
        n = int(args.get("max_results") or 5)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(n, 10))
    try:
        max_total = int(args.get("max_total") or 15)
    except (TypeError, ValueError):
        max_total = 15
    max_total = max(1, min(max_total, 30))
    try:
        groups, notes, partial = _web_search_many(
            queries, n, max_total, _web_opts(args))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "search failed: %s" % e,
                "backend": "host(web)", "sandboxed": False}
    total = sum(len(g["results"]) for g in groups)
    engines = [g["engine"] for g in groups if g["engine"]]
    engine = ",".join(sorted(set(engines))) if engines else "none"
    if not total:
        chain = ", ".join("%s(%s)" % (p, r) for p, r in notes) or "no provider"
        return {"ok": False,
                "error": ("no results for %s — chain: %s"
                          % ("; ".join(queries), chain))[:400],
                "engine": engine,
                "data": _web_data({"action": "search", "groups": groups,
                                   "notes": notes, "partial": partial,
                                   "duration_ms": int((time.time() - t0) * 1000)}),
                "backend": "host(web)", "sandboxed": False}
    ids = _web_ids(run_id, total)
    lines, i = [], 0
    for g in groups:
        if len(queries) > 1:
            lines.append("query: %s  [%s]" % (g["query"], g["engine"] or "?"))
        for r in g["results"]:
            r["id"] = ids[i]
            i += 1
            r["host"] = _web_host(r.get("url"))
            r["provider"] = g["engine"]
            lines.append("[%s] %s\n   %s\n   %s"
                         % (r["id"], r.get("title", ""), r.get("url", ""),
                            r.get("snippet", "")))
    flat = [r for g in groups for r in g["results"]]
    return {"ok": True, "exit_code": 0, "stderr": "", "engine": engine,
            "count": total, "stdout": _truncate("\n".join(lines), 8192),
            "results": flat,
            "data": _web_data({"action": "search", "engine": engine,
                               "groups": groups, "notes": notes,
                               "partial": partial,
                               "duration_ms": int((time.time() - t0) * 1000)}),
            "duration_ms": int((time.time() - t0) * 1000),
            "backend": "host(web)", "sandboxed": False}


def _skills(args, run_id):
    """Skills registry: list, SEARCH, read, audit or retire a SKILL.md."""
    from longrun.memory import skills as skills_mod
    action = str(args.get("action", "list"))
    if action == "read":
        name = str(args.get("name", ""))
        got = skills_mod.get_skill(name)
        if got is None:
            avail = ", ".join(s["name"] for s in skills_mod.list_skills())
            return {"ok": False, "error": "skill %r not found; available: %s"
                    % (name, avail), "stdout": "", "stderr": ""}
        content = got.pop("content")
        # HA-2 (lot H): an OPEN is the one signal a skill has; it goes to the
        # shared attribution ledger, so "never opened" is measurable later.
        skills_mod.note_opened(name)
        return {"ok": True, "exit_code": 0, "stdout": content, "stderr": "",
                "skill": got, "backend": "host", "sandboxed": False}
    if action in ("search", "find"):
        # JAG-198: progressive discovery — find the ONE relevant skill by keyword
        # without loading the whole (large) library into context.
        q = str(args.get("query") or args.get("q") or "").strip()
        if not q:
            return {"ok": False, "error": "query required for action=search",
                    "stdout": "", "stderr": ""}
        try:
            limit = int(args.get("limit") or 10)
        except (TypeError, ValueError):
            limit = 10
        hits = skills_mod.search_skills(q, limit=limit,
                                        semantic=args.get("semantic"))
        # RSI-G-2: a search SHOWS these skills (injected, not used) — the other
        # half of "opened != shown" in the shared attribution ledger.
        skills_mod.note_retrieved([h.get("name") for h in hits])
        body = "\n".join("  %s :: %s" % (h["name"], (h["description"] or h["title"] or "")[:120])
                         for h in hits) or "  (no match — try action=list)"
        stdout = ("%d skill(s) matching %r (read one with action=read):\n%s"
                  % (len(hits), q, body))
        return {"ok": True, "exit_code": 0, "stdout": stdout, "stderr": "",
                "count": len(hits), "matches": [h["name"] for h in hits],
                "backend": "host", "sandboxed": False}
    if action in ("audit", "health", "dupes"):
        # JAG-203: read-only health report of the skill library (duplicates,
        # missing descriptions, oversized SKILL.md). Never deletes anything.
        rep = skills_mod.audit_skills()
        lines = ["%d skills | %d duplicate-description group(s) | %d near-duplicate "
                 "name pair(s) | %d missing description | %d oversized (SKILL.md>20KB) "
                 "| %d suspicious (content screen) | %d no trigger cue "
                 "| %d broken link(s) | %d link loop(s)"
                 % (rep["count"], len(rep["duplicate_descriptions"]),
                    len(rep["near_duplicate_names"]), len(rep["missing_description"]),
                    len(rep["oversized"]), len(rep.get("suspicious") or []),
                    len(rep.get("no_trigger") or []),
                    len(rep.get("broken_links") or []),
                    len(rep.get("link_loops") or []))]
        for _bl in (rep.get("broken_links") or [])[:6]:
            lines.append("  broken link: %s" % _bl)
        for _ll in (rep.get("link_loops") or [])[:6]:
            lines.append("  link loop: %s" % _ll)
        for _d, _ns in list(rep["duplicate_descriptions"].items())[:6]:
            lines.append("  same description: %s" % ", ".join(_ns))
        for _pair in rep["near_duplicate_names"][:6]:
            lines.append("  near names: %s" % " ~ ".join(_pair))
        if rep["missing_description"]:
            lines.append("  no description: %s" % ", ".join(rep["missing_description"][:8]))
        for _s in (rep.get("suspicious") or [])[:6]:
            _fs = _s.get("findings") or []
            _plain = sum(1 for h in _fs if h.get("context") != "quoted")
            _kinds = ", ".join(sorted({h.get("kind") for h in _fs}))
            lines.append("  suspicious: %s [%s] %d plain / %d quoted"
                         % (_s.get("name"), _kinds, _plain, len(_fs) - _plain))
        if rep.get("no_trigger"):
            lines.append("  no trigger cue (hard to select): %s"
                         % ", ".join((rep.get("no_trigger") or [])[:10]))
        return {"ok": True, "exit_code": 0, "stdout": "\n".join(lines), "stderr": "",
                "count": rep["count"], "report": rep, "backend": "host", "sandboxed": False}
    if action == "install":
        # 2026-12-13: the Settings ▸ Skills "install" (zip upload) was WebUI-only.
        # The SAME two backend writers are exposed here — `install_skill_file` (a
        # SKILL.md body) and `install_zip` (a zip on disk) — so no install path
        # exists that the operator can use but the agent cannot.
        content = args.get("content")
        path = args.get("path")
        if content:
            name = str(args.get("name") or "").strip()
            if not name:
                return {"ok": False, "error": "name required with content",
                        "exit_code": 1, "stdout": "", "stderr": "",
                        "backend": "host", "sandboxed": False}
            res = skills_mod.install_skill_file(args.get("category") or "created",
                                                name, content)
        elif path:
            try:
                with open(str(path), "rb") as f:
                    data = f.read()
            except OSError as e:
                return {"ok": False, "error": "cannot read zip: %s" % e,
                        "exit_code": 1, "stdout": "", "stderr": "",
                        "backend": "host", "sandboxed": False}
            res = skills_mod.install_zip(data, name=args.get("name"),
                                         overwrite=bool(args.get("overwrite")))
        else:
            return {"ok": False, "error": "give content+name or path to a .zip",
                    "exit_code": 1, "stdout": "", "stderr": "",
                    "backend": "host", "sandboxed": False}
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "install failed",
                    "exit_code": 1, "stdout": "", "stderr": "",
                    "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "stderr": "",
                "stdout": "installed skill at %s" % res.get("path"),
                "path": res.get("path"), "backend": "host", "sandboxed": False}
    if action == "retire":
        # RSI-G-3: the learning loop installed skills but never retired one.
        # A machine-created skill that was NEVER OPENED and is older than the
        # bar is moved aside (skills/_retired/ + ledger), never deleted; the
        # default is a dry run, so a model cannot remove a skill by accident.
        from longrun.util import skills_miner
        days = args.get("days")
        if days is not None:
            try:
                days = int(days)
            except (TypeError, ValueError):
                return {"ok": False, "error": "days must be an integer",
                        "exit_code": 1, "stdout": "", "stderr": "",
                        "backend": "host", "sandboxed": False}
        rep = skills_miner.retire_unused_skills(
            days=days, dry_run=not bool(args.get("confirm")))
        if not rep.get("ok"):
            return {"ok": False, "error": rep.get("error") or "retire failed",
                    "exit_code": 1, "stdout": "", "stderr": "",
                    "backend": "host", "sandboxed": False}
        names = rep.get("candidates") or []
        head = ("%d %s skill(s) never opened for %d+ days%s"
                % (len(names), rep.get("category"), rep.get("days"),
                   " (dry run — pass confirm=true to retire them)"
                   if rep.get("dry_run") else ""))
        lines = [head] + ["  %s" % n for n in names] if names else [head + ": none"]
        for r in rep.get("removed") or []:
            lines.append("  retired %s -> %s" % (r["name"], r.get("retired_to"))
                         if r.get("ok") else
                         "  FAILED %s :: %s" % (r["name"], r.get("error")))
        return {"ok": True, "exit_code": 0, "stdout": "\n".join(lines), "stderr": "",
                "dry_run": bool(rep.get("dry_run")), "candidates": names,
                "removed": rep.get("removed") or [], "backend": "host", "sandboxed": False}
    skills = skills_mod.list_skills()
    lines = []
    cats = {}
    for s in skills:
        cats.setdefault(s["category"], []).append(s)
    for cat in sorted(cats):
        lines.append("[%s]" % cat)
        for s in cats[cat]:
            lines.append("  %s :: %s" % (s["name"], (s["description"] or s["title"])[:120]))
    stdout = ("%d skills from %s (read one with the skills tool, "
              "action=read):\n%s" % (len(skills), skills_mod.SKILLS_DIR,
                                       "\n".join(lines)))
    return {"ok": True, "exit_code": 0, "stdout": stdout, "stderr": "",
            "count": len(skills), "backend": "host", "sandboxed": False}


def self_tool(args, run_id):
    """v0.5 self-knowledge: paths, config, docs, systemd state, extension recipe.

    JAG-426: `action` (default "info") adds DYNAMIC self-diagnosis with no new
    tool name and no PMC dependency — diagnose | logs | context | tools |
    diagnostics (the exact Settings report, filterable by code/source).
    """
    import subprocess as sp
    # d76702ab754e: the router address has ONE reader (`rllm.ROUTER_BASE`, which honours
    # `LONGRUN_ROUTER`) — this report used to re-type the env var and the default.
    from longrun.model.rllm import ROUTER_BASE
    action = str((args or {}).get("action", "info") or "info").strip().lower()
    # JAG-513: `tool`/`query` only make sense for discovery, so passing one is an
    # unambiguous request for it — the model should not have to repeat `action`.
    if (args or {}).get("tool") or (args or {}).get("query"):
        if action in ("info", ""):
            action = "tools"
    # JAG-347: report the LIVE version, not a stale hardcoded string - a wrong
    # self-report is exactly the kind of misleading guidance this review targets.
    try:
        from longrun.core import server as _srv
        _version = str(getattr(_srv, "VERSION", "unknown"))
    except Exception:  # noqa: BLE001
        _version = "unknown"
    info = {"ok": True, "backend": "host", "sandboxed": False, "exit_code": 0,
            "name": "Longrun", "version": _version}
    # S4 (2026-11-01): the static block below (repo_path, data_dir, config paths, docs,
    # service unit, skills_dir, install_skill, mcp, namespaces) is ALREADY in the system
    # prompt (agent.self_summary). Measured on `self.sj {"job":"SJ13"}`: 7 587 chars of
    # output, of which ~1 500 were this block against a ~1 000-char SJ payload — 85% of a
    # diagnostic call was context the model already had, and ten such calls in one session
    # are ~60 KB of transcript. JAG-426 shipped it on every branch "so the model never
    # loses the paths"; the fix keeps that promise with ONE line of pointer instead of a
    # copy: the paths are in `info` (and in the prompt) and nowhere else.
    full = action in ("info", "")
    if full:
        info.update({
            "repo_path": REPO,
            "data_dir": _paths.DATA_DIR,
            "sessions_dir": _paths.SESSIONS_DIR,
            "webui": os.path.join(REPO, "webui"),
            "entrypoint": os.path.join(REPO, "server.py"), "port": 8790,
            "router": ROUTER_BASE,
            "config": {"tools": os.path.join(REPO, "config", "tools.yaml"),
                       "tools_overlay": os.path.join(_paths.DATA_DIR, "tools.overlay.yaml"),
                       "routing": os.path.join(REPO, "config", "routing.yaml"),
                       "mcp_clients": os.path.join(REPO, "config", "mcp_clients.yaml")},
            "docs": {"plan": os.path.join(REPO, "docs", "PLAN.md"),
                     "readme": os.path.join(REPO, "README.md"),
                     "architecture": os.path.join(REPO, "docs", "ARCHITECTURE.md")},
            "service": {"unit": "longrun.service", "scope": "user",
                        "unit_file": os.path.join(REPO, "deploy", "longrun.service"),
                        "restart_cmd": osutil.service_hint()},
            "skills_dir": os.path.join(REPO, "skills"),
            "install_skill": (
                "A skill is a directory with a SKILL.md. Drop/clone it into a "
                "category under skills/ (e.g. skills/ops/<name>/SKILL.md), or symlink "
                "an existing distribution dir: `ln -sfn <source-dir> skills/<cat>`. "
                "Skills are picked up automatically by the `skills` tool (no reload "
                "needed). External MCP servers: add an entry to "
                "config/mcp_clients.yaml with either command+args (stdio) or url "
                "(HTTP); tools are discovered via tools/list and exposed as "
                "<client>__<tool> in the registry. Harness-native tools go in "
                "registry.TOOL_SCHEMAS + tools.py with policy in config/tools.yaml. "
                "Apply with POST /api/tools (reload) or restart: %s."
            ) % osutil.service_hint(),
        })
    # JAG-462: report the EFFECTIVE external MCP surface. Without this, a model asked
    # "what MCP do I have?" read the TRACKED `config/mcp_clients.yaml` (which ships
    # `clients: {}` as an example) and wrongly answered "no external MCP servers are
    # active" while the gateway was connected with 26 tools.
    try:
        from longrun.interop import mcp_client as _mc
        _doc = _mc.load_doc() or {}
        _clients = sorted((_doc.get("clients") or {}).keys())
        try:
            _tools = sorted(t.get("name") for t in (_mc.list_tools() or []) if t.get("name"))
        except Exception:  # noqa: BLE001
            _tools = []
        if full:
            info["mcp"] = {
                "clients": _clients,
                "tools_count": len(_tools),
                "tools_available": _tools[:40],
                "note": ("the tracked config/mcp_clients.yaml holds EXAMPLES; the real "
                         "clients live in the gitignored config/mcp_clients.local.json"),
            }
    except Exception:  # noqa: BLE001 — the self report must never fail on MCP
        pass
    try:
        from longrun.memory import skills as skills_mod
        sk = skills_mod.list_skills()
        if full:
            info["skills"] = {"dir": info["skills_dir"], "count": len(sk),
                              "categories": sorted({s["category"] for s in sk})}
    except Exception as e:  # noqa: BLE001
        if full:
            info["skills"] = {"error": str(e)}
    try:
        if full:
            if osutil.IS_POSIX:
                out = sp.run(["systemctl", "--user", "is-active", "longrun.service"],
                             capture_output=True, text=True, timeout=4).stdout.strip()
                info["service"]["active"] = out or "unknown"
            else:
                info["service"]["active"] = "n/a (no systemd on this host)"
    except Exception:
        if full:
            info["service"]["active"] = "unknown"
    # c20ef6c7c17a: a capability answer also needs WHO is asking. The dispatch contract is
    # `fn(args, run_id)`, so nothing else reaches a handler — but the identity is
    # already decided at the gate (`api_v02.session_scope`, ONE resolver). Read it,
    # never re-derive it: a second resolver would be a second truth about a role.
    sid = str((args or {}).get("session") or run_id or "")
    ident = {"session_id": sid}
    try:
        from longrun.core import api_v02 as _api
        _allow, _role = _api.session_scope(sid)
        ident["role"] = _role
        ident["scope"] = sorted(_allow) if _allow is not None else "unrestricted"
    except Exception:  # noqa: BLE001 — identity must never break the report
        ident["role"], ident["scope"] = None, "unknown"
    try:
        from longrun.agent import agents as _agents
        _rec = _agents.REGISTRY.get(sid) or {}
        ident["agent_id"] = _rec.get("id")
        ident["agent_name"] = _rec.get("name")
    except Exception:  # noqa: BLE001
        ident["agent_id"], ident["agent_name"] = None, None
    try:
        ident["trust"] = _session_trust(sid)
    except Exception:  # noqa: BLE001
        ident["trust"] = None
    info["identity"] = ident
    if full:
        # Round 67 (arXiv:2611.15223 — a control is checked, bypassed or prevented):
        # the guardrail ledger existed at `/api/tools` and nowhere the AGENT could
        # read it. Four counters, no rule text (that lives in the endpoint), so a
        # model told "read what is configured with self.info" can also see how much
        # of the policy has ever been exercised.
        try:
            from longrun.tools import registry as _reg
            _rep = _reg.policy_report() or {}
            info["policy"] = {
                "configured": _rep.get("configured_rules"),
                "fired": _rep.get("fired_rules"),
                "never_fired": len(_rep.get("never_fired") or []),
                # Round 68: of the never-fired rules, the ones NO test proves — the
                # only state that is both unexercised and unproven.
                "unproven": len(_rep.get("never_fired_unproven") or []),
                "retired": len(_rep.get("retired_rules") or []),
                "unknown_args": len(_rep.get("unknown_args") or {}),
                # 903880d4ab55: guardrail regexes that do NOT compile — deny/always_ask
                # fail CLOSED (the whole tool is blocked) and auto_approve fails
                # OPEN. The state that hid the 2026-11-29 `shell.exec` outage.
                "invalid": len(_rep.get("invalid_rules") or []),
                # a391e8df4e3f: shipped guardrail rules the LIVE policy no longer carries
                # (a stale overlay snapshot shadows them). Informational.
                "shadowed": len(_rep.get("shadowed_rules") or []),
                # a8bf7670167c: `proof:` ids that name NO acceptance test — a typo would
                # otherwise mark an unverified rule PROVEN. Named so it is fixed.
                "proof_unresolved": len(_rep.get("proof_unresolved") or []),
                "note": ("a guardrail that never fired is untested unless a test proves it; "
                         "a proof must RESOLVE to a real acceptance test, "
                         "`/api/tools` carries the rule names and their proofs"),
            }
            # faa9ec838044: the terminal (`tools ls`, 2da5bdb179af/0640f1f3befb) names the staged undeclared
            # arguments; the AGENT saw only the COUNT. Add the top ones in a SHORT form
            # (tool + the wrong argument) so the self-report says WHAT the model keeps
            # getting wrong, not just how many. Every staged key starts with
            # `unknown argument '<name>'` (only the "unknown" kind is staged).
            try:
                _ua = _rep.get("unknown_args") or {}
                if _ua:
                    import re as _re
                    _mp = _re.compile(r"^([^:]+):unknown_arg:[^']*'([^']+)'")
                    _top = []
                    for _k in sorted(_ua, key=lambda j: -int((_ua[j] or {}).get("n") or 0)):
                        _m = _mp.match(str(_k))
                        if _m:
                            _top.append("%s %r x%s" % (_m.group(1), _m.group(2),
                                                       int((_ua[_k] or {}).get("n") or 0)))
                        if len(_top) >= 3:
                            break
                    if _top:
                        info["policy"]["unknown_args_top"] = _top
            except Exception:  # noqa: BLE001 — a self-report must never fail on this
                pass
            _inv = _rep.get("invalid_rules") or []
            if _inv:
                print("WARNING: %d guardrail regex(es) do NOT compile — a broken deny "
                      "blocks its whole tool, a broken auto_approve auto-approves: %s"
                      % (len(_inv), ", ".join(str(x) for x in _inv[:5])))
            _sh = _rep.get("shadowed_rules") or []
            if _sh:
                print("WARNING: %d shipped guardrail rule(s) are NOT in the live policy "
                      "(a stale policy overlay may shadow them): %s"
                      % (len(_sh), ", ".join(str(x) for x in _sh[:5])))
            # 3ec509b702fb: the same self-report as the two above — a8bf7670167c NAMES a `proof:` that
            # resolves to no acceptance test, but only the COUNT reached self.info, so the
            # one surface the prompt points the agent at stayed silent about it. The OTHER
            # two report defects warn by name; this one now does too.
            _pu = _rep.get("proof_unresolved") or []
            if _pu:
                print("WARNING: %d guardrail `proof:` id(s) name NO acceptance test — the "
                      "rule counts as UNPROVEN until the id resolves: %s"
                      % (len(_pu), ", ".join(str(x) for x in _pu[:5])))
        except Exception:  # noqa: BLE001 — the self report must never fail on policy
            pass
    if full:
        # 72e626dcba52 (operator): the APPROVALS flags were readable only by opening config
        # files by hand — a tool cannot and must not read the permission layer
        # (tools.overlay.yaml is hard-deny). Report them HERE, from the SAME
        # readers the gates use (matrix_guard.nucleous_write_unlocked +
        # registry.load_config), so the agent interrogates state instead of
        # reading files, and the self-report can never drift from the gates.
        try:
            from longrun.tools import matrix_guard as _mg
            _ap = ((_reg.load_config() or {}).get("approvals") or {})
            info["approvals"] = {
                "mode": _ap.get("mode"),
                "allow_nucleous_write": bool(_mg.nucleous_write_unlocked()),
                "allow_matrix_promote": bool(_ap.get("allow_matrix_promote", False)),
                "matrix_enabled": bool(_ap.get("matrix_enabled", True)),
                "kinds": dict(_ap.get("kinds") or {}),
                "note": ("live values from the SAME readers the gates use "
                         "(matrix_guard + registry); the overlay wins over "
                         "config/tools.yaml"),
            }
        except Exception:  # noqa: BLE001 — the self report must never fail on approvals
            pass
    if full:
        # 2026-11-15: "which model am I?" had no answer in any self surface
        # (`self.diagnose` reports the GLOBAL chat default). ONE derivation
        # (`routing.runtime_facts`), same facts the prompt's runtime line uses.
        try:
            from longrun.model import routing as _routing
            info["llm"] = _routing.runtime_facts(sid)
            # The model that ACTUALLY answered the last turn (a per-call fallback
            # can differ from the pin). Run ledger, not the router: no probe.
            from longrun.model import runmetrics as _rm
            _last = _rm.get(sid) or {}
            if isinstance(info["llm"], dict) and _last:
                info["llm"]["last_run_model"] = _last.get("model")
                info["llm"]["last_run_outcome"] = _last.get("outcome")
        except Exception:  # noqa: BLE001 — self-knowledge must never break the tool
            info["llm"] = None
    try:
        from longrun.tools import diag as _diag
        _scope = ident.get("scope")
        if full:
            info["namespaces"] = _diag.namespaces(_scope if isinstance(_scope, list) else None)
    except Exception as e:  # noqa: BLE001
        if full:
            info["namespaces"] = {"error": str(e)}
    # JAG-426: on-demand dynamic diagnosis. S4 (2026-11-01) made each branch answer with
    # ITS OWN payload: the static block is in the system prompt (`agent.self_summary`) and
    # in `action:"info"`, so repeating it here only inflated the transcript. The pointer
    # below is the whole replacement for that copy.
    if not full:
        info["hint"] = "paths, config, docs and the extension recipe: self.info (also in the system prompt)"
        info["repo_path"] = REPO
    if action not in ("info", ""):
        from longrun.tools import diag as diag_mod
        if action in ("diagnose", "health"):
            # 2026-11-06: ONE health report — live components, host, model path and
            # the settings checks. `llm_probe=False`: the agent asks for state, not
            # for a paid completion; the router reachability probe still runs.
            try:
                from longrun.core import health as _health
                info["diagnose"] = _health.collect(probe=True, llm_probe=False)
            except Exception as exc:  # noqa: BLE001 — diagnosis must degrade
                info["diagnose"] = diag_mod.health()
                info["diagnose"]["error"] = str(exc)
        elif action in ("logs", "log", "history"):
            info["logs"] = diag_mod.log_tail(session=(args or {}).get("session") or run_id,
                                             limit=(args or {}).get("limit") or 100,
                                             kind=(args or {}).get("kind"))
        elif action in ("context", "ctx"):
            info["context"] = diag_mod.context((args or {}).get("session") or run_id)
        elif action in ("tools", "tooling"):
            # 2026-11-24 (operator): ONE search over every discovery surface.
            # `scope` defaults to "tools" (the historical answer); "all" fans out
            # to tools + MCP + skills + plugins, "skills"/"plugins" narrow it.
            _scope = str((args or {}).get("scope") or "tools").strip().lower()
            _q = (args or {}).get("query")
            _lim = (args or {}).get("limit") or 10
            _sem = (args or {}).get("semantic")
            if _scope in ("all", "any", "everything"):
                info["tools"] = diag_mod.search_all(_q, limit=_lim, semantic=_sem)
            elif _scope == "skills":
                info["tools"] = diag_mod.search_all(_q, limit=_lim, kinds=("skill",),
                                                    semantic=_sem)
            elif _scope == "plugins":
                info["tools"] = diag_mod.search_all(_q, limit=_lim, kinds=("plugin",),
                                                    semantic=_sem)
            else:
                # BUG-003: forward every arg the report does not own, so unknown
                # keys come back as ignored_args instead of vanishing.
                _extra = {k: v for k, v in (args or {}).items()
                          if k not in ("action", "tool", "query", "semantic",
                                       "limit", "scope")}
                info["tools"] = diag_mod.tools_report(tool=(args or {}).get("tool"),
                                                      query=_q, semantic=_sem,
                                                      **_extra)
        elif action in ("diagnostics", "settings", "config-check"):
            info["diagnostics"] = diag_mod.settings_report(
                session=(args or {}).get("session") or run_id,
                model=(args or {}).get("model"),
                code=(args or {}).get("code"),
                source=(args or {}).get("source"),
                limit=(args or {}).get("limit") or 50)
        elif action in ("failures", "failure-register", "issues"):
            # Round 21 (Signals, arXiv:2611.04507): the failure REGISTER reads the
            # traces agents actually made — the same (tool, class) grouping the
            # improver ranks by, plus the live session corpus, labelled into
            # families with a severity, a fix and (when one exists) a check.
            from longrun.util import skills_miner as _se
            rep = _se.failure_candidates(
                limit=(args or {}).get("limit") or 10, include_sessions=True,
                since=(args or {}).get("since"))
            info["failures"] = {"runs": rep.get("runs"),
                                "sessions": rep.get("sessions"),
                                "since": rep.get("since"),
                                "issues": rep.get("issues") or [],
                                "classes": rep.get("classes") or []}
            lines = []
            for iss in rep.get("issues") or []:
                # Round 38: a mixed issue counts session cards AND run-record
                # steps — two units that must not hide behind one number — and a
                # runs-only row says it has no session corpus instead of "0
                # session(s)" with no explanation.
                _fs, _fr = (int(iss.get("from_sessions") or 0),
                            int(iss.get("from_runs") or 0))
                _units = (" (%d cards + %d run steps)" % (_fs, _fr)
                          if (_fr and _fs) else "")
                _where = ("run records only, no session corpus"
                          if (_fr and not _fs)
                          else "in %d session(s)" % int(iss.get("sessions") or 0))
                lines.append("[%s] %s · %s — %d%s %s: %s%s%s%s%s" % (
                    iss.get("severity"), iss.get("tool"), iss.get("family"),
                    iss.get("count"), _units, _where, iss.get("action"),
                    (" · %d retried" % int(iss.get("repeats") or 0))
                    if iss.get("repeats") else "",
                    # Round 31: recovery is stated only where the corpus has
                    # order (sessions); a run-record-only row says nothing.
                    # Round 32: a policy refusal keeps the count but is labelled,
                    # because "0/6 recovered" beside a gate reads as breakage.
                    (" · %d/%d later same-tool success%s" % (int(iss.get("recovered") or 0),
                                               int(iss.get("count") or 0),
                                               " (refusal)" if iss.get("refusal")
                                               else ""))
                    if iss.get("recovery_rate") is not None else "",
                    # Round 37 (Who&When Pro): the count now names WHOSE sessions
                    # produced it — the agent axis the register could not answer.
                    (" · who: %s" % ", ".join(
                        "%s %s" % (a.get("id"), int(a.get("count") or 0))
                        for a in (iss.get("agents") or [])[:3]))
                    if iss.get("agents") else "",
                    (" (check: %s)" % iss["check"]) if iss.get("check") else ""))
            # Round 44: a fix is provable only where a check exists — the answer
            # states the coverage of the WHOLE register, not of the shown rows.
            _ch = rep.get("checks") or {}
            if _ch.get("total"):
                # Round 48: "0 say no test covers the family yet" is a sentence
                # written for the mixed case reading badly at full coverage.
                if not int(_ch.get("without_check") or 0):
                    lines.append("(checks: all %d issue(s) name a proving test)"
                                 % int(_ch["total"]))
                else:
                    lines.append("(checks: %d of %d issue(s) name a proving test; %d say "
                                 "no test covers the family yet)"
                                 % (int(_ch.get("with_check") or 0), int(_ch["total"]),
                                    int(_ch.get("without_check") or 0)))
            info["failure_lines"] = lines
        elif action in ("sj", "session-jobs", "sessionjobs", "subjobs"):
            # JAG-533/SJ: the SESSION-scoped job graph (the dependency-ordered
            # subagents of this chat). NOT a team job: team jobs are `J<n>` in
            # /api/jobs (data/jobs.json) and are dispatched between agents; SJ is
            # `SJ<n>` / `SJ<n>.<k>`, stored per session and dies with it.
            from longrun.agent import session_jobs as _sj
            info["sj"] = _sj.describe((args or {}).get("session") or run_id,
                                      (args or {}).get("job"))
        elif action in ("trace", "trail"):
            # What the HARNESS did, not what the model did: which gates fired, how many
            # turns they cost and whether the model answered twice (the loop signature).
            # Born from reading a 435-message transcript by hand on 2026-11-01.
            info["trace"] = diag_mod.harness_trace((args or {}).get("session") or run_id)
        elif action == "timeline":
            # 2026-12-28: the durable run journal reconstructs the whole run (util/runjournal.py).
            info["timeline"] = diag_mod.timeline(
                (args or {}).get("session") or run_id,
                limit=(args or {}).get("limit") or 300,
                errors_only=bool((args or {}).get("errors_only")),
                kind=(args or {}).get("kind"))
        else:
            info["error"] = ("unknown action %r — use info|diagnose|logs|context|"
                             "timeline|tools|diagnostics|failures|sj|trace" % action)
    info["action"] = action
    return info


def _memory_match_ids(mem, query, kind):
    """Resolve a free-text query to memory ids for forget/invalidate.

    JAG-529: `memory.forget query=...` answered "forgot 0 memory(ies)" while the
    string was literally on disk. The ids came only from `mem.search(...,
    semantic=True)`, and a semantic backend scores an exact ID-like token below
    `min_score` — so the tool reported a successful deletion that deleted
    nothing.

    A DESTRUCTIVE action resolves ids by LITERAL case-insensitive substring only.
    Neither the AND-of-words fallback of `mem.query` nor semantic similarity is
    allowed here: both can return records that merely share vocabulary, and a
    delete has no undo. When nothing matches literally, the caller reports an
    error and points at `recall`.
    """
    needle = str(query or "").strip().lower()
    ids, seen = [], set()
    if not needle:
        return ids
    for rec in mem.query("", kind, 100000):
        mid = rec.get("mid")
        if mid and mid not in seen and needle in str(rec.get("content") or "").lower():
            seen.add(mid)
            ids.append(mid)
    return ids


# Round 158: the gate tells the memory write path whether the proposing context
# was untrusted. It travels out-of-band (thread-local) so no private key has to
# be injected into `args`, where the model/feed would see it.
_WRITE_CONTEXT = threading.local()


def set_write_provenance(value):
    _WRITE_CONTEXT.provenance = str(value) if value else None


def write_provenance():
    return getattr(_WRITE_CONTEXT, "provenance", None)


def _context_apply(args, run_id):
    """`context.apply` — the canonical subtool name IS the action, so bind it here."""
    from longrun.tools import curation
    return curation.handle(dict(args or {}, action="apply"), run_id=run_id)


def _context_recall(args, run_id=None, count_only=False):
    """`context.grep` / `context.count` — lossless recall over the session log.

    Source: arXiv:2611.25123 (GrepMem, round 163). Compaction summarises the
    working context; this reads the append-only plain-text log of the complete
    interaction with a regex, returning matches in chronological order with their
    original locations, paginated, or count-only. No embeddings, no index.
    """
    from longrun.harness import recall_log
    from longrun.memory import stores
    args = args or {}
    sid = str(args.get("session") or "").strip() or str(run_id or "")
    if not sid:
        return {"ok": False, "exit_code": 1, "error": "no session in scope (pass session=)",
                "backend": "host", "sandboxed": False}
    path = stores.history_log_path(sid)
    if not path or not os.path.isfile(path):
        return {"ok": False, "exit_code": 1, "session": sid,
                "error": ("no history log for session %s yet — it is written from "
                          "the first message of the session" % sid),
                "backend": "host", "sandboxed": False}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        return {"ok": False, "exit_code": 1, "session": sid,
                "error": "cannot read history log: %s" % exc,
                "backend": "host", "sandboxed": False}
    out = recall_log.search(
        text, args.get("pattern") or args.get("query") or "",
        context=args.get("context_lines", 2),
        page=args.get("page", 1), page_size=args.get("page_size", 20),
        max_matches=args.get("max_matches", 500),
        ignore_case=bool(args.get("ignore_case", True)),
        count_only=count_only)
    out.update({"session": sid, "path": path, "backend": "host", "sandboxed": False,
                "exit_code": 0 if out.get("ok") else 1})
    if not out.get("ok"):
        out["stdout"] = out.get("error") or "grep failed"
        return out
    if count_only:
        out["stdout"] = ("history[%s]: %d matching line(s) of %d\n"
                         "(count only — pass count=false or use action=grep for the "
                         "matching text)" % (sid, out.get("count", 0), out.get("lines", 0)))
        return out
    head = []
    for hit in out.get("matches") or []:
        head.append("%d: %s" % (hit.get("line"), hit.get("text")))
    out["stdout"] = ("history[%s]: %d match(es), page %s/%s, log=%s\n%s"
                     % (sid, out.get("total_matches", 0), out.get("page"),
                        out.get("pages"), path, "\n".join(head)))
    return out


def _context_grep(args, run_id):
    """`context.grep` — the canonical subtool name supplies the action."""
    return _context_recall(args, run_id, count_only=False)


def _context_count(args, run_id):
    """`context.count` — the canonical subtool name supplies the action."""
    return _context_recall(args, run_id, count_only=True)


def _context_recover(args, run_id):
    """`context.recover` — return an archived payload as a new card."""
    from longrun.tools import curation
    return curation.handle(dict(args or {}, action="recover"), run_id=run_id)


def _context_list(args, run_id):
    """`context.list` — what this session has curated."""
    from longrun.tools import curation
    return curation.handle(dict(args or {}, action="list"), run_id=run_id)


def _memory_integrity(args):
    """The agent-facing door to the four PURE memory-integrity analyzers.

    IR-2: `fact_ledger`, `read_boundary`, `conflict_surface` and `rule_surface`
    were reachable only from the CLI (`forge.py memory <verb>`, a JSON file per
    call). This exposes the SAME deterministic transforms to a chat turn without
    touching what any prompt injects: the caller supplies the corpus in `payload`,
    nothing is stored and nothing reaches a later turn. `mode` picks one analyzer:

      ledger    — apply claims/forgets, answer queries; verdict holds|violated (I1..I5)
      boundary  — one evidence set or a refusal (optimistic epoch validation)
      conflicts — group claims by (subject, relation); keep every contradiction
      surface   — render hits rules-first under an optional token `budget`
    """
    mode = str(args.get("mode") or "conflicts").strip().lower()
    doc = args.get("payload")
    if not isinstance(doc, dict):
        doc = args
    if mode == "ledger":
        from longrun.memory import fact_ledger
        led = fact_ledger.Ledger()
        for claim in doc.get("claims") or []:
            led.apply(claim)
        for item in doc.get("forgets") or []:
            if isinstance(item, dict):
                led.forget(item.get("key"), item.get("ts"))
            else:
                led.forget(item)
        report = {"applied": led.applied, "verify": led.verify(), "evidence": {}}
        for q in doc.get("queries") or []:
            key = q.get("key") if isinstance(q, dict) else q
            at = q.get("as_of") if isinstance(q, dict) else None
            report["evidence"][key] = led.resolve(key, at)
        ok = report["verify"]["verdict"] == "holds"
        count = len(report["applied"])
        text = json.dumps(report, indent=2, ensure_ascii=False)
    elif mode == "boundary":
        from longrun.memory import read_boundary
        report = read_boundary.validate(doc.get("reads") or [], doc.get("expected_epoch"))
        ok = bool(report.get("consistent"))
        count = len(doc.get("reads") or [])
        text = json.dumps(report, indent=2, ensure_ascii=False)
    elif mode == "surface":
        from longrun.memory import rule_surface
        budget = doc.get("budget")
        report = rule_surface.render(doc.get("hits") or [],
                                     budget_tokens=int(budget) if budget else None)
        ok = True
        count = len(doc.get("hits") or [])
        text = report.get("text") or "(no hits supplied)"
    else:
        mode = "conflicts"
        from longrun.memory import conflict_surface
        cap = doc.get("cap")
        report = conflict_surface.render(doc.get("claims") or [],
                                         cap=int(cap) if cap is not None else None)
        ok = True
        count = len(doc.get("claims") or [])
        text = report.get("text") or "(no claims supplied)"
    return {"ok": ok, "count": count, "mode": mode, "report": report,
            "stdout": text, "backend": "host", "sandboxed": False}


def _memory(args, run_id):
    """Agent memory (JAG-73): store a durable note, or recall/search memories.

    action=store   {content, kind?, source?, ttl_secs?} → append-only record
                   kind: `memory.store` (a user fact), `user.preference` (how the
                   user wants the work done), `question.open` (asked, not yet
                   answered) or `agent.note` (a lesson) — the first three are
                   surfaced in EVERY prompt; `tool.result`/`plan.update`/`task.done`
                   are telemetry and are recalled on demand.
    action=recall  {query, kind?, limit?, include_invalid?} → search
    action=recent  {kind?, limit?}             → newest first (the
                   invalidate/restore ledger is skipped unless kind= names it)
    action=core    {}                          → read the always-visible CORE block
    action=set_core {content}                  → rewrite the CORE block (JAG-127f)
    action=invalidate {target|query, reason?}  → tombstone a wrong/outdated memory (JAG-204)
    action=forget  {target|query}              → PERMANENTLY delete (true compaction, JAG-317)
    action=purge   {}                          → physically drop invalidated/expired records
    action=health  {}                          → LIVE vs stored per kind, budget,
                                                 unaddressable records, CORE size

    Closes a real gap: the store existed and was auto-injected, but the agent had
    NO tool to deliberately remember or recall anything.
    """
    from longrun.memory import memory as mem
    action = (args.get("action") or "recall").strip().lower()
    limit = int(args.get("limit") or (10 if action in ("recent", "list") else 5))
    if action == "integrity":
        # IR-2: the four pure analyzers, read-only, over a caller-supplied corpus.
        return _memory_integrity(args)
    if action in ("core", "core_read", "read_core"):
        txt = mem.core_read().strip()
        return {"ok": True, "count": 1 if txt else 0,
                "stdout": txt or ("(core memory is empty — no durable facts stored yet. "
                                   "Write them with memory{action:set_core, content:...}; "
                                   "they are injected into every turn)"),
                "backend": "host", "sandboxed": False}
    if action == "clear_core":
        # JAG-529: be honest about the blast radius. The CORE block is injected
        # into every prompt, so earlier snapshots are already part of the session
        # transcripts, thread ledgers and event log — clearing the block does not
        # (and must not) rewrite history.
        mem.core_write("")
        return {"ok": True, "count": 0,
                "stdout": ("core memory cleared (data/memory/core.md is empty). Past "
                           "transcripts/events still contain the copies that were "
                           "already injected into earlier prompts."),
                "backend": "host", "sandboxed": False}
    if action in ("set_core", "core_write", "write_core"):
        content = (args.get("content") or "").strip()
        if not content:
            return {"ok": False, "error": "content required for action=set_core",
                    "backend": "host", "sandboxed": False}
        res = mem.core_write(content)
        out = {"ok": True, "count": 1,
               "stdout": "core memory updated (%d chars)" % res.get("chars", len(content)),
               "backend": "host", "sandboxed": False}
        # V-S1 (arXiv:2606.04329, 837327dcba46): the CORE block is injected into EVERY
        # prompt — the strongest standing-instruction channel. Surface its screen.
        warned = [k for k in str(res.get("warn") or "").split(",") if k]
        if warned:
            out["content_warnings"] = [{"kind": k} for k in warned]
            out["stdout"] += (" — WARNING: the CORE block (injected every turn) carries "
                              "an injection/danger marker: %s (review before relying on it)"
                              % ", ".join(warned))
        return out
    if action == "store":
        content = (args.get("content") or "").strip()
        if not content:
            return {"ok": False, "error": "content required for action=store",
                    "backend": "host", "sandboxed": False}
        kind = (args.get("kind") or "memory.store").strip()
        # Round 158: origin is BOUND at write time, not taken from the model.
        # This tool is the explicit-instruction channel (C1); the caller is the
        # agent, and the gate marks the write `untrusted` when the proposing
        # context itself was untrusted. A model-supplied origin is provenance
        # evidence, never a promotion: an agent cannot mint `user`/`trusted`
        # memory (that path is the operator's POST /api/memory).
        claimed = str(args.get("origin") or "").strip()
        prov = str(write_provenance() or "").strip().lower()
        origin = "untrusted" if prov == "untrusted" else "agent"
        trigger = "instruction"
        meta = {"session": run_id or "",
                "source": str(args.get("source") or "agent"),
                "origin": origin, "trigger": trigger}
        if claimed and claimed.lower() != origin:
            meta["origin_claim"] = claimed[:60]
        try:
            from longrun.harness import memory_authority, memory_channel
            ch = memory_channel.classify({"trigger": trigger,
                                          "authority": "instruction"})
            meta["channel"] = ch.get("channel") or ""
            bound = memory_authority.item(
                {"origin": origin, "content": content,
                 "claims_trust": bool(claimed and claimed.lower() != origin)})
            if bound.get("act"):
                meta["act"] = bound["act"]
        except Exception:  # noqa: BLE001 — a checker must not block a write
            pass
        # JAG-204: optional expiry (ttl_secs) — a memory can be time-bounded.
        try:
            ttl = float(args.get("ttl_secs") or args.get("ttl") or 0)
        except (TypeError, ValueError):
            ttl = 0.0
        if ttl > 0:
            meta["expires_ts"] = round(time.time() + ttl, 3)
        rec = mem.store(kind, content, **meta)
        out = {"ok": True, "count": 1, "mid": rec.get("mid"),
               "stdout": "stored %d chars as %s (id=%s)"
                         % (len(content), kind, rec.get("mid")),
               "backend": "host", "sandboxed": False}
        # V-S1 (arXiv:2606.04329): the record's own text was screened at the write
        # (report-only). Surface the finding kinds the record carries, so the agent
        # sees a strong-signal injection/secret marker on the write it just made.
        warned = [k for k in str(rec.get("warn") or "").split(",") if k]
        if warned:
            out["content_warnings"] = [{"kind": k} for k in warned]
            out["stdout"] += (" — WARNING: %d injection/danger signature(s) in the "
                              "stored text: %s (review before relying on it)"
                              % (len(warned), ", ".join(warned)))
        return out
    if action in ("forget", "purge", "erase", "delete"):
        # JAG-317: a TRUE delete — physically compact the store. `invalidate`
        # below stays a soft, append-only tombstone (the audit trail is kept).
        target = str(args.get("target") or args.get("id") or "").strip()
        query = str(args.get("query") or "").strip()
        if action == "purge":
            res = mem.purge_invalidated()
            return {"ok": True, "count": res.get("removed", 0),
                    "stdout": "purged %d invalidated/expired memory(ies)"
                              % res.get("removed", 0),
                    "backend": "host", "sandboxed": False}
        if not target and not query:
            return {"ok": False,
                    "error": "target or query required for action=forget; "
                             "use action=purge for bulk cleanup",
                    "backend": "host", "sandboxed": False}
        if target:
            res = mem.forget(target)
            return {"ok": True, "count": res.get("removed", 0),
                    "stdout": "forgot %s (%d record removed)"
                              % (target, res.get("removed", 0)),
                    "backend": "host", "sandboxed": False}
        ids = _memory_match_ids(mem, query, args.get("kind"))
        if not ids:
            return {"ok": False, "exit_code": 1, "count": 0,
                    "error": ("no memory matched %r (case-insensitive literal "
                              "substring) — nothing was deleted. Use action=recall "
                              "or action=health to see what is stored." % query),
                    "backend": "host", "sandboxed": False}
        # Fix4: query-mode forget is a bulk delete with no undo. Refuse a broad
        # match instead of wiping too much: scope it with kind= or delete one
        # record with target=<mid>.
        if not args.get("kind") and len(ids) > 5:
            return {"ok": False, "exit_code": 1, "count": 0,
                    "error": ("query %r matched %d memories across the store — "
                              "refusing a bulk delete. Pass kind= to scope it, or "
                              "delete one record with target=<mid>." % (query, len(ids))),
                    "backend": "host", "sandboxed": False}
        removed = sum(mem.forget(i).get("removed", 0) for i in ids)
        return {"ok": True, "count": removed,
                "stdout": "forgot %d memory(ies): %s" % (removed, ", ".join(ids)),
                "backend": "host", "sandboxed": False}
    if action in ("invalidate", "retract"):
        # JAG-204: retire a memory you know is wrong/outdated (append-only tombstone).
        target = str(args.get("target") or args.get("id") or "").strip()
        reason = str(args.get("reason") or "").strip()
        if not target:
            q = (args.get("query") or "").strip()
            if not q:
                return {"ok": False,
                        "error": "target or query required for action=invalidate",
                        "backend": "host", "sandboxed": False}
            ids = _memory_match_ids(mem, q, args.get("kind"))
            if not ids:
                return {"ok": False, "exit_code": 1, "count": 0,
                        "error": ("no memory matched %r (case-insensitive literal "
                                  "substring) — nothing was invalidated." % q),
                        "backend": "host", "sandboxed": False}
            for i in ids:
                mem.invalidate(i, reason=reason or ("query:" + q))
            return {"ok": True, "count": len(ids),
                    "stdout": "invalidated %d memory(ies): %s" % (len(ids), ", ".join(ids)),
                    "backend": "host", "sandboxed": False}
        mem.invalidate(target, reason=reason)
        return {"ok": True, "count": 1, "stdout": "invalidated %s" % target,
                "backend": "host", "sandboxed": False}
    if action in ("supersede",):
        # P2 (N8): invalidate AND link the replacement record. The tombstone
        # carries `superseded_by`, so the correction chain survives on disk.
        target = str(args.get("target") or args.get("id") or "").strip()
        by = str(args.get("superseded_by") or "").strip()
        reason = str(args.get("reason") or "").strip()
        if not target:
            return {"ok": False,
                    "error": "target required for action=supersede "
                             "(query matching is forbidden: the replacement link "
                             "must point at ONE record)",
                    "backend": "host", "sandboxed": False}
        mem.supersede(target, by=by or None, reason=reason)
        return {"ok": True, "count": 1,
                "stdout": "superseded %s%s" % (target, (" -> " + by) if by else ""),
                "backend": "host", "sandboxed": False}
    if action in ("restore",):
        # P2 (N8): re-admit a tombstoned memory (last-entry-wins ledger).
        target = str(args.get("target") or args.get("id") or "").strip()
        reason = str(args.get("reason") or "").strip()
        if not target:
            return {"ok": False,
                    "error": "target required for action=restore "
                             "(query matching is forbidden: restore must be exact)",
                    "backend": "host", "sandboxed": False}
        mem.restore(target, reason=reason)
        return {"ok": True, "count": 1, "stdout": "restored %s" % target,
                "backend": "host", "sandboxed": False}
    if action in ("hygiene", "bound"):
        # 44cd44516e67: admission has a retirement. The kinds the HARNESS writes bound
        # themselves on every store (`memory_max_records`); this action is the
        # operator's handle on the same pass — to see it, or to clean a store that
        # grew before the bound existed. Dry run unless confirm=true.
        dry = not bool(args.get("confirm"))
        want = str(args.get("kind") or "").strip()
        kinds = [want] if want else sorted(mem.AUTO_KINDS)
        rows = [mem.hygiene(k, dry_run=dry) for k in kinds]
        retired = sum(len(r.get("retired") or []) for r in rows)
        lines = []
        for r in rows:
            if r.get("ok"):
                lines.append("%s: %d live, budget %s, %d over"
                             % (r["kind"], r["records"], r["budget"],
                                r.get("excess") or 0))
            else:
                lines.append("%s: %s" % (r.get("kind"), r.get("error")))
        head = ("hygiene (dry run — pass confirm=true to retire)"
                if dry else "hygiene")
        return {"ok": True, "count": retired, "dry_run": dry, "runs": rows,
                "stdout": head + "\n" + "\n".join(lines),
                "backend": "host", "sandboxed": False}
    if action in ("health", "audit"):
        # 2026-11-15: say LIVE vs stored. The old line printed only the raw
        # record count, so a store held at its budget (`agent.note` 300 live with
        # 13 retired) read as "313 records, budget 300" and the caller concluded
        # the bound was broken. `unaddressable` names the records no memory action
        # can retire; `core` saves a file read to find out it is empty.
        h = mem.health()
        lines = ["memory: %d live / %d stored (%d stores, %d no-source) | "
                 "%d expired | %d invalidated"
                 % (h["live"], h["total"], h["stores_live"], h["no_source"],
                    h["expired"], h["invalidated"])]
        for kind, row in sorted((h.get("bounded") or {}).items()):
            if row.get("records"):
                lines.append("%s: %d live / budget %d%s"
                             % (kind, row["records"], row["budget"],
                                (" — %d OVER" % row["excess"])
                                if row.get("excess") else " — at budget"
                                if row["records"] >= row["budget"] else ""))
        if h.get("unaddressable"):
            lines.append("unaddressable: %d record(s) with no id — no memory "
                         "action can invalidate or forget them (repaired at the "
                         "next start by memory.backfill_mids)"
                         % h["unaddressable"])
        lines.append("core: %d chars%s"
                     % (h["core_chars"],
                        "" if h["core_chars"] else
                        " (empty — write one with memory{action:'set_core'})"))
        if h.get("warned"):
            # V-S1 (arXiv:2606.04329, 7e5a1af497e3/405651f1cff4): the write-time marker, made
            # visible. The reflect path writes without a human reading the return.
            names = ", ".join("%s:%s" % (s.get("kind"), s.get("warn"))
                              for s in (h.get("warned_sample") or [])[:5])
            lines.append("WARNING: %d record(s) carry an injection/danger marker in "
                         "their own text (V-S1) — review before relying on them: %s"
                         % (h["warned"], names))
        return {"ok": True, "count": h["live"], "report": h,
                "stdout": "\n".join(lines),
                "backend": "host", "sandboxed": False}
    include_invalid = bool(args.get("include_invalid"))
    sem_flag = False
    try:
        if action in ("recent", "list"):
            # 2026-11-15: `memory.invalidate`/`memory.restore` are the lifecycle
            # LEDGER, not knowledge. They were listed like any other kind, so the
            # newest rows of `recent` were 15 `hygiene: over budget 300`
            # tombstones and an agent read the budget bookkeeping as its latest
            # memories. Skipped unless the caller names the kind.
            want = args.get("kind")
            hits = [(1.0, r) for r in mem.query("", want, 100000)
                    if want or r.get("kind") not in mem.LEDGER_KINDS][:limit]
        else:
            query = (args.get("query") or "").strip()
            if not query:
                return {"ok": False, "error": "query required for action=recall",
                        "backend": "host", "sandboxed": False}
            # JAG-431r4b: respect an explicit semantic flag. Default to keyword
            # (bm25) so a recall does not silently hit the embedding API for
            # hosts with no embedder configured (used to raise inside
            # semantic_query -> "memory lookup failed"). `semantic=True` opts in.
            sem_flag = args.get("semantic")
            if isinstance(sem_flag, str):
                sem_flag = sem_flag.strip().lower() in ("1", "true", "yes", "on")
            else:
                sem_flag = bool(sem_flag) if sem_flag is not None else False
            # 43d9654c1039: recall goes through the GOVERNED entry point, so the
            # `augment_recall` Matrix hook fires here exactly as it does for the
            # prompt's memory section. The tool called `mem.search` directly, so
            # the seam was registered and silently dead on the one path agents use.
            hits = mem.recall_governed(query, args.get("kind"), limit, sem_flag,
                                       include_invalid=include_invalid)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "memory lookup failed: %s" % e,
                "backend": "host", "sandboxed": False}
    if not include_invalid:
        bad = mem.invalid_targets()
        now = time.time()
        hits = [(s, r) for s, r in hits if mem.is_valid(r, now=now, invalid=bad)]
    # 43d9654c1039: a record the hook ADDED carries no search score — say so ("—")
    # instead of printing a number the search never produced.
    lines = ["- (%s, %s) %s" % (r.get("kind"), ("%.2f" % s) if s is not None else "—",
                                (r.get("content") or "")[:200])
             for s, r in hits]
    out = {"ok": True, "count": len(hits), "stdout": "\n".join(lines) or "(no memories)",
           "backend": "host", "sandboxed": False}
    # 2026-11-08: a 4-word query against 5 records that each hold ONE of the words
    # came back as five rows at 0.25 with `ok:true` and no verdict — the caller
    # read "I remembered" while no record contained the query. The score was
    # visible, the meaning was not; say it. Semantic scores are cosine distances
    # with a different scale, so this note is keyword-only.
    _scores = [s for s, _r in hits if s is not None]
    if _scores and not sem_flag and max(_scores) <= 0.5:
        out["weak"] = True
        out["stdout"] += ("\n(weak matches: no memory contains all the query words — "
                          "treat these as hints, not evidence)")
    return out


def _diff(args, run_id):
    """Native diff tool: unified diff of two files (roots-checked) or two texts."""
    import difflib
    action = str(args.get("action") or "files").strip().lower()
    ctx = int(args.get("context", 3))
    if action == "text":
        a = str(args.get("text_a", ""))
        b = str(args.get("text_b", ""))
        label_a, label_b = "a", "b"
    else:
        roots = registry.tool_spec("fs.read")["roots"]
        # d53b00829962: the two files belong to the SESSION, so a relative path resolves
        # against its workspace exactly as `fs.read` does — without `base` a diff
        # compared the harness checkout's files instead (same defect as grep).
        pa, err = registry.resolve_path(str(args.get("a", "")), roots,
                                        base=args.get("workspace"),
                                        session=(args.get("_session") or run_id))
        if err:
            return {"ok": False, "error": err, "backend": "host", "sandboxed": False}
        pb, err = registry.resolve_path(str(args.get("b", "")), roots,
                                        base=args.get("workspace"),
                                        session=(args.get("_session") or run_id))
        if err:
            return {"ok": False, "error": err, "backend": "host", "sandboxed": False}
        if not os.path.isfile(pa):
            return {"ok": False, "error": "no such file: %s" % pa,
                    "backend": "host", "sandboxed": False}
        if not os.path.isfile(pb):
            return {"ok": False, "error": "no such file: %s" % pb,
                    "backend": "host", "sandboxed": False}
        with open(pa, "r", encoding="utf-8", errors="replace") as f:
            a = f.read()
        with open(pb, "r", encoding="utf-8", errors="replace") as f:
            b = f.read()
        label_a, label_b = pa, pb
    diff = list(difflib.unified_diff(a.splitlines(), b.splitlines(),
                                     fromfile=label_a, tofile=label_b, n=ctx, lineterm=""))
    added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
    return {"ok": True, "exit_code": 0, "stderr": "", "identical": not diff,
            "added": added, "removed": removed,
            "stdout": _truncate("\n".join(diff) if diff else "(identical)", 8192),
            "backend": "host", "sandboxed": False}


def _improve(args, run_id=None):
    """Register a self-improvement proposal (skill/rules).

    scope=mine (JAG-133/135): self-evolving works on the tool sequences
    actually observed. action:
      - mine   (default) -> mine the history and deposit a DRAFT per pattern;
      - evolve           -> stage 2: draft -> synth -> verify in sandbox ->
                            archive (only if green, write-gate);
      - verify           -> run the check of a proposal (`path`);
      - promote          -> archive a verified proposal (`path`);
      - discard          -> move ONE draft out of the store (`path`).
    """
    from longrun.util import improve
    args = args or {}
    scope = str(args.get("scope", "")).strip()
    action = str(args.get("action", "propose") or "propose").strip()
    if action in ("mine", "evolve", "verify", "promote", "forge", "abstract", "discard"):
        scope = "mine"
    content = str(args.get("content", "")).strip()
    # Round 14: is the improvement LEDGER itself intact? The chain proves the rows
    # that are there were not altered; this action is how the agent (and the
    # operator, via the panel) checks it instead of trusting the file's name.
    # TRANSFER HONESTY (design audit 2026-11-24): a promotion is only a capability
    # gain once something outside the loop measured it. `capability` reports the
    # unmeasured promotions; `measure` attaches one external benchmark result.
    if action in ("backlog", "pending", "proposals"):
        return _improve_backlog(args, run_id)
    if action == "capability":
        return improve.capability_status()
    if action == "measure":
        return improve.measure(name=args.get("name") or args.get("artifact") or "",
                               benchmark=args.get("benchmark") or "",
                               metric=args.get("metric") or "",
                               value=args.get("value"),
                               reference=args.get("reference") or "",
                               date=args.get("date") or "")
    if action == "ledger":
        st = improve.repair_ledger() if args.get("repair") else improve.verify_ledger()
        line = "ledger %s: %s" % ("repair" if args.get("repair") else "verify",
                                  st.get("code"))
        bad = st.get("first_bad") or {}
        if bad.get("detail"):
            line += " — " + bad["detail"]
        if st.get("rows") is not None:
            line += " (%s rows, head seq %s, evicted %s)" % (
                st.get("rows"), (st.get("head") or {}).get("seq"),
                st.get("evicted"))
        return {"ok": bool(st.get("ok")), "exit_code": 0 if st.get("ok") else 1,
                "ledger": st, "stdout": line}
    # Round 34: the loop's closing act — record the commit that applied a drafted
    # repair, so the next read can say whether the class left the store.
    if action in ("repair-fixed", "repair_fixed", "repair-done"):
        from longrun.util import skills_miner
        out = os.path.join(improve.PROPOSAL_DIR, "repairs")
        rep = skills_miner.repair_mark(out, args.get("issue"), args.get("commit"),
                                     note=args.get("note") or "",
                                     when=args.get("when"))
        if not rep.get("ok"):
            return rep
        st = skills_miner.repair_states(out)
        mine = next((s for s in st.get("states") or []
                     if s.get("issue") == rep["issue"]), {})
        if mine.get("status") == "unobserved":
            line = ("repair %s: fixed at %s — unobserved (no session or run record "
                    "after the fix yet, so nothing is claimed)"
                    % (rep["issue"], rep["fix"]["commit"] or "(no commit)"))
        elif mine.get("status") == "resolved":
            line = ("repair %s: fixed at %s — resolved (no %s · %s in the %s "
                    "after the fix)"
                    % (rep["issue"], rep["fix"]["commit"] or "(no commit)",
                       mine.get("tool"), mine.get("family"),
                       _window_label(mine)))
        else:
            line = ("repair %s: fixed at %s — still open (%s occurrence(s) of %s · %s "
                    "in the %s after the fix)"
                    % (rep["issue"], rep["fix"]["commit"] or "(no commit)",
                       mine.get("count_since"), mine.get("tool"), mine.get("family"),
                       _window_label(mine)))
        return {"ok": True, "issue": rep["issue"], "fix": rep["fix"],
                "state": mine, "stdout": line}
    # Round 22: the failure register turned into WORK — one `kind: "repair"`
    # draft per issue at/above a severity, carrying the evidence, the remedy and
    # the check. It drafts only: no code runs, no policy changes, and the write
    # gate that turns a draft into a change is untouched.
    if action in ("repairs", "repair-drafts", "from-failures", "from_failures"):
        from longrun.util import skills_miner
        try:
            limit = int(args.get("limit") or 5)
        except (TypeError, ValueError):
            limit = 5
        out = os.path.join(improve.PROPOSAL_DIR, "repairs")
        rep = skills_miner.issue_drafts(
            out, limit=max(1, min(limit, 20)),
            min_severity=str(args.get("min_severity") or "warning").strip().lower(),
            since=args.get("since"))
        if not rep.get("ok"):
            return rep
        lines = ["%-9s %-18s %-16s %3d in %2d session(s)%-16s%s → %s"
                 % ("[%s]" % w.get("severity"), str(w.get("tool"))[:18],
                    str(w.get("family"))[:16], int(w.get("count") or 0),
                    int(w.get("sessions") or 0),
                    (" (%d retried)" % int(w["repeats"])) if w.get("repeats") else "",
                    (" (check: %s)" % w["check"]) if w.get("check") else "",
                    w.get("issue"))
                 for w in rep.get("written") or []]
        # Round 61: an existing unfixed draft whose numbers moved is REWRITTEN, not
        # skipped — saying "already have one" over a draft that was just corrected
        # would hide the correction from the reader. A draft whose count is
        # unchanged was refreshed for its evidence (samples/classes/agents), and
        # the line says that instead of repeating the same number twice.
        lines.extend(("[refreshed] %s — %s failure(s) now (was %s)"
                      % (w.get("issue"), w.get("count"), w.get("previous")))
                     if w.get("previous") != w.get("count") else
                     ("[refreshed] %s — %s failure(s), evidence updated"
                      % (w.get("issue"), w.get("count")))
                     for w in rep.get("refreshed") or [])
        # Round 62: an orphan draft is marked, not deleted — say so, with the
        # successor when the same tool still has a class.
        lines.extend("[stale] %s — no class at this id any more%s"
                     % (w.get("issue"),
                        (" (the current one is %s)" % w["successor"])
                        if w.get("successor") else "")
                     for w in rep.get("stale") or [])
        # Round 34: a draft that carries a fix states its OUTCOME in the same
        # answer — the loop closes where it started. Round 35: with its window's
        # denominator, because "0 in 0 sessions" is not "resolved".
        st = skills_miner.repair_states(out)
        for s in st.get("states") or []:
            if s.get("status") == "proposed":
                continue
            # Round 62: a stale draft has no window and no fix — its sentence is
            # the `[stale]` line above, and "0 occurrence(s) in the 0 session(s)
            # after the fix" would invent a measurement that does not exist.
            if s.get("status") == "stale":
                continue
            window = _window_label(s)
            lines.append("[%s] %s — %s" % (
                s["status"], s["issue"],
                "no session or run record after the fix yet, nothing claimed"
                if s["status"] == "unobserved"
                else "no occurrence in the %s after the fix" % window
                if s["status"] == "resolved"
                else "%d occurrence(s) in the %s after the fix"
                     % (int(s.get("count_since") or 0), window)))
        # Round 29: an answer must name the real reason. A re-run that found the
        # issues but skipped them ("already drafted") used to answer "no issue at
        # or above error" — false, and measured live on 2026-11-18.
        if lines:
            text = "\n".join(lines)
        elif rep.get("skipped"):
            text = ("(no new draft: %d issue(s) at or above %s already have one)"
                    % (len(rep["skipped"]), rep.get("severity")))
        else:
            text = "(no issue at or above %s)" % rep.get("severity")
        return {"ok": True, "dir": rep.get("dir"), "written": rep.get("written"),
                "refreshed": rep.get("refreshed"), "stale": rep.get("stale"),
                "skipped": rep.get("skipped"), "issues": rep.get("issues"),
                "severity": rep.get("severity"), "runs": rep.get("runs"),
                "sessions": rep.get("sessions"), "since": rep.get("since"),
                "states": st.get("states") or [],
                "stdout": text}
    # JAG-491: audit the WHOLE backlog (proposals + distilled lessons) with an LLM
    # against the current codebase. One implementation shared with the panel.
    if scope == "review" or action == "review":
        try:
            limit = int(args.get("limit") or 18)
        except (TypeError, ValueError):
            limit = 18
        rep = improve.review(limit=max(1, min(limit, 60)),
                             model=str(args.get("model") or "").strip() or None)
        if not rep.get("ok"):
            return {"ok": False, "error": rep.get("error") or "review failed",
                    "reviewed": len(rep.get("items") or [])}
        rows = []
        for it in rep.get("items") or []:
            line = "%-11s %-8s %s" % (it.get("verdict"), it.get("kind"),
                                      str(it.get("text") or "")[:140])
            if it.get("why"):
                line += "\n            why: " + it["why"][:220]
            if it.get("rewritten"):
                line += "\n            rewrite: " + it["rewritten"][:300]
            rows.append(line)
        return {"ok": True, "counts": rep.get("counts"), "unrated": rep.get("unrated"),
                "reviewed": len(rep.get("items") or []), "model": rep.get("model"),
                "report": rep.get("report"),
                "items": [{k: it.get(k) for k in
                           ("id", "kind", "scope", "verdict", "confidence",
                            "why", "rewritten")}
                          for it in (rep.get("items") or [])],
                "stdout": "\n".join(rows) or "(nothing to review)"}
    if scope == "review_apply" or action == "review_apply":
        rep = improve.review_apply(
            min_confidence=float(args.get("min_confidence") or 0.7),
            limit=int(args.get("limit") or 60))
        lines = ["applied %d (invalidated %d, superseded %d) · skipped %d · errors %d"
                 % (len(rep.get("applied") or []),
                    rep.get("counts", {}).get("invalidated", 0),
                    rep.get("counts", {}).get("superseded", 0),
                    len(rep.get("skipped") or []),
                    len(rep.get("errors") or []))]
        lines += ["[applied] %s verdict=%s%s" % (a.get("id"), a.get("verdict"),
                                                (" new=%s" % a["new_id"]) if a.get("new_id") else "")
                  for a in rep.get("applied") or []]
        lines += ["[skipped] %s — %s" % (s.get("id"), s.get("reason"))
                  for s in rep.get("skipped") or []]
        lines += ["[error] %s — %s" % (e.get("id"), e.get("error"))
                  for e in rep.get("errors") or []]
        return {"ok": rep.get("ok", True), "counts": rep.get("counts"),
                "applied": rep.get("applied") or [],
                "skipped": rep.get("skipped") or [],
                "errors": rep.get("errors") or [],
                "report": rep.get("report"),
                "stdout": "\n".join(lines)}
    if scope == "scan" or action == "scan":
        # E-5 (2026-11-04): read the operator's own sessions and PROPOSE routines.
        # They are created DISABLED — a scan never enables an automation.
        from longrun.orchestrate import scan as scan_mod
        try:
            limit = int(args.get("limit") or scan_mod.SESSION_MAX)
        except (TypeError, ValueError):
            limit = scan_mod.SESSION_MAX
        got = scan_mod.scan_sessions(
            model=str(args.get("model") or "").strip() or None,
            agent=str(args.get("agent") or "").strip() or None,
            limit=max(1, min(limit, 200)))
        rows = ["%-4s every %-7s %s" % (r.get("id"), r.get("every_seconds"),
                                        str(r.get("aim") or r.get("goal") or "")[:110])
                for r in (got.get("created") or [])]
        return {"ok": bool(got.get("ok")), "scanned": got.get("scanned"),
                "sessions": got.get("sessions"), "created": got.get("created") or [],
                "skipped": got.get("skipped") or [], "reason": got.get("reason"),
                "answer_preview": got.get("answer_preview"),
                "stdout": ("\n".join(rows) if rows
                           else "(no routine proposed: %s)"
                                % (got.get("reason") or "nothing repeated enough"))}
    if scope == "mine":
        from longrun.util import skills_miner
        # d76702ab754e: the proposal store has ONE home (`improve.PROPOSAL_DIR`); this line
        # spelled the same directory a second time, from a different root.
        # 2a1814818420: the drafts folder has one owner too (`improve.DRAFT_DIR`), and the
        # sweep is `improve.sweep_drafts()` — `mine_once` runs it for every caller.
        out = improve.DRAFT_DIR
        path = str(args.get("path", "") or "").strip()

        def _pub(ev, **kw):
            try:
                from longrun.core import server as _srv
                _srv.publish(ev, **kw)
            except Exception:  # noqa: BLE001 — an event must never break the tool
                pass

        # JAG-431r4b: verify/promote must only operate on proposal dirs INSIDE
        # the harness proposals root — otherwise a hostile path could promote
        # arbitrary directories. Defence in depth: realpath + startswith check.
        proposals_root = os.path.realpath(out)

        def _inside_proposals(p):
            return path_under(p, proposals_root)

        # EV-14: EVERY refusal carries `ok: False`. These branches answered a bare
        # `{"error": …}` (truthy dict, no verdict), so a caller that only read `ok`
        # saw a success. One shape for the whole action set.
        if action == "verify":
            if not path:
                return {"ok": False, "error": "path required for action=verify"}
            if not _inside_proposals(path):
                return {"ok": False,
                        "error": "verify path must be under %s" % proposals_root}
            # c24e39182629: a mined draft has no check.py yet — synth it first, or every
            # verify answered "can't open file …/check.py" (the documented
            # mine -> verify -> promote loop dead-ended on its first step).
            ready = skills_miner.ensure_check(path)
            if not ready.get("ok"):
                return {"ok": False,
                        "error": ready.get("error") or "draft is not verifiable"}
            # The incumbent's counts are OPTIONAL evidence: pass the keyword only
            # when the caller supplied them, so an injected verify (tests, a
            # wrapper) keeps its older signature.
            _bc = args.get("baseline_counts")
            rep = (skills_miner.verify(path, baseline_counts=_bc) if _bc
                   else skills_miner.verify(path))
            _pub("improve.verify", path=path, green=bool(rep.get("green")))
            return {"ok": True, "synth": bool(ready.get("synth")), "verify": rep}
        if action == "promote":
            if not path:
                return {"ok": False, "error": "path required for action=promote"}
            if not _inside_proposals(path):
                return {"ok": False,
                        "error": "promote path must be under %s" % proposals_root}
            # promote refuses an unverified draft with "the sandbox check did not
            # go green", which a fresh draft cannot even run: state the real reason.
            ready = skills_miner.ensure_check(path)
            if not ready.get("ok"):
                return {"ok": False,
                        "error": ready.get("error") or "draft is not verifiable"}
            res = skills_miner.promote(path, supersede=bool(args.get("supersede")))
            if res.get("ok"):
                _pub("improve.archived", name=res.get("name"), rel=res.get("rel"))
            return res
        if action == "discard":
            # 2026-12-10: the store grew without a way OUT (192 drafts, 2 archived
            # skills). A discard MOVES the folder under `<proposals>/_discarded`,
            # so `list_drafts` stops counting it and nothing is deleted.
            if not path:
                return {"ok": False, "error": "path required for action=discard"}
            if not _inside_proposals(path):
                return {"ok": False,
                        "error": "discard path must be under %s" % proposals_root}
            res = improve.discard_draft(path)
            _pub("improve.discard", name=res.get("name") or "", ok=bool(res.get("ok")))
            return res
        if action == "forge":
            # EV-11: the mining lane's executive arm — a replayable draft becomes a
            # REAL Matrix tool that is tested and verified before it stays. One
            # implementation (`skills_miner.forge_from_draft`), which also records the
            # outcome on the draft and in the ledger.
            if not path:
                return {"ok": False, "error": "path required for action=forge"}
            if not _inside_proposals(path):
                return {"ok": False,
                        "error": "forge path must be under %s" % proposals_root}
            res = skills_miner.forge_from_draft(
                path, name=str(args.get("name") or ""),
                description=str(args.get("content") or ""))
            _pub("improve.forge", matrix_tool=res.get("matrix_tool"),
                 ok=bool(res.get("ok")))
            return res
        if action == "abstract":
            # EV-22: the abstraction step the operator asked for ("il forge
            # produce bundle da pattern di sequenza, non capisce il significato").
            # ONE single-shot call names the capability and says whether the
            # repeat IS one; the record lands on the draft and is what a forge
            # then uses as the module's name and description.
            if not path:
                return {"ok": False, "error": "path required for action=abstract"}
            if not _inside_proposals(path):
                return {"ok": False,
                        "error": "abstract path must be under %s" % proposals_root}
            res = improve.abstract_draft(path, model=args.get("model") or None)
            _pub("improve.abstract", compact=bool(res.get("compact")),
                 name=res.get("name") or "")
            return res
        if action == "evolve":
            # d76702ab754e: stage 2 is `improve.evolve_once` — the SAME flow the end-of-turn
            # pass runs. This branch used to re-implement mine -> pipeline -> collect
            # archived, so "what does evolve do?" had two answers.
            # EV-17: this call is a GATED tool, so a human already approved this run
            # and its code arm may write; the background pass has no such approval and
            # therefore proposes the same bundle instead (see evolve_once).
            reports = improve.evolve_once(note=str(args.get("reason", "")),
                                          allow_code=True)
            for r in reports:
                _pub("improve.evolve", pattern=r["pattern"], green=r["green"])
            return {"ok": True, "evolved": len(reports), "reports": reports}
        try:
            # Self-maintenance: sweep junk drafts before mining — single-tool
            # repeats and, since 94d1bdc3d0b0, any draft below the configured min_len
            # (the legacy 2-tool backlog is a generic pair, not a skill).
            # 2a1814818420: the sweep belongs to `improve.sweep_drafts()` (one owner);
            # this branch only reports what it removed.
            pruned = improve.sweep_drafts()
            paths = improve.mine_once(note=str(args.get("reason", "")))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "mine failed: %s" % e}
        recs = []
        # ad35cd6329db: a bare tool sequence has NO purpose, so it is not a proposal.
        # This branch used to publish one `improve.proposal` card per draft with
        # no `content` and no `id` (only a path), so the chat filled with
        # "improvement proposal (skill)" cards that said nothing, could not be
        # approved (the card's id was the SSE sequence number) and never reached
        # the approval inbox. Mined drafts stay on disk as material; a proposal
        # only exists once someone can state what it does (scope=skill + content).
        for p in paths[:10]:
            recs.append({"path": p, "status": "draft"})
        out_rec = {"ok": True, "mined": len(recs), "drafts": recs,
                   "note": "drafts only — a mined tool sequence is not a proposal; "
                           "pass scope=skill with a description of what it does to propose it"}
        if pruned:
            out_rec["pruned_junk"] = len(pruned)
        return out_rec
    if scope not in ("skill", "project", "global"):
        return {"ok": False,
                "error": "invalid scope %r; use exactly skill, project, or global"
                         % scope}
    if not content:
        return {"ok": False, "error": "content required for action=propose"}
    if improve.AGENT_WRITE.get(scope) == "forbidden":
        return {"ok": False, "error": "scope %r is not writable by the agent" % scope}
    # JAG-451: honour the `proposals` approval policy (Settings ▸ Tools & approvals).
    pol = improve.approval_kind("proposals")
    if pol == "denied":
        return {"ok": False, "error": "proposals are DENIED by policy (Settings ▸ Tools & approvals)"}
    # 2a1814818420: a skill proposal may point at ONE mined draft. Without this binding the
    # documented flow (mine -> say what it does -> approve) dead-ended: approval
    # refused every skill proposal with "the drafted skill folder is missing",
    # because nothing ever set `target_path`. Same containment rule as verify.
    target = ""
    if scope == "skill":
        want = str(args.get("path", "") or "").strip()
        if want:
            root = os.path.realpath(improve.DRAFT_DIR)
            if not path_under(want, root):
                return {"ok": False, "error": "draft path must be under %s" % root}
            target = want
    rec = improve.propose(scope, content, reason=str(args.get("reason", "")),
                          target_path=target)
    try:
        from longrun.core import server as _srv
        _srv.publish("improve.proposal", **rec)
    except Exception:  # noqa: BLE001 — the event must never break the tool
        pass
    applied = False
    if pol == "auto" and scope in ("project", "global"):
        try:
            improve.decide(rec["id"], "approve")       # AUTO: apply without asking
            applied = True
            rec = improve.get_proposal(rec["id"]) or rec
        except Exception:  # noqa: BLE001
            pass
    # 2026-12-30: a proposal the policy will NOT auto-apply must not vanish into
    # the store. Eight registry proposals sat pending for 13 days and no surface
    # ever said so; `wake_pending` reaches the operator with the count of the
    # OTHER pending proposals and the oldest one's age (it is a NO-OP unless the
    # policy is 'required', so an auto-applied proposal wakes nobody).
    wake = {}
    if not applied:
        try:
            wake = improve.wake_pending(rec, pol=pol) or {}
        except Exception:  # noqa: BLE001 — a missing channel never breaks a proposal
            wake = {}
    return {"ok": True, "proposal": rec, "applied": applied,
            "pending_backlog": {k: wake.get(k) for k in ("pending", "oldest_age_days", "oldest", "by_scope") if k in wake},
            "wake": wake.get("notice") or ""}


def _improve_backlog(args, run_id):
    """The undecided proposal backlog as ONE cheap read (2026-12-30).

    Derived from the SAME listing the approval inbox shows (`list_proposals`),
    never a second truth: {pending, oldest_age_days, oldest, by_scope}. A routine
    or the operator asks this instead of walking the proposals directory.
    """
    try:
        from longrun.util import improve as _imp
        backlog = _imp.pending_backlog()
        backlog["stdout"] = ("%d pending proposal(s), oldest %s day(s)%s"
                             % (backlog.get("pending", 0),
                                backlog.get("oldest_age_days", 0.0),
                                (" — " + ", ".join("%s:%d" % (k, v)
                                  for k, v in sorted((backlog.get("by_scope") or {}).items())))
                                if backlog.get("by_scope") else ""))
        return {"ok": True, **backlog}
    except Exception as exc:  # noqa: BLE001 — a read must answer, not crash
        return {"ok": False, "error": "backlog read failed: %s" % exc}


def _reconcile(args, run_id):
    """JAG-263: agent-callable RECORDING of sessions orphaned by a hard restart.

    2026-12-31 (operator): the sweep no longer writes an error banner — an
    interrupted turn resumes in place (the boot `inflight.recover`), and the
    honest "could not resume" banner is owned by that resume path. So this tool
    RECORDS the interruption (`sess["interrupted"]`, the stamp the resume reads)
    and releases the plan; the continuation is delivered by recovery, not here.
    """
    try:
        from longrun.core import server
        sid = (args.get("session") or "").strip() or None
        n = server.reconcile_orphan_turns(session=sid)
        return {"ok": True, "reconciled": n, "session": sid,
                "observation": "reconciled %d session(s)" % n}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "reconcile failed: %s" % e}


def _hms(ts):
    """Clock label (HH:MM:SS) for a stored epoch timestamp; '--:--:--' if invalid."""
    try:
        return time.strftime("%H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return "--:--:--"


def _render_transcript(sess, limit=30, tail=False):
    """Flatten one session into an ordered, model-readable log.

    Merges the three side stores by timestamp: `messages` (the real turns),
    `tool_cards` (every tool call + result) and `injects` (harness steering that
    never reaches the model). Without this the coordinator could only see raw
    JSON — unusable in context — so "why is coder 1 failing" stayed unanswerable.
    """
    evs = []
    # Round 19: a message prints its INDEX, because that is the address
    # `sessions.model_counterfactual` intervenes on. Without it the agent could
    # read a transcript but never name the message it wanted to change.
    for _i, _m in enumerate(sess.get("messages", []) or []):
        evs.append((_m.get("ts") or 0,
                    "#%d %s: %s" % (_i, str(_m.get("role", "?")).upper(),
                                    _truncate(provenance.escape_role_labels(
                                        str(_m.get("content", "")).strip()), 2000))))
    for c in sess.get("tool_cards", []) or []:
        body = c.get("error") or c.get("result") or ""
        ec = c.get("exit_code")
        bad = (not c.get("ok")) or (isinstance(ec, int) and ec != 0)
        label = "FAIL" if bad else "ok"
        if isinstance(ec, int):
            label += " exit=%d" % ec
        evs.append((c.get("ts") or 0,
                    "TOOL %s(%s) -> %s\n    %s"
                    % (c.get("tool"), _truncate(str(c.get("args", "")), 200),
                       label, _truncate(str(body).strip(), 700))))
    for j in sess.get("injects", []) or []:
        evs.append((j.get("ts") or 0,
                    "HARNESS(%s): %s" % (j.get("kind"),
                                         _truncate(str(j.get("text", "")).strip(), 600))))
    evs.sort(key=lambda x: x[0])
    evs = (evs[-limit:] if tail else evs[:limit])
    # 2026-11-11 (operator): the transcript header advertised the legacy session id,
    # so every agent that read a teammate (or the Architect) learned that word instead
    # of the agent's NAME. The name leads; the A-id rides in brackets; the raw id only
    # when the session has no agent record at all.
    _sid = sess.get("id")
    try:
        from longrun.agent import agents as _agents
        _rec = _agents.REGISTRY.resolve(_sid) or {}
    except Exception:  # noqa: BLE001 — a header must never break a transcript
        _rec = {}
    _who = _rec.get("name") or _sid
    if _rec.get("id"):
        _who = "%s (%s)" % (_who, _rec.get("id"))
    head = ("agent %s | workspace=%s | %d message(s), %d tool card(s), "
            "%d harness note(s)\n"
            % (_who, sess.get("workspace") or "-",
               len(sess.get("messages", []) or []), len(sess.get("tool_cards", []) or []),
               len(sess.get("injects", []) or [])))
    body = "\n".join("%s  %s" % (_hms(e[0]), e[1]) for e in evs) or "  (empty transcript)"
    return _truncate(head + body, 24000)


def _session_id(ref):
    """Canonical session id for a target written as a NAME, an A-id or a session id.

    2026-11-11 (operator): "la sessione Architect va chiamata con Architect dai tool
    send message etcetera". The name is what the model reads in
    `sessions.list` and what the operator says; the session id is a machine key, so a
    target is resolved HERE once, before any gate or delivery. An unknown ref is
    returned unchanged, so the caller's own error still names it.
    """
    ref = str(ref or "").strip()
    if not ref:
        return ref
    try:
        from longrun.agent import agents as _agents
        rec = _agents.REGISTRY.resolve(ref)
        if rec and rec.get("session"):
            return str(rec["session"])
    except Exception:  # noqa: BLE001 — an org hiccup must not block a target
        pass
    return ref


def _may_message(caller, target, verb="message"):
    """(ok, why): may `caller` message or READ `target`'s session?

    Round 56: a READ is not a message. A session always reads its OWN transcript
    (the harness's own rules say "read the stored history before re-briefing"),
    and a refusal names the act it refused. Measured 2026-11-18: the register's
    `sessions.read · permission` row held `a session cannot message itself` (an
    agent reading its own history) and `… are in different teams — message inside
    your team` (a read told to message). The relationships below are the SAME for
    both acts; only the self case and the wording differ.

    The session rule (operator, 2026-11-10), in plain words:
      · the same TEAM may always talk (siblings included) — a message is not a
        job, and `job.*` keeps its own subtree rule;
      · a manager and its reports may talk in both directions;
      · the Architect is reachable ONLY by a team's TOP leader (an agent with no
        manager); a team may have more than one, and each of them qualifies;
      · sideways ACROSS teams is refused (`126`), and a Teamorg grant does not
        widen any of this.
    The Architect itself and a caller with no org record (the operator's own
    chat) are unrestricted.
    """
    caller = str(caller or "").strip()
    target = str(target or "").strip()
    if not target:
        return False, "session required"
    if not caller:
        return True, ""   # no run id: the operator's CLI / REST hand
    try:
        from longrun.agent import architect as _arch
        from longrun.agent import agents as _agents
        # The Architect (and its stateless runs) and the Telegram twin are the
        # operator's own hand: unrestricted.
        if _arch.is_architect_session(caller) or _arch.is_system_session(caller):
            return True, ""
        me = _agents.REGISTRY.resolve(caller)
        if not me:
            return True, ""   # a plain chat: the operator is the one typing in it
        tgt = _agents.REGISTRY.resolve(target)
        if tgt and tgt["id"] == me["id"]:
            if verb == "read":
                return True, ""   # your own transcript is yours
            return False, "a session cannot %s itself through this tool" % verb
        # The Architect is the ROOT: only a team's top leader may address it.
        _arch_target = (_arch.is_architect_session(target)
                        or bool(tgt and _arch.is_architect_session(
                            str(tgt.get("session") or ""))))
        if _arch_target:
            # ONE effective predicate (J53): an explicit allow_architect bool
            # on the caller's session record wins; else team-top (has reports,
            # no same-team manager above). Same rule as access_from_record.
            _sess_me = None
            _load_failed = False
            try:
                from longrun.memory import stores as _stores_gate
                _sess_me = _stores_gate.load_session(caller)
                if _sess_me is None:
                    # Caller may be an A-id: fall back to THIS agent's own
                    # session record (me is the caller, resolved above).
                    _own = str(me.get("session") or "")
                    _sess_me = _stores_gate.load_session(_own) if _own else None
                if _sess_me is None:
                    _load_failed = True  # no caller record: fail closed
            except Exception:  # noqa: BLE001 — fail closed below
                _load_failed = True
            _explicit = (_sess_me or {}).get("allow_architect")
            if isinstance(_explicit, bool):
                if _explicit:
                    return True, ""
            elif not _load_failed and _agents.REGISTRY.is_team_top(me["id"]):
                return True, ""
            return False, ("the Architect is reachable only by a team's top "
                           "leader (has reports, no same-team manager above) "
                           "— ask yours")
        if not tgt:
            # 2026-11-11: an UNKNOWN id deserves the truth, not a permission message
            # (a typo that reads "you are not allowed" is a lie, and it hides the
            # one hint that fixes it). A session that EXISTS but has no org record
            # keeps the org refusal.
            try:
                from longrun.core import server as _server_lookup
                _exists = bool(_server_lookup.load_session(target))
            except Exception:  # noqa: BLE001 — a lookup failure stays a refusal
                _exists = False
            if not _exists:
                return False, (
                    "no such session: %s (use action=list to find it, action=read "
                    "to check the reply)" % target)
            return False, (
                "target session %r is not in the org chart — an agent may only "
                "reach its own team" % target)
        # Same team: messaging is free in both directions, siblings included.
        if set(_agents.REGISTRY.teams_for(me["id"])) & set(
                _agents.REGISTRY.teams_for(tgt["id"])):
            return True, ""
        # Same reporting line: down to your subtree, up to your manager chain.
        if tgt["id"] in _agents.REGISTRY.subtree(me["id"]):
            return True, ""
        if me["id"] in _agents.REGISTRY.subtree(tgt["id"]):
            return True, ""
        if verb == "read":
            return False, ("%s and %s are in different teams — read your own "
                           "transcript, your team's, up your reporting line, or "
                           "the Architect's (top leaders only)"
                           % (me.get("id"), tgt.get("id")))
        return False, ("%s and %s are in different teams — message inside your "
                       "team, up to its top leader, or to the Architect"
                       % (me.get("id"), tgt.get("id")))
    except Exception as e:  # noqa: BLE001 — an org hiccup must not widen access
        return False, "org lookup failed: %s" % str(e)[:120]


def _may_manage(caller, target):
    """(ok, why): may `caller` run a DESTRUCTIVE op on `target`'s session?

    2026-11-10 (operator): every chief, at every level, over its whole reporting
    line — never upward or sideways. Unknown agents are refused.
    2026-11-15 (operator): *"every agent can compact/reset its session"* — the
    caller acting on ITS OWN session is always allowed; this rule only governs
    somebody else's. The Architect stays above every team.
    """
    caller = str(caller or "").strip()
    target = str(target or "").strip()
    if not target:
        return False, "session required"
    if not caller:
        return False, "no calling session in scope"
    if caller == target:
        return True, ""
    try:
        from longrun.agent import architect as _arch
        if _arch.is_architect_session(caller) or _arch.is_system_session(caller):
            # The Architect (and the Telegram twin) is above every team and is the
            # operator's own hand (dd480e9b20bb). A Teamorg grant is NOT this: it unlocks
            # config tools only.
            return True, ""
    except Exception:  # noqa: BLE001 — fall through to the org rule
        pass
    try:
        from longrun.agent import agents as _agents
        if _agents.REGISTRY.can_manage(caller, target):
            return True, ""
        mgr = _agents.REGISTRY.resolve(caller)
        tgt = _agents.REGISTRY.resolve(target)
    except Exception as e:  # noqa: BLE001 — an org hiccup must not widen access
        return False, "org lookup failed: %s" % str(e)[:120]
    if mgr is None:
        return False, "the calling session is not in the org chart"
    if tgt is None:
        return False, "the target session is not in the org chart"
    return False, ("%s is not below %s in the reporting line"
                   % (tgt.get("id"), mgr.get("id")))


def _compact_now(sid, force=False):
    """The ONE manual compaction of `sid` (context.compact and sessions.compact)."""
    from longrun.core import httpapi
    info = httpapi.context_usage(session_id=sid)
    if info.get("error"):
        return {"ok": False, "error": info["error"], "backend": "host",
                "sandboxed": False}
    if not force and not info.get("over_threshold"):
        return {"ok": False, "exit_code": 0, "session": sid, "info": info,
                "error": ("context is at %.1f%% (trigger %s%%) — below the policy "
                          "threshold; refusing a destructive compaction. Pass "
                          "force=true only when the user explicitly asked."
                          % (float(info.get("pct") or 0),
                             info.get("auto_compact_pct", 70))),
                "backend": "host", "sandboxed": False}
    stats = httpapi.compact_session(sid, origin="tool")
    if stats.get("error"):
        return {"ok": False, "error": stats["error"], "backend": "host",
                "sandboxed": False}
    out = ("compact[%s]: %d -> %d msgs | %d -> %d tokens | "
           "compacted=%d kept=%d summary=%s"
           % (sid, stats.get("input_messages", 0),
              stats.get("messages_after", 0),
              stats.get("input_tokens", 0), stats.get("tokens_after", 0),
              stats.get("compacted", 0), stats.get("kept", 0), stats.get("summary")))
    return {"ok": True, "exit_code": 0, "session": sid, "stats": stats,
            "stdout": out, "backend": "host", "sandboxed": False}


def _ledger_text(sid):
    """The thread ledger text, with a MODEL-SUMMARY fallback when it is EMPTY.

    2026-12-11: `render` prints a fixed "no groups yet" line for a session whose
    ledger has no groups — the ONLY answer a coordinator got, even for a session
    that has chatted for hours (its ledger can be empty while the transcript is
    not). That tells nothing about whether the session is worth REUSING.

    ONE implementation for BOTH doors (`sessions.peek` and `chapters list`):
    they share the ledger render, so they share its fallback. Read-only — the
    summarizer is called WITHOUT applying it (`compact_session` would rewrite
    `sess["messages"]`; peek must never mutate the transcript). The summarizer
    is the SAME `httpapi.summarize_with_llm` the compaction button wires, so
    routing, map-reduce and the extractive fallback are not duplicated here.
    Any failure (import, raise, None) returns the fixed string: a peek must
    never break delegation.
    """
    from longrun.memory import threads as _th
    text = _th.render(sid)
    try:
        if _th.has_groups(sid):
            return text
        from longrun.core import server as _srv
        sess = _srv.load_session(sid) or {}
        msgs = sess.get("messages") or []
        if not msgs:
            return text   # genuinely empty: the fixed string is the honest answer
        from longrun.core import httpapi
        summary = httpapi.summarize_with_llm(msgs, session=sid, meta={})
        if not summary:
            return text
        return ("THREAD LEDGER: empty — model summary of the transcript instead "
                "(read-only, not applied):\n" + str(summary))
    except Exception:  # noqa: BLE001 — the peek must never break delegation
        return text


def _sessions(args, run_id):
    """Inspect, message and await responses from another session.

    The Master could delegate a subjob to a teammate but had NO tool to look at
    that teammate's chat: no DISCOVERY (which session is 'coder 1'?) and no clean
    transcript (raw `data/sessions/*.json` is unusable in context). So "understand
    why coder 1 is failing and help it" was impossible. `action=send` is
    asynchronous; the sender can continue other work. `action=wait` returns the
    peer's assistant reply after its current turn finishes. `action=read` can
    inspect the live transcript while the peer is working.
    """
    from longrun.core import server
    action = str(args.get("action", "list") or "list").strip().lower()
    if action == "wait":
        # Thin shell: the bounded wait lives in `util.delivery.wait_on`
        # (one engine for sessions.wait and agentcall.wait). This only maps
        # the pure result onto the tool envelope.
        _mid = str(args.get("message_id") or "").strip()
        if not _mid:
            return {"ok": False, "exit_code": 64, "error": "message_id required for action=wait",
                    "backend": "host", "sandboxed": False}
        try:
            _timeout = float(args.get("timeout_secs", 180))
        except (TypeError, ValueError):
            _timeout = 180.0
        _res = _delivery.wait_on(_mid, _timeout, caller_session=run_id)
        if not _res.get("ok"):
            _out = {"ok": False, "exit_code": 1, "state": _res.get("state") or "error",
                    "message_id": _mid,
                    "error": _res.get("error") or "wait failed",
                    "backend": "host", "sandboxed": False}
            for _k in ("session", "job", "ended"):
                if _res.get(_k) is not None:
                    _out[_k] = _res.get(_k)
            return _out
        if _res.get("state") == "done":
            return {"ok": True, "exit_code": 0, "state": "done",
                    "message_id": _mid, "session": _res.get("session"),
                    "job": _res.get("job"), "ended": _res.get("ended"),
                    "reply": _res.get("reply") or "",
                    "stdout": _res.get("stdout") or "",
                    "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "state": "running",
                "steer_pending": bool(_res.get("steer_pending")),
                "message_id": _mid, "session": _res.get("session") or "",
                "job": _res.get("job"),
                "stdout": _res.get("stdout") or "",
                "backend": "host", "sandboxed": False}
    if action in ("reset", "clear", "wipe"):
        # 2026-11-10 (operator): a chief frees the context of its own team. The
        # permission is the reporting line, any level (agents.can_manage).
        target = _session_id(args.get("session") or args.get("to") or "")
        ok, why = _may_manage(run_id, target)
        if not ok:
            return {"ok": False, "exit_code": 1, "session": target, "stdout": "",
                    "stderr": "", "error": "reset refused: %s" % why,
                    "backend": "host", "sandboxed": False}
        from longrun.memory.stores import clear_session
        # d0362808ddb2: a turn clearing ITSELF must not queue on its own turn lock — the
        # turn is blocked awaiting this call, and a batch item runs on a pool
        # worker, so the blocking acquire deadlocked the turn (2026-11-15 18:38).
        got = clear_session(target, from_turn=(str(run_id or "").strip() == target))
        if got is None:
            # BUG-016: same not-found envelope (text kept for existing matchers).
            return {"ok": False, "exit_code": 1, "code": "not_found",
                    "subject": target, "session": target, "stdout": "",
                    "stderr": "", "error": "no such session: %s" % target,
                    "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "session": target,
                "stdout": ("reset[%s]: transcript, tool cards and harness injections "
                           "wiped; a running turn in that session was aborted. "
                           "Same topic with uncommitted work should have used "
                           "sessions.stop (halt, keep transcript) + sessions.peek, "
                           "not reset — reset is for a NEW topic only."
                           % target),
                "stderr": "", "backend": "host", "sandboxed": False}
    if action in ("reset_all", "reset-all", "wipe_all"):
        # 2026-12-27 (operator): "reset all sessions" in ONE call, as an
        # ADDITION to single `sessions.reset` (unchanged above). Same rules
        # per session (`_may_manage` + `clear_session`, from_turn for self);
        # peers first, the CALLER's own session LAST so the result is built
        # before its turn is aborted; a refusal/failure is reported per
        # session and never stops the rest.
        from longrun.memory.stores import clear_session
        caller = str(run_id or "").strip()
        _ids = []
        for _r in (server.list_sessions() or []):
            _sid = str((_r or {}).get("id") or "").strip()
            if _sid and _sid not in _ids:
                _ids.append(_sid)
        # 2026-12-28: never clear the CALLER mid-turn (aborted its own turn,
        # then empty-reply fallback closed it). Exclude caller -> skipped_self.
        _ordered = [s for s in _ids if s != caller]
        _skipped_self = caller if caller in _ids else None
        _done, _skipped, _failures = [], [], []
        for _sid in _ordered:
            _ok, _why = _may_manage(run_id, _sid)
            if not _ok:
                _skipped.append({"session": _sid,
                                 "error": "reset refused: %s" % _why})
                continue
            _got = clear_session(_sid, from_turn=(caller == _sid))
            if _got is None:
                _failures.append({"session": _sid,
                                  "error": "no such session: %s" % _sid})
            else:
                _done.append(_sid)
        _ok_all = not _failures
        return {"ok": _ok_all, "exit_code": 0 if _ok_all else 1,
                "count": len(_done), "reset": _done, "skipped": _skipped,
                "skipped_self": _skipped_self,
                "failures": _failures,
                "stdout": ("reset_all: reset %d session(s) %s; skipped %d %s; "
                           "failed %d %s. Caller excluded (skipped_self=%s, "
                           "never reset mid-turn). Single-session reset stays `sessions.reset`."
                           % (len(_done), _done, len(_skipped),
                              [s["session"] for s in _skipped], len(_failures),
                              [f["session"] for f in _failures], _skipped_self)),
                "stderr": "", "backend": "host", "sandboxed": False}
    if action == "compact":
        # Same permission; the compaction policy (threshold vs force) is the ONE
        # shared by context.compact, so the two doors cannot disagree.
        target = _session_id(args.get("session") or args.get("to") or "")
        ok, why = _may_manage(run_id, target)
        if not ok:
            return {"ok": False, "exit_code": 1, "session": target, "stdout": "",
                    "stderr": "", "error": "compact refused: %s" % why,
                    "backend": "host", "sandboxed": False}
        return _compact_now(target, bool(args.get("force")))
    if action in ("stop", "abort", "kill", "cancel", "terminate"):
        # Full control: a coordinator (any level) hard-stops an agent it dispatched
        # below it. Permission = the reporting line (same `_may_manage` a reset
        # uses), so it can never be aimed upward or sideways.
        # 2026-12-31 (operator, measured): a stop reported ok=True yet the target
        # kept running. The stop is now (a) resolved to the CURRENT live session,
        # (b) actually delivered — a DURABLE stop flag (survives a restart) + the
        # live runs + the session's own processes and detached jobs — and (c) READ
        # BACK, so the result is the MEASURED post-state, never a bare ack. An
        # unresolvable target is refused, not silently flagged.
        from longrun.core import events as _ev
        _stop_target = _session_id(args.get("session") or args.get("to") or "")
        _stop_ok, _stop_why = _may_manage(run_id, _stop_target)
        if not _stop_ok:
            return {"ok": False, "exit_code": 1, "session": _stop_target, "stdout": "",
                    "stderr": "", "error": "stop refused: %s" % _stop_why,
                    "backend": "host", "sandboxed": False}
        # A target that PASSED the reporting-line gate but names no live session is
        # refused LOUDLY (an unresolvable address must never be a silent no-op ack).
        _known = {str((_r or {}).get("id") or "") for _r in (server.list_sessions() or [])}
        if _stop_target not in _known:
            return {"ok": False, "exit_code": 1, "code": "not_found",
                    "session": _stop_target, "stdout": "", "stderr": "",
                    "error": ("stop refused: no such session %r — resolve the agent "
                              "first (an `A<n>` id resolves to its current live "
                              "session via sessions.list)" % _stop_target),
                    "backend": "host", "sandboxed": False}
        _was = bool(_ev.session_active(_stop_target))
        _ares = _delivery.abort(_stop_target, by=run_id, reason="sessions.stop")
        if not _ares.get("ok"):
            return {"ok": False, "exit_code": 1, "session": _stop_target, "stdout": "",
                    "stderr": "", "error": _ares.get("error") or "abort failed",
                    "backend": "host", "sandboxed": False}
        # Interrupt what the session is RUNNING so the flag can take effect NOW: its
        # terminal child / sandbox job (the operator Stop's own door) and its
        # detached background jobs.
        try:
            from longrun.core import httpapi as _httpapi
            _procs = _httpapi.abort_session_processes(_stop_target)
        except Exception:  # noqa: BLE001 — a kill hiccup must not hide the read-back
            _procs = {}
        try:
            from longrun.tools import bgjobs as _bg
            _jobs = _bg.stop_for_session(_stop_target)
        except Exception:  # noqa: BLE001
            _jobs = []
        # READ BACK the MEASURED post-state (bounded). An unverified ack is not a
        # result: the caller's narration must be groundable in what this returns.
        _deadline = time.monotonic() + 5.0
        while time.monotonic() < _deadline and _ev.session_active(_stop_target):
            time.sleep(0.25)
        _running = bool(_ev.session_active(_stop_target))
        _inflight = None
        try:
            from longrun.core import turnstate as _ts
            _inflight = (_ts.load(_stop_target) or {}).get("pending_tool") or None
        except Exception:  # noqa: BLE001
            pass
        _stopped = not _running
        if _stopped:
            _reason = ("stopped — read back running=false" if _was
                       else "not running (nothing to stop)")
        else:
            _reason = ("turn still running (in-flight tool %r) — it aborts at its "
                       "next loop boundary" % ((_inflight or {}).get("tool") or "?"))
        return {"ok": _stopped, "exit_code": 0 if _stopped else 1,
                "session": _stop_target, "stopped": _stopped,
                "was_running": _was, "running": _running,
                "in_flight": _inflight,
                "killed": {"processes": _procs, "jobs": _jobs},
                "aborted_runs": _ares.get("aborted_runs") or [],
                "reason": _reason,
                "stdout": ("stop[%s]: %s (durable stop; survives a restart)"
                           % (_stop_target, _reason)),
                "stderr": "", "backend": "host", "sandboxed": False}
    if action in ("goal", "assign", "set_objective"):
        # Durable objective: deliver `/goal <objective>` to the target so its next
        # turn runs the SAME evidence-backed goal loop the operator's `/goal`
        # command starts (`GOAL_CMD` in httpapi). A running peer is steered; an
        # idle peer starts a goal turn. Same org rule as `send` (a work command).
        target = _session_id(args.get("session") or args.get("to") or "")
        objective = str(args.get("objective") or args.get("message")
                        or args.get("text") or "").strip()
        if not target or not objective:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session and objective required for action=goal",
                    "backend": "host", "sandboxed": False}
        from longrun.util import textkit as _tk
        _ph = _tk.message_placeholder_reason(objective)
        if _ph:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "goal refused: objective is a placeholder — %s" % _ph,
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, target)
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": target, "stdout": "", "stderr": "",
                    "error": "goal refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        payload = "/goal " + objective
        from longrun.util import inbox as inbox_mod
        res = inbox_mod.deliver(target, payload, from_session=run_id)
        if not res.get("ok"):
            err = str(res.get("error") or "delivery failed")
            if "no such session" in err:
                err += " (use action=list to find it)"
            return {"ok": False, "exit_code": 1, "stdout": "", "stderr": "",
                    "error": err, "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "session": target,
                "mode": res.get("mode") or "turn",
                "stdout": ("goal[%s]: `/goal %s` delivered (%s). The target now runs "
                           "its durable goal loop. %s"
                           % (target, objective, res.get("mode") or "turn",
                              inbox_mod.report(res.get("mode") or "turn",
                                               session=target))),
                "stderr": "", "backend": "host", "sandboxed": False}
    if action in ("send", "message", "tell", "ask"):
        # JAG-532/534: send never waits. A running peer gets a steer; an idle
        # peer gets a real server-side turn. `sessions.wait` is a separate call,
        # so the sender can continue other work while the peer responds.
        # Thin shell: the delivery lives in `util.delivery.send` (one engine
        # for the message-box, sessions.* and agentcall.*). Gate first, then
        # deliver, then map the pure result onto the tool envelope.
        _tgt = _session_id(args.get("session") or args.get("to") or "")
        _text = str(args.get("message") or args.get("text") or "").strip()
        if not _tgt or not _text:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session and message required for action=send",
                    "backend": "host", "sandboxed": False}
        # d28ea72b2601: placeholder guard (shared with job.create aims) —
        # refuse BEFORE any delivery/idempotency bookkeeping, cause named.
        from longrun.util import textkit as _tk
        _ph = _tk.message_placeholder_reason(_text)
        if _ph:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "send refused: message is a placeholder — %s" % _ph,
                    "backend": "host", "sandboxed": False}
        # 20261229-2310: a message that cites a brief path which is NOT on disk
        # sends the peer hunting for a file that does not exist. Refuse with the
        # cause named; the sender either fixes the path or inlines the brief.
        _miss = _missing_brief_paths(_text)
        if _miss:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": ("send refused: the message cites a brief path that "
                              "does not exist on disk — %s. Fix the path, or "
                              "carry the brief INLINE in the message (a scratch "
                              "file is gitignored and does not travel to a "
                              "linked worktree)." % ", ".join(_miss)),
                    "missing_brief_paths": _miss,
                    "backend": "host", "sandboxed": False}
        # dd480e9b20bb: a send is a WORK command (an idle peer starts a turn), so it obeys
        # the org relationship BEFORE any delivery or idempotency bookkeeping.
        _mok, _mwhy = _may_message(run_id, _tgt)
        if not _mok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": _tgt, "stdout": "", "stderr": "",
                    "error": "send refused: %s" % _mwhy,
                    "backend": "host", "sandboxed": False}
        _sres = _delivery.send(_tgt, _text, from_session=run_id,
                               idempotency_key=str(args.get("idempotency_key") or ""),
                               via="sessions.send",
                               job=str(args.get("job") or ""),
                               subjob=str(args.get("subjob") or ""),
                               attempt=args.get("attempt") or 1)
        if not _sres.get("ok"):
            return {"ok": False, "exit_code": 1, "stdout": "", "stderr": "",
                    "error": _sres.get("error") or "delivery failed",
                    "backend": "host", "sandboxed": False}
        if _sres.get("duplicate"):
            # 2027-01-01 (restart-proof dispatch): the named subjob is already OPEN.
            # The retry is a no-op here too — the sender waits on the ORIGINAL hand-off
            # instead of preempting the turn that is working on it.
            return {"ok": True, "exit_code": 0, "session": _tgt,
                    "duplicate": True, "idempotent": True,
                    "job": _sres.get("job"), "subjob": _sres.get("subjob"),
                    "state": _sres.get("state") or "open",
                    "message_id": _sres.get("message_id"),
                    "stdout": _sres.get("stdout") or "",
                    "stderr": "", "backend": "host", "sandboxed": False}
        if _sres.get("idempotent"):
            return {"ok": True, "exit_code": 0, "session": _tgt,
                    "mode": _sres.get("mode") or "turn",
                    "job": _sres.get("job"), "message_id": _sres.get("message_id"),
                    "idempotent": True, "stdout": _sres.get("stdout") or "",
                    "stderr": "", "backend": "host", "sandboxed": False}
        if _sres.get("mode") == "steer":
            return {"ok": True, "exit_code": 0, "session": _tgt, "mode": "steer",
                    "handoff": bool(_sres.get("handoff")),
                    "message_id": _sres.get("message_id"),
                    "stdout": _sres.get("stdout") or "",
                    "stderr": "", "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "session": _tgt, "mode": "turn",
                "handoff": bool(_sres.get("handoff")),
                "job": _sres.get("job"), "message_id": _sres.get("message_id"),
                "stdout": _sres.get("stdout") or "",
                "stderr": "", "backend": "host", "sandboxed": False}
    if action in ("card", "tool"):
        # round 10: the compacted manifest prints `#<handle>`, so this is the
        # dereference (Folio L3, arXiv:2611.16627) — the full card instead of a
        # re-run of a call whose effects may already exist.
        sid = _session_id(args.get("session") or args.get("id") or "")
        handle = str(args.get("handle") or args.get("card") or "").strip()
        if not sid or not handle:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session and handle are required for action=card "
                             "(the handle is the #id printed in the manifest)",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "card refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        from longrun.memory.stores import card_by_handle, bounded_json
        card = card_by_handle(server.load_session(sid) or {}, handle)
        if not card:
            return {"ok": False, "exit_code": 1, "session": sid, "stdout": "",
                    "stderr": "", "error": "no card with that handle: %s" % handle,
                    "backend": "host", "sandboxed": False}
        view = {"id": card.get("id"), "tool": card.get("tool"), "ok": card.get("ok"),
                "exit_code": card.get("exit_code"), "ts": card.get("ts"),
                "node": card.get("node"),
                "args": str(card.get("args") or "")[:1500],
                "error": str(card.get("error") or "")[:1500],
                "result": str(card.get("result") or "")[:1500]}
        return {"ok": True, "exit_code": 0, "session": sid, "card": view,
                "stdout": bounded_json(view, 2000), "stderr": "",
                "backend": "host", "sandboxed": False}
    if action in ("counterfactual", "cf"):
        # Round 16: the causal instrument was operator-only (HTTP route + CLI), so
        # an agent asked "why did that step fail?" could only correlate. It can now
        # change ONE fact of a recorded PURE call and read the outcome flip
        # (REFLECT, arXiv:2606.09071) — same gate, same purity rule, same function
        # the route uses (`api_v02.counterfactual_run`).
        sid = _session_id(args.get("session") or args.get("id") or "")
        handle = str(args.get("handle") or args.get("card") or "").strip()
        if not sid or not handle:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session and handle are required for "
                             "action=counterfactual. The handle is the #id in the "
                             "compacted manifest, in `sessions tree`, or the id a "
                             "`sessions card` read returned.",
                    "backend": "host", "sandboxed": False}
        change = args.get("change")
        if isinstance(change, str):
            try:
                change = json.loads(change)
            except ValueError:
                return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                        "error": "change must be a JSON object of arguments, e.g. "
                                 "{\"command\": \"cat other.py\"}",
                        "backend": "host", "sandboxed": False}
        if not isinstance(change, dict) or not change:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "change is required: the ONE argument to change, e.g. "
                             "{\"path\": \"other.py\"} or {\"command\": \"ls src\"}",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "counterfactual refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        from longrun.core import api_v02 as _api
        res = _api.counterfactual_run(sid, handle, change,
                                      wait=args.get("wait", True), by="tool")
        if not res.get("ok"):
            return {"ok": False, "exit_code": 1, "session": sid, "handle": handle,
                    "stdout": "", "stderr": "",
                    "error": res.get("error") or "counterfactual refused",
                    "status_code": res.get("status"),
                    "backend": "host", "sandboxed": False}
        cmp_ = res.get("compare") or {}
        plan = res.get("plan") or {}
        repair = res.get("repair") or {}
        line = ("counterfactual %s on %s: changed %s -> %s"
                % (handle, plan.get("tool"), ", ".join(plan.get("changed") or []),
                   cmp_.get("verdict")))
        if cmp_.get("changed"):
            line += " (moved: %s)" % ", ".join(cmp_["changed"])
        if repair.get("repair"):
            line += " REPAIR: %s" % repair.get("why")
        elif repair.get("flip"):
            line += " (no repair: %s)" % repair.get("why")
        return {"ok": True, "exit_code": 0, "session": sid, "handle": handle,
                "verdict": cmp_.get("verdict"), "changed": cmp_.get("changed") or [],
                "fidelity": res.get("fidelity"), "caveat": res.get("caveat"),
                "purity": plan.get("purity"), "compare": cmp_, "repair": repair,
                "stdout": line, "stderr": "",
                "backend": "host", "sandboxed": False}
    if action in ("model_counterfactual", "model_cf"):
        # Round 18: HD-1's model branch. Replace ONE message of the stored
        # transcript, re-ask the model, compare its next ACTION. Nothing executes,
        # so this works even when the step under test was a write — the case a
        # step-level replay must refuse (harness/counterfactual.py).
        sid = _session_id(args.get("session") or args.get("id") or "")
        change = args.get("change")
        if isinstance(change, str):
            try:
                change = json.loads(change)
            except ValueError:
                return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                        "error": "change must be a JSON object, e.g. "
                                 "{\"content\": \"a different observation\"}",
                        "backend": "host", "sandboxed": False}
        if not sid or args.get("index") is None or not isinstance(change, dict) or not change:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session, index and change are required for "
                             "action=model_counterfactual. `index` is the 0-based "
                             "position of a USER message in the stored transcript "
                             "(-1 = the last); change is {\"content\": \"…\"}.",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "model counterfactual refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        from longrun.core import api_v02 as _api
        res = _api.model_counterfactual_run(sid, args.get("index"), change,
                                            args.get("model"), by="tool")
        if not res.get("ok"):
            return {"ok": False, "exit_code": 1, "session": sid,
                    "stdout": "", "stderr": "",
                    "error": res.get("error") or "model counterfactual refused",
                    "status_code": res.get("status"),
                    "backend": "host", "sandboxed": False}
        cmp_ = res.get("compare") or {}
        line = ("model counterfactual at message %s: %s"
                % (res.get("index"), cmp_.get("verdict")))
        if cmp_.get("moved"):
            line += " (moved: %s)" % ", ".join(cmp_["moved"])
        if res.get("dropped"):
            line += " [windowed: %d older message(s) dropped]" % res["dropped"]
        line += " [%s]" % res.get("model")
        return {"ok": True, "exit_code": 0, "session": sid,
                "index": res.get("index"), "model": res.get("model"),
                "verdict": cmp_.get("verdict"), "moved": cmp_.get("moved") or [],
                "dropped": res.get("dropped") or 0,
                "fidelity": res.get("fidelity"), "caveat": res.get("caveat"),
                "recorded_action": res.get("recorded_action"),
                "replayed_action": res.get("replayed_action"),
                "compare": cmp_, "usage": res.get("usage"),
                "stdout": line, "stderr": "",
                "backend": "host", "sandboxed": False}
    if action in ("counterfactual_chain", "cf_chain", "causal_chain"):
        # HD-1 residual: CausalFlow's causal score over a CHAIN, not one step. The
        # agent names several recorded steps; each is replayed with the SAME
        # single-step body, then aggregated so the ranking names the responsible
        # step — or says the trace has no single cause.
        sid = _session_id(args.get("session") or args.get("id") or "")
        steps = args.get("steps") if "steps" in args else args.get("chain")
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                steps = None
        if not sid or not isinstance(steps, list) or not steps:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session and steps are required for "
                             "action=counterfactual_chain. `steps` is a list of "
                             "{\"handle\": \"#h\", \"change\": {\"path\": \"x\"}} "
                             "entries — the same handle+change a single "
                             "counterfactual takes, one per recorded step.",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "counterfactual chain refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        from longrun.core import api_v02 as _api
        res = _api.counterfactual_chain_run(sid, steps, wait=args.get("wait", True),
                                            by="tool")
        if not res.get("ok"):
            return {"ok": False, "exit_code": 1, "session": sid,
                    "stdout": "", "stderr": "",
                    "error": res.get("error") or "counterfactual chain refused",
                    "status_code": res.get("status"),
                    "backend": "host", "sandboxed": False}
        sc = res.get("score") or {}
        cnt = sc.get("count") or {}
        line = ("causal chain over %d step(s): %s"
                % (cnt.get("total", 0), sc.get("verdict")))
        if sc.get("culprit"):
            line += " -> %s" % sc["culprit"]
        elif sc.get("ranking"):
            line += " (%s)" % ", ".join(sc["ranking"])
        return {"ok": True, "exit_code": 0, "session": sid,
                "verdict": sc.get("verdict"), "culprit": sc.get("culprit"),
                "ranking": sc.get("ranking") or [], "count": cnt,
                "fidelity": res.get("fidelity"), "caveat": res.get("caveat"),
                "score": sc, "stdout": line, "stderr": "",
                "backend": "host", "sandboxed": False}
    if action in ("peek", "summary", "outline", "thread"):
        # Lightweight reuse check before delegating to an EXISTING agent: todos +
        # justifications + TURN titles/summaries only, never the full transcript.
        # ONE implementation: the labelled procedure in `memory.threads` (render),
        # also behind `chapters list` — this door only re-targets it at another
        # session, it duplicates no function.
        sid = _session_id(args.get("session") or args.get("id") or args.get("to") or "")
        if not sid:
            return {"ok": False, "stdout": "", "stderr": "",
                    "error": "session required for action=peek (a session id, an A-id, "
                             "or an agent name; use action=list to find it)",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "peek refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        try:
            from longrun.memory import threads as _th
            text = _ledger_text(sid)
        except Exception as exc:  # noqa: BLE001 — the peek must never break delegation
            return {"ok": False, "session": sid, "stdout": "", "stderr": "",
                    "error": "peek failed: %s" % str(exc)[:200],
                    "backend": "host", "sandboxed": False}
        try:
            from longrun.core import events as _events
            running = _events.session_active(sid)
        except Exception:  # noqa: BLE001
            running = None
        # J16.1: the lifecycle parameters ride the peek ENVELOPE beside the ledger
        # text (whose bytes other pins assert), so one interview call answers
        # "is its goal done, how did its last turn end" — no transcript read.
        # Best-effort: a probe must never break the peek.
        try:
            from longrun.memory import lifecycle as _life
            _life_snap = _life.snapshot(sid)
        except Exception:  # noqa: BLE001 — the peek must never break on a probe
            _life_snap = None
        return {"ok": True, "exit_code": 0, "stdout": text, "stderr": "",
                "session": sid, "running": running,
                "lifecycle": _life_snap,
                "backend": "host", "sandboxed": False}
    if action in ("lifecycle", "state", "status"):
        # J16.1: interview a session WITHOUT reading its transcript. The same
        # pure-read snapshot that `save_session` stamps on the session document
        # (`lifecycle`), so the parameters are the session's own and stay live.
        sid = _session_id(args.get("session") or args.get("id") or args.get("to") or "")
        if not sid:
            return {"ok": False, "exit_code": 64, "stdout": "", "stderr": "",
                    "error": "session required for action=lifecycle (a session id, "
                             "an A-id, or an agent name; use action=list to find it)",
                    "backend": "host", "sandboxed": False}
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "lifecycle refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        try:
            from longrun.memory import lifecycle as _life
            life = _life.snapshot(sid)
            text = _life.render(life)
        except Exception as exc:  # noqa: BLE001 — the interview must never raise
            return {"ok": False, "exit_code": 1, "session": sid, "stdout": "",
                    "stderr": "", "error": "lifecycle failed: %s" % str(exc)[:200],
                    "backend": "host", "sandboxed": False}
        return {"ok": True, "exit_code": 0, "stdout": text, "stderr": "",
                "session": sid, "lifecycle": life,
                "running": (life.get("status") == "running"),
                "backend": "host", "sandboxed": False}
    if action in ("read", "get", "show", "transcript"):
        sid = _session_id(args.get("session") or args.get("id") or "")
        if not sid:
            return {"ok": False, "stdout": "", "stderr": "",
                    "error": "session required for action=read (a session id, an A-id, "
                             "or an agent name like 'Architect'; use action=list "
                             "to find it)",
                    "backend": "host", "sandboxed": False}
        # dd480e9b20bb: the same relationship as `send` — down your subtree, up your line.
        _ok, _why = _may_message(run_id, sid, "read")
        if not _ok:
            return {"ok": False, "exit_code": 126, "permission_denied": True,
                    "session": sid, "stdout": "", "stderr": "",
                    "error": "read refused: %s" % _why,
                    "backend": "host", "sandboxed": False}
        sess = server.load_session(sid)
        if not sess:
            # BUG-016: same not-found envelope as job.get/agent.get, keeping the
            # "no such session" text existing matchers (delivery/httpapi) rely on.
            return {"ok": False, "exit_code": 1, "code": "not_found",
                    "subject": sid, "stdout": "", "stderr": "",
                    "error": "no such session: %s" % sid,
                    "backend": "host", "sandboxed": False}
        try:
            limit = int(args.get("limit") or 30)
        except (TypeError, ValueError):
            limit = 30
        limit = max(1, min(limit, 400))
        text = _render_transcript(sess, limit=limit, tail=bool(args.get("tail")))
        from longrun.core import events as _events
        return {"ok": True, "exit_code": 0, "stdout": text, "stderr": "",
                "session": sid, "running": _events.session_active(sid),
                "backend": "host", "sandboxed": False}
    # action=list — every session, annotated with its agent name when it has one
    try:
        from longrun.agent import agents as agents_mod
        # 2026-11-11 (operator): the ADDRESS an agent reads is its NAME ("Architect"),
        # never the legacy session id ("architect"). The A-id rides beside it, so
        # both spellings a caller may know are on the line — and `_session_id` accepts
        # every one of them.
        amap = {a.get("session"): (a.get("name") or a.get("id"), a.get("id"))
                for a in agents_mod.REGISTRY.list()["agents"] if a.get("session")}
    except Exception:  # noqa: BLE001 — the list must survive a registry hiccup
        amap = {}
    q = str(args.get("query") or "").strip().lower()
    rows = server.list_sessions()
    if q:
        rows = [r for r in rows
                if q in str(r.get("id", "")).lower()
                or q in str(r.get("title", "")).lower()
                or q in str(amap.get(r.get("id")) or "").lower()]
    try:
        limit = int(args.get("limit") or 30)
    except (TypeError, ValueError):
        limit = 30
    lines = []
    for r in rows[:max(1, limit)]:
        _who = amap.get(r.get("id"))
        _addr = ("%s (%s)" % _who) if _who else r.get("id")
        # 2026-11-16 (operator): a manager reads the LLM and the context saturation of
        # the agents it can dispatch on the same line as their address — the status it
        # needs before delegating, from the same rows the Sessions webui renders.
        _model = r.get("model") or "default"
        _ctx = ("" if r.get("ctx_pct") is None
                else " | ctx=%s%% (%s/%s tok)" % (r.get("ctx_pct"),
                                                  r.get("ctx_tokens") or "?",
                                                  r.get("ctx_budget") or "?"))
        # 2026-12-09 (operator): RUNNING alone hid the stuck state — a session that
        # is NOT running yet still holds undelivered instructions. Show the backlog.
        try:
            from longrun.util import steering as _steer_list
            _pend = _steer_list.pending_count(r.get("id"))
        except Exception:  # noqa: BLE001
            _pend = 0
        if r.get("running"):
            _state = " | RUNNING"
        elif _pend:
            _state = " | PENDING:%d (idle, no turn draining)" % _pend
        else:
            _state = ""
        # J16.1: the row names how the last turn ended (`end`), so a coordinator
        # picks the session to interview without opening any of them.
        _life = r.get("lifecycle") or {}
        _end = (" | end=%s" % _life.get("end")) if _life.get("end") else ""
        lines.append("  %s | %s | msgs=%s | model=%s%s | %s%s%s"
                     % (_addr, (r.get("title") or "")[:48], r.get("messages"),
                        _model, _ctx, r.get("age") or "", _state, _end))
    body = "\n".join(lines) or "  (none)"
    # 2026-12-02 (session 777378644e9c): the header prints the FULL count while only
    # `limit` rows follow, so a caller could not tell it was truncated (30 of 127).
    # Say how many are shown and how to widen the window.
    if len(rows) > len(lines):
        body += ("\n  … showing %d of %d — pass limit=<n> or query=<words> for more"
                 % (len(lines), len(rows)))
    stdout = ("%d session(s)%s (read one with action=read, session=<name, A-id or id>):\n%s"
              % (len(rows), (" matching %r" % q) if q else "", body))
    return {"ok": True, "exit_code": 0, "stdout": stdout, "stderr": "",
            "count": len(rows), "backend": "host", "sandboxed": False}


def _chapters(args, run_id):
    """JAG-431j: the CURRENT session's THREAD — its chat groups, in order.

    The chat is a stream of GROUPS: TASK groups (one per todo-graph node) and TURN
    groups ("Turn.N" — chat with no todo behind them). Long sessions are compacted IN
    PLACE (older turns collapse into one summary), so the agent can no longer READ an
    old turn from its own context — even though the operator still sees it in
    the chat. This tool reads the harness's durable LEDGER instead (written before
    compaction can touch the transcript), so the agent can list, recover and TITLE
    groups from any point of a very long run.
    action=list (default) -> the whole thread, chronological (ids, ranges, previews).
    action=untitled -> a compact batch of turn groups that still need titles.
    action=read  id=<gN>   -> one group's preserved content.
    action=title id=<gN> title="…" -> name a TURN group (todos already carry a label).
    """
    from longrun.memory import threads as th
    args = args or {}
    sid = str(args.get("session") or "").strip() or str(run_id or "")
    action = str(args.get("action") or "list").strip().lower()
    if not sid:
        return {"ok": False, "error": "no session in scope (pass session=)",
                "backend": "host", "sandboxed": False}
    if action == "untitled":
        return {"ok": True, "exit_code": 0, "session": sid,
                "stdout": th.render_untitled(sid, limit=args.get("limit", 8)),
                "backend": "host", "sandboxed": False}
    if action in ("list", "toc", "outline", ""):
        return {"ok": True, "exit_code": 0, "session": sid,
                "stdout": _ledger_text(sid),
                "backend": "host", "sandboxed": False}
    gid = str(args.get("id") or args.get("group") or "").strip()
    if action in ("read", "get", "show", "content"):
        if not gid:
            return {"ok": False, "error": "id required for action=read (action=list for ids)"}
        g = th.get(sid, gid)
        if not g:
            return {"ok": False, "error": "unknown group %r (action=list for ids)" % gid}
        lines = ["%s %s %s [msg %s-%s]" % (gid, g["kind"], g.get("node") or "",
                                           g.get("from"), g.get("to"))]
        if g.get("kind") == "task":
            n = th.node_for(sid, g.get("node")) or {}
            lines.append("todo: %s [%s]" % (n.get("label") or "", n.get("status") or "?"))
            if n.get("reason"):
                lines.append("reason: %s" % str(n["reason"]).replace("\n", " ")[:300])
            ev = [e for e in (n.get("evidence") or []) if (e.get("text") or "").strip()]
            lines.append("justification (evidence):")
            lines += ["  - %s" % str(e["text"]).replace("\n", " ")[:300] for e in ev[-5:]] \
                or ["  (none recorded yet)"]
        else:
            if g.get("title"):
                lines.append("title: %s" % g["title"])
            if g.get("summary"):
                lines.append("summary: %s" % str(g["summary"]).replace("\n", " ")[:400])
            if g.get("req"):
                lines.append("request: %s" % g["req"])
            lines.append("content: %s" % (g.get("digest") or "(no text captured)"))
        return {"ok": True, "exit_code": 0, "group": g, "stdout": "\n".join(lines)}
    if action in ("title", "name", "rename"):
        title = args.get("title") or args.get("name") or ""
        summary = args.get("summary")
        if summary is None:
            summary = args.get("note")
        ok, res = th.set_title(sid, gid, title, summary=summary)
        if not ok:
            return {"ok": False, "error": res, "backend": "host", "sandboxed": False}
        out = "titled %s -> %r" % (gid, (res or {}).get("title"))
        if summary is not None:
            out += " (summary set)"
        return {"ok": True, "exit_code": 0, "group": res, "stdout": out,
                "backend": "host", "sandboxed": False}
    return {"ok": False, "error": "unknown action %r \u2014 use list|read|title" % action}


def _context(args, run_id):
    """JAG-431r2: THIS session's context meter + manual compaction, and (ITER-01 /
    R162, arXiv:2610.10590 §3.1-§3.2) reversible curation of this session's own tool
    results.

    action=status  -> tokens used, budget, pct, over_threshold, over_budget,
                      plus the full breakdown (per-category + per-item tokens,
                      sorted by impact) from `httpapi.context_items` — the same
                      data the WebUI Context panel renders.
    action=compact -> run a manual compaction now (config summarizer model,
                      keep_recent from config/compaction.yaml). Returns the
                      compaction stats so the agent can tell what changed.
    action=apply   -> archive each named card's payload and replace its body with a
                      short note IN PLACE; the batch is validated whole, so one
                      unknown/duplicate/already-curated target mutates nothing.
    action=recover -> return an archived payload as a NEW result (never re-runs the
                      tool).
    action=list    -> the cards this session has curated.
    """
    from longrun.core import httpapi
    from longrun.model import rllm
    args = args or {}
    sid = str(args.get("session") or "").strip() or str(run_id or "")
    action = str(args.get("action") or "status").strip().lower()
    if action in ("grep", "recall", "history"):
        return _context_recall(args, run_id, count_only=False)
    if action in ("count", "grep_count"):
        return _context_recall(args, run_id, count_only=True)
    if action in ("apply", "curate", "recover", "restore", "list", "curated"):
        from longrun.tools import curation
        return curation.handle(args, run_id=run_id)
    if not sid:
        return {"ok": False, "error": "no session in scope (pass session=)",
                "backend": "host", "sandboxed": False}
    if action == "status":
        info = httpapi.context_usage(session_id=sid)
        used = info.get("tokens_used", 0)
        budget = info.get("budget_tokens", 0)
        pct = info.get("pct", 0.0)
        thr = info.get("auto_compact_pct", 70)
        over_thr = info.get("over_threshold", False)
        over_bud = info.get("over_budget", False)
        msgs = info.get("messages", 0)
        out = ("context[%s]: %s / %s tokens (%.1f%%) | msgs=%d | "
               "trigger=%s%% | over_threshold=%s | over_budget=%s"
               % (sid, used, budget, pct, msgs, thr, over_thr, over_bud))
        # The FULL breakdown rides the same call — the SAME
        # `httpapi.context_items` data the WebUI Context panel renders
        # (per-category totals + per-item tokens/pct/count, sorted by
        # impact, from `core/context_breakdown.py`), so the harness can
        # answer "what is filling my context, by type and by item"
        # without a second, divergent computation.
        breakdown = None
        try:
            from longrun.core import context_breakdown as _ctxbd
            breakdown = httpapi.context_items(session_id=sid)
            out += "\n" + _ctxbd.format_summary(breakdown)
        except Exception as exc:  # noqa: BLE001 — the meter must never break
            out += "\ncontext breakdown: unavailable (%s)" % exc
        return {"ok": True, "exit_code": 0, "session": sid, "info": info,
                "breakdown": breakdown,
                "stdout": out, "backend": "host", "sandboxed": False}
    if action == "compact":
        # 2026-11-10: targeting ANOTHER session is a team operation, not a free
        # door — the caller must be a chief above the target (any level), and its
        # own session is always allowed (2026-11-15). ONE permission owner for
        # both doors: `sessions.compact` calls the same rule.
        caller = str(run_id or "").strip()
        if caller:
            ok, why = _may_manage(caller, sid)
            if not ok:
                return {"ok": False, "exit_code": 1, "session": sid,
                        "error": "not allowed to compact that session: %s" % why,
                        "backend": "host", "sandboxed": False}
        # JAG-528: a compaction is destructive and irreversible, and the transcript
        # is only worth shrinking once the policy trigger is reached. The 🗜 button
        # is a human decision and still forces; the tool does not. One policy, in
        # `_compact_now`, shared with sessions.compact.
        return _compact_now(sid, bool(args.get("force")))
    return {"ok": False, "error": "unknown action %r — use status|compact" % action}


def _index(args, run_id):
    """JAG-400: the CODEBASE index for the CURRENT workspace (per path).

    action=search -> top chunks as path:line + snippet. action=reindex -> rebuild the
    workspace index. action=status -> counts. bm25 always; semantic when an embed model
    is set. Scoped to the workspace folder (like project rules), never global.
    """
    from longrun.memory import codeindex as ci
    from longrun.memory import rules as rules_mod
    args = args or {}
    ws = args.get("workspace") or rules_mod.get_workspace()
    action = (args.get("action") or "search").lower()
    if action == "status":
        return {"ok": True, "exit_code": 0, "workspace": ws,
                "stdout": "codebase[%s]: %s" % (ws, ci.status(ws))}
    if action in ("reindex", "build"):
        st = ci.build(ws, force=bool(args.get("force")))
        return {"ok": True, "exit_code": 0, "workspace": ws, "files": st.get("files"),
                "chunks": st.get("chunks"),
                "stdout": "indexed %s files / %s chunks" % (st.get("files"), st.get("chunks"))}
    query = args.get("query") or args.get("q") or ""
    if not str(query).strip():
        return {"ok": False, "exit_code": 1, "error": "query required for action=search"}
    try:
        k = int(args.get("k") or 8)
    except (TypeError, ValueError):
        k = 8
    if not ws:
        return {"ok": False, "exit_code": 1, "error": "no workspace set for this session"}
    # JAG-415: refresh the index first (incremental; waits for any build already
    # running) so the agent searches fresh code and never a half-built index.
    # Audit F3: a failed rebuild used to degrade SILENTLY to the old index.
    # Surface the freshness so the model knows what it searched.
    try:
        _fresh_status = ci.ensure_fresh(ws)
    except Exception:  # noqa: BLE001 — same contract as ensure_fresh itself
        _fresh_status = None
    try:
        _st = ci.status(ws)
    except Exception:  # noqa: BLE001
        _st = {}
    try:
        from longrun.memory import indexcfg as _indexcfg
        _auto = bool(_indexcfg.auto_index())
    except Exception:  # noqa: BLE001
        _auto = True
    index_stale, stale_reason = False, None
    if not _auto:
        index_stale, stale_reason = True, "auto-index disabled"
    elif _fresh_status is None:
        index_stale, stale_reason = True, "rebuild failed — searching previous index"
    res = ci.search(ws, query, k=k, kind=args.get("kind"))
    lines = ["%s:%s  %s" % (r["path"], r["start"],
                            (r.get("snippet") or "").replace("\n", " ")[:200])
             for r in res.get("results", [])]
    return {"ok": True, "exit_code": 0, "workspace": ws,
            "stdout": "\n".join(lines) or "(no matches)",
            "results": res.get("results", []), "mode": res.get("mode"),
            "count": len(res.get("results", [])),
            "index_built_at": (_st or {}).get("built_at"),
            "index_embed_error": (_st or {}).get("embed_error"),
            "index_stale": index_stale,
            "index_stale_reason": stale_reason}


def _knowledge(args, run_id):
    """JAG-401: shared notebooks plus per-session attachment knowledge.

    action=list_notebooks | create_notebook | add_source | add_text | search |
    read_source | discover (web -> candidate URLs) | import (URLs -> a notebook) | status.
    """
    from longrun.memory import knowledge as kb
    args = args or {}
    # f04b43dfc154: the schema declares `notebook` as a string. The dispatcher already
    # refuses an integer for the agent path; a DIRECT caller (tests, research,
    # the HTTP route) used to have it coerced by `str(...)` and then search the
    # wrong scope. One refusal for every caller.
    raw_notebook = args.get("notebook")
    if raw_notebook is not None and not isinstance(raw_notebook, str):
        msg = ("'notebook' must be a string id or name, you sent %s %r — quote it"
               % (type(raw_notebook).__name__, raw_notebook))
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    action = (args.get("action") or "search").lower()
    sid = str(run_id or "").strip() or None
    requested_session = str(args.get("session") or "").strip()
    if requested_session and requested_session != (sid or ""):
        return {"ok": False, "exit_code": 1,
                "error": "session must match the current chat",
                "stdout": "session must match the current chat"}
    notebook_ref = str(args.get("notebook") or "").strip()
    if notebook_ref:
        selected_session_nb = next(
            (n for n in kb.list_sessions()
             if notebook_ref in (n.get("id"), n.get("name"))),
            None,
        )
        if selected_session_nb and selected_session_nb.get("owner") != sid:
            return {"ok": False, "exit_code": 1,
                    "error": "notebook is outside the current session",
                    "stdout": "notebook is outside the current session"}
    if action in ("status", "info"):
        return {"ok": True, "exit_code": 0, "stdout": "knowledge: %s" % kb.status()}
    if action in ("notebooks", "list_notebooks"):
        global_nbs = kb.list_notebooks()
        session_nbs = [n for n in kb.list_sessions()
                       if sid and n.get("owner") == sid]
        nbs = ([dict(n, scope="shared") for n in global_nbs] +
               [dict(n, scope="current session") for n in session_nbs])
        # JAG-427 fix: show the notebook ID — `search` scopes by ID, so a list that
        # omits it forces the model to guess (it guessed the NAME -> zero hits).
        return {"ok": True, "exit_code": 0, "notebooks": nbs,
                "global_notebooks": global_nbs, "session_notebooks": session_nbs,
                "stdout": "\n".join("%s  id=%s  (%s sources; %s)" %
                                    (n["name"], n["id"], n["sources"], n["scope"])
                                    for n in nbs) or "(no notebooks)"}
    if action == "create_notebook":
        r = kb.create_notebook(args.get("name"))
        return {"ok": bool(r.get("ok")), "notebooks": kb.list_notebooks(),
                "stdout": "notebook %s" % r.get("name"), **r}
    if action == "add_text":
        session_scope = sid if not args.get("notebook") else None
        r = kb.add_text(args.get("notebook"), args.get("title"),
                        args.get("text") or args.get("content"),
                        session_id=session_scope)
        return {"ok": bool(r.get("ok")), "stdout": "stored %s chunk(s)" % r.get("chunks"), **r}
    if action in ("add_source", "add"):
        vals = args.get("refs") or args.get("ref") or args.get("url") or args.get("query") or ""
        session_scope = sid if not args.get("notebook") else None
        r = kb.add_sources(args.get("notebook"), vals, session_id=session_scope)
        return {"ok": bool(r.get("ok")), "added": r.get("added"),
                "skipped": r.get("skipped"), "chunks": r.get("chunks"),
                "stdout": ("indexed %s new source(s), skipped %s already-indexed "
                           "duplicate(s), %s chunk(s)" %
                           (r.get("added"), r.get("skipped"), r.get("chunks"))),
                **r}
    if action == "discover":
        return kb.discover(args.get("query") or args.get("q"), args.get("n", 5))
    if action == "import":
        session_scope = sid if not args.get("notebook") else None
        return kb.import_candidates(args.get("notebook"),
                                    args.get("urls") or args.get("refs"),
                                    session_id=session_scope)
    if action == "read_source":
        result = kb.read_source(
            args.get("ref") or args.get("source"),
            notebook=args.get("notebook"),
            session=sid,
            max_chars=args.get("max_chars"),
        )
        if not result.get("ok"):
            return {"ok": False, "exit_code": 1, "stdout": result.get("error", ""),
                    **result}
        header = ("%s · %s chunks · %s/%s chars%s" %
                  (result.get("title") or result.get("ref"), result["chunks"],
                   min(result["total_chars"], result["max_chars"]),
                   result["total_chars"], " · truncated" if result["truncated"] else ""))
        return {"ok": True, "exit_code": 0, "stdout": header + "\n\n" + result["text"],
                **result}
    query = args.get("query") or args.get("q") or ""
    if not str(query).strip():
        return {"ok": False, "exit_code": 1, "error": "query required for action=search"}
    # 2026-12-18 (operator: "no hardcode … synced in real time"): both caps are config
    # keys (`knowledge_tool_k_max`, `knowledge_tool_max_chars`), read live at call time.
    from longrun.memory import indexcfg as _kbcfg
    _kb_max_chars = _kbcfg.tuning_int("knowledge_tool_max_chars", 24000)
    _kb_k_max = max(1, _kbcfg.tuning_int("knowledge_tool_k_max", 12))
    try:
        k = max(1, min(_kb_k_max, int(args.get("k") or 8)))
    except (TypeError, ValueError):
        k = 8
    # JAG-451: docs attached to a chat are auto-ingested into the session's own
    # notebook. Query THAT first (so an attached PDF is retrievable without raw
    # text extraction), then the shared notebooks. An explicitly named notebook
    # still wins.
    # f04b43dfc154: a session hit is NOT evidence that the shared base is empty. Both
    # scopes are searched and merged (session first), because the contract says
    # "session first, then shared notebooks". The old fallback only queried the
    # shared base when the session had no hit, so one session match hid every
    # shared document.
    notebook = args.get("notebook")
    if not notebook and sid:
        sess_res = kb.search(query, None, k=k, kind=args.get("kind"), session=sid,
                             include_text=True)
        shared_res = kb.search(query, None, k=k, kind=args.get("kind"),
                               include_text=True)
        merged, seen = [], set()
        for result in ((sess_res.get("results") or [])
                       + (shared_res.get("results") or [])):
            key = (result.get("notebook"), result.get("source"),
                   result.get("start"), result.get("end"))
            if key in seen:
                continue
            seen.add(key)
            merged.append(result)
        res = dict(shared_res)
        res["results"] = merged[:k]
        res["mode"] = shared_res.get("mode") or sess_res.get("mode")
        scope = "current session notebook + shared notebooks"
    else:
        res = kb.search(query, notebook, k=k, kind=args.get("kind"), include_text=True)
        scope = "selected notebook" if notebook else "shared notebooks"
    lines = ["scope: %s" % scope]
    remaining = _kb_max_chars - len(lines[0])
    for result in res.get("results", []):
        location = result.get("path") or result.get("ref") or "(source)"
        if result.get("start") is not None:
            location += ":%s" % result["start"]
            if result.get("end") not in (None, result.get("start")):
                location += "-%s" % result["end"]
        title = result.get("title") or result.get("ref") or "(source)"
        entry = "\n\n%s\n%s" % (title + " · " + location,
                                 result.get("text") or result.get("snippet") or "")
        if remaining <= 0:
            break
        if len(entry) > remaining:
            lines.append(entry[:remaining] + "\n...[TRUNCATED]")
            remaining = 0
            break
        lines.append(entry)
        remaining -= len(entry)
    if not res.get("results"):
        lines.append("(no matches)")
    stdout = "".join(lines)
    # JAG-427 fix: a scoped search that finds nothing is usually a bad notebook name/id —
    # tell the model the valid options instead of leaving it stuck on "(no matches)".
    if not res.get("results") and args.get("notebook"):
        try:
            avail = ", ".join("%s=%s" % (n["name"], n["id"]) for n in kb.list_notebooks())
            stdout += ("\n(no matches in notebook '%s'. Valid notebooks: %s — "
                       "or omit `notebook` to search them ALL.)" % (args.get("notebook"), avail))
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "exit_code": 0, "stdout": stdout,
            "results": res.get("results", []), "mode": res.get("mode"),
            "count": len(res.get("results", [])), "scope": scope}


def _harness_status(sid):
    """One deterministic, read-only report about ONE session (`harness.status`).

    Answers the operator's `/status` slash command and gives any agent the same
    facts in a single call. Every number comes from the store that already owns
    it — never re-derived here: the context meter is `httpapi.context_usage`, the
    task plan is `taskgraph.public`, the approvals are `approvals.list_unified`,
    identity/teams are the agent and team registries. Each block is isolated: a
    store that cannot be read becomes a `null`/`error` field, never a crash.
    """
    out = {"ok": True, "backend": "host", "sandboxed": False, "exit_code": 0,
           "session": sid, "kind": "session_status"}
    if not sid:
        out.update({"ok": False, "exit_code": 1,
                    "error": "no session in scope (pass session=)"})
        return out

    # ---- identity / model / workspace (the session store owns these) ----
    sess = None
    try:
        from longrun.memory import stores
        sess = stores.load_session(sid)
    except Exception as exc:  # noqa: BLE001 — a store read must not break the report
        out["session_error"] = str(exc)
    if not sess:
        # 2026-12-11: the WebUI badges every session with its A<n> (agents.py),
        # so the model reads "A91" as the identity and passes it back here — but
        # this tool wants the hex session id. An agent IS a session
        # (agent["session"] == sid), so resolve A<n>/name to the hex first.
        try:
            from longrun.agent.agents import AgentRegistry as _AR
            _rec = _AR().resolve(sid)
            _key = (_rec or {}).get("session") or None
            if _key and str(_key) != str(sid):
                from longrun.memory import stores as _st2
                sess = _st2.load_session(_key)
                if sess:
                    sid = _key
                    out["session"] = sid
        except Exception:  # noqa: BLE001 — resolution is a fallback, never a crash
            sess = None
    if not sess:
        out.update({"ok": False, "exit_code": 1,
                    "error": "session not found: %s (pass the hex session id, or the A<n> agent code — e.g. agent.get lists both)" % sid})
        return out
    msgs = sess.get("messages") or []
    last_ts = 0.0
    for m in msgs:
        try:
            last_ts = max(last_ts, float(m.get("ts") or 0))
        except (TypeError, ValueError):
            pass
    out["identity"] = {
        "id": sid,
        "title": sess.get("title") or "",
        "model": sess.get("model") or "",
        "workspace": sess.get("workspace") or "",
        "messages": len(msgs),
        "created": sess.get("created"),
        "last_message_ts": round(last_ts, 3) or None,
        "interrupted": bool(sess.get("interrupted")),
    }

    # ---- context saturation vs the MAX context (one owner: the meter) ----
    ctx = {}
    try:
        from longrun.core import httpapi
        ctx = httpapi.context_usage(session_id=sid) or {}
    except Exception as exc:  # noqa: BLE001
        out["context_error"] = str(exc)
    used = ctx.get("tokens_used")
    budget = ctx.get("budget_tokens")
    # VISTA (arXiv:2606.30005 §3): an agent needs "state proprioception" — the remaining
    # BUDGET in absolute tokens, not just a percentage — to make keep-or-archive calls.
    # `headroom_pct` is the room left before the window is full; `remaining_tokens` is
    # that room as a number the model can compare against an observation's size.
    remaining = (int(budget) - int(used)
                 if isinstance(used, (int, float)) and isinstance(budget, (int, float))
                 else None)
    out["context"] = {
        "tokens_used": used,
        "max_tokens": budget,               # the session's context window budget
        "remaining_tokens": remaining,
        "pct": ctx.get("pct"),
        "headroom_pct": (round(100 - float(ctx.get("pct") or 0), 1)
                         if ctx.get("pct") is not None else None),
        "auto_compact_pct": ctx.get("auto_compact_pct"),
        "auto_compact_target_pct": ctx.get("auto_compact_target_pct"),
        "keep_recent": ctx.get("keep_recent"),
        "over_threshold": ctx.get("over_threshold"),
        "over_budget": ctx.get("over_budget"),
        "source": ctx.get("source") or ("real" if ctx.get("available") else "n/a"),
    }

    # ---- archive status: tool payloads the agent has already curated (VISTA) ----
    try:
        from longrun.tools import curation as _curation
        cards = sess.get("tool_cards") or []
        curated = _curation.curated(sess)
        out["curation"] = {"tool_cards": len(cards), "curated": len(curated)}
    except Exception as exc:  # noqa: BLE001
        out["curation"] = {"error": str(exc)}

    # ---- the live task plan (the store the model owns) ----
    plan = {"nodes": 0, "open": 0, "done": 0, "counts": {}, "goal": ""}
    try:
        from longrun.plan import taskgraph as _tg
        g = _tg.load(sid) or {}
        pub = _tg.public(g) or {}
        nodes = pub.get("nodes") or []
        counts = pub.get("counts") or {}
        plan["nodes"] = len(nodes)
        plan["counts"] = counts
        plan["goal"] = (g or {}).get("goal") or ""
        plan["done"] = sum(int(counts.get(s) or 0)
                           for s in _tg.CLOSED_STATUSES)
        plan["open"] = sum(int(counts.get(s) or 0)
                           for s in _tg.OPEN_STATUSES)
    except Exception as exc:  # noqa: BLE001
        plan["error"] = str(exc)
    out["plan"] = plan

    # ---- approvals waiting for this session (pending) ----
    try:
        from longrun.tools import approvals as _appr
        pend = _appr.list_unified(status="pending", limit=500) or []
        mine = [r for r in pend
                if str(r.get("run_id") or r.get("turn_scope")
                       or r.get("session") or "") == sid]
        out["approvals"] = {"pending_here": len(mine), "pending_total": len(pend),
                            "tools": sorted({str(r.get("tool") or "") for r in mine
                                             if r.get("tool")})}
    except Exception as exc:  # noqa: BLE001
        out["approvals"] = {"error": str(exc)}

    # ---- is a turn running right now? ----
    try:
        from longrun.core import inflight as _inflight
        out["running"] = sid in (_inflight.snapshot() or {})
    except Exception:  # noqa: BLE001
        out["running"] = None

    # ---- pending INBOUND that no turn is draining (the "stuck" signal) ----
    # 2026-12-09 (operator): `running` alone could not tell a CLEANLY idle session
    # from one that is idle yet still HOLDS undelivered instructions (a steer /
    # job-completion notice queued while a turn was blocked). That backlog is what
    # left `architect`'s n175 open with no reply. Expose it so any agent can see it.
    try:
        from longrun.util import steering as _steer
        _pending = _steer.pending_count(sid)
    except Exception:  # noqa: BLE001
        _pending = None
    out["inbound"] = {"pending_steers": _pending}
    out["state"] = ("running" if out.get("running")
                    else ("idle+pending" if _pending else "idle"))

    # ---- the org identity: agent id, reports-to, teams, role ----
    try:
        from longrun.agent import agents as _agents
        from longrun.orchestrate import teams as _teams
        from longrun.orchestrate import roles as _roles
        a = _agents.REGISTRY.get(sid) or {}
        teams = []
        for t in (a.get("teams") or []):
            teams.append((_teams.REGISTRY.get(t) or {}).get("name") or t)
        role_txt = ""
        try:
            role_txt = _roles.read(sid) or ""
        except Exception:  # noqa: BLE001
            pass
        out["agent"] = {
            "id": a.get("id"), "name": a.get("name"), "kind": a.get("kind"),
            "reports_to": a.get("reports_to"), "teams": teams,
            "role_set": bool(role_txt), "role_chars": len(role_txt),
        }
    except Exception as exc:  # noqa: BLE001
        out["agent"] = {"error": str(exc)}

    # ---- the service it runs on ----
    try:
        from longrun.core import server as _srv
        from longrun.model import rllm as _rllm
        # BUG-010 (2026-12-13): `default_model` read DEFAULT_MODEL which is
        # empty while work flows. Fall back to the model that actually
        # answers (routing.runtime_facts, the same source as
        # self.info.llm.last_run_model) before reporting a blank.
        _last_run_model = ""
        try:
            from longrun.model import routing as _routing
            _facts = _routing.runtime_facts(sid) or {}
            _last_run_model = str(_facts.get("model") or "")
        except Exception:  # noqa: BLE001 — identity is advisory
            _last_run_model = ""
        out["service"] = {"name": "longrun", "version": getattr(_srv, "VERSION", "?"),
                          "port": 8790, "router": _rllm.ROUTER_BASE,
                          "default_model": (getattr(_rllm, "DEFAULT_MODEL", "")
                                            or _last_run_model)}
    except Exception as exc:  # noqa: BLE001
        out["service"] = {"error": str(exc)}

    # ---- a one-line human summary (also the tool's stdout) ----
    _u = used if used is not None else "?"
    _b = budget if budget is not None else "?"
    _p = ctx.get("pct")
    _cur = out.get("curation") or {}
    _cur_s = ("%s/%s" % (_cur.get("curated"), _cur.get("tool_cards"))
              if _cur.get("curated") is not None else "?")
    out["stdout"] = (
        "status[%s] %s | model=%s | ctx %s/%s (%.1f%%) | msgs=%d | plan open=%d/%d "
        "| approvals=%d | curated=%s | state=%s | pending=%s"
        % (sid, (out["identity"].get("title") or "untitled"),
           out["identity"].get("model") or "?", _u, _b, float(_p or 0),
           out["identity"]["messages"], plan["open"], plan["nodes"],
           out["approvals"].get("pending_here", 0), _cur_s, out.get("state"),
           (out.get("inbound") or {}).get("pending_steers")))
    return out


def _harness_graph():
    """Round 170: the system's topology as ONE census — bounded, read-only.

    The agent-facing half of graph engineering: the tools that WRITE the topology
    (`agent.*` / `team.*` / `job.*`) are architect-exclusive, so this is the read
    that lets any agent see the org those tools built. It never returns the node
    set — per-graph counts, a bounded card and a capped frontier only.
    """
    from longrun.harness import graph_topology as _gt
    payload = _gt.census()
    graphs = payload.get("graphs") or {}
    return {"ok": True,
            "card": _gt.card(payload),
            "totals": payload.get("totals") or {},
            "frontier": _gt.frontier(payload)[:20],
            "graphs": [{"name": n,
                        "nodes": len((graphs[n].get("nodes") or [])),
                        "edges": len((graphs[n].get("edges") or []))}
                       for n in sorted(graphs)]}


def _harness_docsguard():
    """Resolve the tracked docs' links and anchors (`harness.docsguard`).

    2026-11-28: the mechanical docs guard, made agent-facing — the same `check()` the
    CLI (`forge.py docsguard`) and the battery (`acc5e2f4f085`) call. Read-only and local. A
    finding is a VERDICT, not a tool failure, so `ok` stays True and `verdict` carries
    the answer; the list is capped so a broken tree never floods the context.
    """
    from longrun.harness import docs_guard
    from longrun.util.paths import REPO_ROOT
    out = docs_guard.check(REPO_ROOT)
    findings = out.get("findings") or []
    return {"ok": True, "verdict": out.get("verdict"), "stats": out.get("stats") or {},
            "findings_total": len(findings), "findings": findings[:50]}


def _harness_health():
    """The harness's OWN health as one read-only answer (2026-12-10).

    The Improvement panel showed gate yield, the failure register, the ledger
    verdict and the cycle's readiness, but the AGENT had no single read for them:
    `self.trace` and `harness.status` are per-session, and the cycle is
    operator-only. This is the view the loop can consult BEFORE it decides what to
    improve. Fail-open: a broken store yields its key with an error, never a crash.
    """
    out = {"ok": True}
    # 1) gate yield + cycle readiness (one owner: harness.cycle)
    try:
        from longrun.harness import cycle as _cycle
        c = _cycle.status()
        iso = c.get("isolation") or {}
        out["cycle"] = {"enabled": bool(c.get("enabled")),
                        "ready": bool(c.get("ready")),
                        "reason": iso.get("reason") or "",
                        "library": (c.get("library") or {}).get("entries") or 0,
                        "last": (c.get("last") or {}).get("status"),
                        "last_ts": (c.get("last") or {}).get("ts")}
        out["gates"] = c.get("gates") or {}
    except Exception as e:  # noqa: BLE001 — a health read must not fail the turn
        out["cycle"] = {"error": "%s: %s" % (type(e).__name__, e)}
        out["gates"] = {}
    # 2) the failure register the agent acts on (top rows, compact)
    try:
        from longrun.util import skills_miner as _se
        reg = _se.failure_candidates(limit=3, include_sessions=True)
        out["failures"] = {
            "sessions": reg.get("sessions"), "runs": reg.get("runs"),
            "checks": reg.get("checks") or {},
            "issues": [{k: i.get(k) for k in
                        ("id", "tool", "family", "owner", "severity", "count",
                         "unresolved", "check")}
                       for i in (reg.get("issues") or [])[:3]],
        }
    except Exception as e:  # noqa: BLE001
        out["failures"] = {"error": "%s: %s" % (type(e).__name__, e)}
    # 3) the two improvement stores
    try:
        from longrun.util import improve as _imp
        out["drafts"] = {"total": int(_imp.list_drafts(limit=1).get("total") or 0),
                         "cap": _imp.DRAFT_CAP}
    except Exception as e:  # noqa: BLE001
        out["drafts"] = {"error": "%s: %s" % (type(e).__name__, e)}
    try:
        from longrun.util import improve as _imp
        from longrun.util import skills_miner as _se
        st = _se.repair_states(os.path.join(_imp.PROPOSAL_DIR, "repairs"))
        states = [s for s in st.get("states") or [] if isinstance(s, dict)]
        for s in states:
            s["owner"] = _se.failure_owner(s.get("family"))
        out["repairs"] = {
            "total": len(states),
            # A policy answer is not open work: the panel and this read agree.
            "open": sum(1 for s in states if s.get("status") == "proposed"
                        and s.get("owner") != "policy"),
            "policy": sum(1 for s in states if s.get("status") == "proposed"
                          and s.get("owner") == "policy"),
            "stale": sum(1 for s in states if s.get("status") == "stale"),
        }
    except Exception as e:  # noqa: BLE001
        out["repairs"] = {"error": "%s: %s" % (type(e).__name__, e)}
    # 4) the ledger's own verdict
    try:
        from longrun.util import improve as _imp
        out["ledger"] = _imp.verify_ledger().get("code")
    except Exception as e:  # noqa: BLE001
        out["ledger"] = "unavailable: %s" % e
    f = out.get("failures") or {}
    r = out.get("repairs") or {}
    d = out.get("drafts") or {}
    g = out.get("gates") or {}
    cy = out.get("cycle") or {}
    out["stdout"] = (
        "health: gates %sd/%d kind(s) · register %d issue(s) · "
        "repairs %s open/%s policy · drafts %s/%s · ledger %s · cycle %s%s"
        % (int(g.get("days") or 0), len(g.get("kinds") or []),
           len(f.get("issues") or []), r.get("open", "?"), r.get("policy", "?"),
           d.get("total", "?"), d.get("cap", "?"), out.get("ledger"),
           "ready" if cy.get("ready") else "unavailable",
           (" (" + str(cy.get("reason")) + ")") if cy.get("reason") else ""))
    return out


def _harness_cost(args, run_id):
    """Cost ledger read + reset (`harness.cost`) — one owner: `model/costs.py`.

    `view` a session id (hex or A<n> agent code) or `total` (default) for
    every session ledger in the window; `timeframe` any window (`all`,
    `today`, `1h` / `last 2 days` / `7d`, an ISO date/datetime or epoch =
    from that instant, or a range `A..B`); `reset` a session id or `total`
    clears that ledger (total also clears the embedding cost log) and
    reports what was removed.
    """
    from longrun.model import costs
    a = args if isinstance(args, dict) else {}
    reset = str(a.get("reset") or "").strip()
    raw_tf = a.get("timeframe")
    if reset and str(raw_tf or "").strip():
        msg = "reset clears the whole ledger; timeframe applies to view only"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    try:
        tail = max(1, min(int(a.get("tail") or 20), 200))
    except (TypeError, ValueError):
        tail = 20

    def _resolve(ref):
        ref = str(ref or "").strip()
        if ref.lower() in ("", "self", "me", "current", "this"):
            return str(run_id or "").strip()
        try:
            from longrun.agent.agents import AgentRegistry as _AR
            rec = _AR().resolve(ref)
            key = (rec or {}).get("session") or None
            if key:
                return str(key)
        except Exception:  # noqa: BLE001 — resolution is a fallback, never a crash
            pass
        return ref

    if reset:
        if reset.lower() in ("total", "all", "all sessions", "*"):
            res = costs.reset_all()
            try:
                from longrun.memory import costlog
                emb = int(costlog.clear() or 0)
            except Exception:  # noqa: BLE001 — the LLM ledgers are already cleared
                emb = 0
            removed = {"sessions": res["sessions_removed"],
                       "calls": res["calls_removed"],
                       "total_usd": res["total_usd_removed"],
                       "embedding_rows": emb}
            return {"ok": True, "exit_code": 0, "reset": "total", "removed": removed,
                    "stdout": ("cleared all cost ledgers: %d session(s), %d call(s) | "
                               "$%.6f | embedding rows %d"
                               % (removed["sessions"], removed["calls"],
                                  removed["total_usd"], emb))}
        sid = _resolve(reset)
        if not sid:
            msg = "reset needs a session id or 'total'"
            return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
        found = os.path.exists(costs.path(sid))
        snap = costs.summary(sid, tail=1)
        costs.reset(sid)
        removed = {"session": sid, "ledger_found": found,
                   "calls": snap.get("calls", 0),
                   "total_usd": snap.get("total_usd", 0.0)}
        return {"ok": True, "exit_code": 0, "reset": sid, "removed": removed,
                "stdout": ("cleared cost ledger for session %s: %d call(s) | $%.6f%s"
                           % (sid, removed["calls"], removed["total_usd"],
                              "" if found else " (no ledger file)"))}

    try:
        since, until = costs.parse_timeframe(raw_tf)
    except ValueError as exc:
        msg = "timeframe: %s" % exc
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    win = {"raw": str(raw_tf or ""), "since": since, "until": until}
    label = (" [%s]" % win["raw"]) if win["raw"] else ""

    view = str(a.get("view") or "total").strip()
    if view.lower() in ("total", "all", "all sessions", "*"):
        agg = costs.all_summary(since=since, until=until, tail=tail)
        emb = agg.get("embedding") or {}
        agg.update({
            "ok": True, "exit_code": 0, "view": "total", "timeframe": win,
            "stdout": ("cost total%s: %d session(s), %d call(s) | in=%d out=%d "
                       "cached=%d | $%.6f (embedding $%.6f, combined $%.6f)"
                       % (label, agg.get("sessions_counted", 0), agg.get("calls", 0),
                          agg.get("tokens_in", 0), agg.get("tokens_out", 0),
                          agg.get("cached", 0), agg.get("total_usd", 0.0),
                          float(emb.get("total_cost_usd") or 0.0),
                          agg.get("combined_total_usd", 0.0))),
        })
        return agg

    sid = _resolve(view)
    if not sid:
        msg = "view needs a session id or 'total'"
        return {"ok": False, "exit_code": 64, "error": msg, "stdout": msg}
    found = os.path.exists(costs.path(sid))
    s = costs.summary(sid, tail=tail, since=since, until=until)
    s.update({
        "ok": True, "exit_code": 0, "view": sid, "timeframe": win,
        "ledger_found": found,
        "stdout": ("cost %s%s: %d call(s) | in=%d out=%d cached=%d | $%.6f%s"
                   % (sid, label, s.get("calls", 0), s.get("tokens_in", 0),
                      s.get("tokens_out", 0), s.get("cached", 0),
                      s.get("total_usd", 0.0),
                      "" if found else " (no ledger file)")),
    })
    return s


def _harness(args, run_id):
    """Harness lifecycle actions (`harness.restart`, `.reload`, `.status`, `.graph`,
    `.docsguard`, `.health`, `.cost`).

    2026-11-15: `restart` moved here from the Matrix suite. It drains every
    live turn before the process exits, so it is a harness action, not a
    Matrix artifact operation.
    2026-11-21: `status` joins it — the ONE read-only report about a session.
    2026-11-24: `graph` joins it — the ONE topology census (round 170).
    2026-11-28: `docsguard` joins it — the tracked docs' links/anchors, read-only.
    2026-12-10: `health` joins it — the harness's own gate yield, register, stores
    and ledger verdict, which had no agent-facing read.
    2027-01-02: `cost` joins it — view the cost ledgers (one session or total,
    any timeframe) and reset them, through `model/costs.py`.
    """
    from longrun.core import restart
    action = str((args or {}).get("action") or "restart").strip().lower()
    if action == "cost":
        return _harness_cost(args, run_id)
    if action == "docsguard":
        return _harness_docsguard()
    if action == "graph":
        return _harness_graph()
    if action == "health":
        return _harness_health()
    if action in ("status", "info"):
        sid = str((args or {}).get("session") or run_id or "").strip()
        return _harness_status(sid)
    if action == "restart":
        sid = str((args or {}).get("session") or run_id or "").strip()
        return restart.schedule_restart(
            session_id=sid,
            reason=(args or {}).get("reason") or "",
            dry_run=bool((args or {}).get("dry_run", False)),
            # 2026-12-08: a restart that loads NOTHING is refused (the running
            # service already serves the checkout). `force` is for a restart that
            # is not about loading code — it never bypasses the idle-safe wait.
            force=bool((args or {}).get("force", False)),
        )
    if action == "reload":
        # 2026-12-14 (operator: "harness.reload, similar to harness.restart"):
        # the harness-lifecycle twin of the brand menu's "reload interface".
        # Delegates to the ONE owner (`promoted/webui.publish_reload`) — no
        # second publish path. `reason` doubles as the operator-visible note.
        from longrun.tools.promoted import webui as _webui
        note = str((args or {}).get("note") or (args or {}).get("reason") or "").strip()
        try:
            res = _webui.publish_reload(note=note, by=run_id or "")
        except Exception as e:  # noqa: BLE001 — a reload must not crash the turn
            return {"ok": False, "error": "could not publish webui.reload: %s" % e,
                    "stdout": ""}
        return {**res,
                "stdout": ("asked every open WebUI page to reload"
                           + (" (%s)" % note if note else ""))}
    return {"ok": False, "error": "unknown harness action %r" % action}


def _evolve(args, run_id):
    """Evolution worktree controller (`evolve.*`): the ONE packaged surface.

    2026-12-05: `self` selects the TARGET. Default (`self:false`) = the ACTIVE WORKSPACE
    repo — the CALLING SESSION's folder (`run_id` IS the session id), or the explicit `repo`
    path (any git checkout, even outside the current workspace); `self:true` = the harness
    ITSELF (longrun), gated in CODE by the operator switch `approvals.allow_nucleous_write`
    (see `core/evolution`). The read verbs (`status`/`list`/`diff`/`review`) and `prepare`
    are always available; the tree-building verbs (`create`/`commit`/`merge`/`abandon`/
    `rollback`) refuse while the SELF switch is off — the agent can never enable it. A
    conflict is HARMONISED in the worktree: `rebase{resolve:true}` leaves it OPEN,
    `continue` finishes it after the agent reconciles the files, `abort` gives up. Every
    session/team member/subagent may call it; a UNIQUE `name` is what gives each caller its
    own worktree. 2026-12-07: before touching ANOTHER session's worktree, check
    `forge.py worktrees` — owner + alive + dirty + drift in one answer; a live owner
    means hands off, a silent owner's dirty tree is adopted (commit the delta, integrate).
    """
    from longrun.core import evolution
    a = args if isinstance(args, dict) else {}
    action = str(a.get("action") or "status").strip().lower()
    sf = bool(a.get("self", False))
    repo = str(a.get("repo") or "")
    sess = run_id or ""            # run_id IS the calling session id (see `_shell`)
    if action in ("status", "info"):
        return evolution.status(self_flag=sf, repo=repo, sess=sess)
    if action == "list":
        return {"ok": True, "experiments": evolution.list_experiments(
            self_flag=sf, repo=repo, sess=sess)}
    if action == "prepare":
        return evolution.prepare(label=a.get("label") or "", self_flag=sf, repo=repo, sess=sess)
    if action == "create":
        return evolution.create(a.get("name") or "", base=a.get("base"),
                                self_flag=sf, repo=repo, sess=sess)
    if action == "diff":
        return evolution.diff(a.get("name") or "", limit=a.get("limit") or 400,
                              self_flag=sf, repo=repo, sess=sess)
    if action == "commit":
        return evolution.commit(a.get("name") or "", a.get("summary") or "",
                                changes=a.get("changes"), why=a.get("why") or "",
                                agent=a.get("agent") or run_id or "",
                                self_flag=sf, repo=repo, sess=sess)
    if action == "review":
        try:
            _to = int(a.get("timeout") or 180)
        except (TypeError, ValueError):
            _to = 180
        _to = _to if _to > 0 else 180
        # 2026-12-19 (operator): WebUI Review Diff parity — a commit SELECTION
        # (`shas`: the union/range the panel reviews) plus the operator's free
        # `messages`/`instructions`, through the SAME repogit path the panel
        # calls. With no `shas`, `name` keeps the experiment review, now also
        # threaded with the operator's instructions.
        instr = a.get("messages") if a.get("messages") is not None else a.get("instructions")
        raw = a.get("shas")
        shas = raw if isinstance(raw, list) else str(raw or "").split(",")
        shas = [str(s).strip() for s in shas if str(s).strip()]
        if shas:
            return evolution.review_selection(
                shas, instructions=instr, model=a.get("model") or None,
                timeout=_to, ai=a.get("ai", True),
                mode=str(a.get("mode") or "review"),
                self_flag=sf, repo=repo, sess=sess)
        if not (a.get("name") or ""):
            return {"ok": False,
                    "error": "review needs `name` (an experiment) or `shas` "
                             "(a commit selection)"}
        return evolution.review(a.get("name") or "", limit=a.get("limit") or 400,
                                ai=a.get("ai", True), model=a.get("model") or None,
                                timeout=_to, instructions=instr,
                                self_flag=sf, repo=repo, sess=sess)
    if action == "merge":
        return evolution.merge(a.get("name") or "", push=bool(a.get("push", False)),
                               self_flag=sf, repo=repo, sess=sess)
    if action == "abandon":
        return evolution.abandon(a.get("name") or "", self_flag=sf, repo=repo, sess=sess)
    if action == "restore_trunk":
        # 2026-12-11: the trunk's UNCLEAN recovery path — restores only the dirty paths
        # byte-identical to a NAMED branch, refuses anything with unique edits. Without
        # it an agent that dirtied the integration checkout had no sanctioned way back
        # (guard_git.py blocks checkout/restore/stash there).
        return evolution.restore_trunk(a.get("name") or a.get("branch") or None)
    if action == "rollback":
        return evolution.rollback(a.get("name") or "", self_flag=sf, repo=repo, sess=sess)
    if action in ("overlaps", "collisions"):
        return evolution.overlaps(self_flag=sf, repo=repo, sess=sess)
    if action in ("plan", "order"):
        return evolution.plan(self_flag=sf, repo=repo, sess=sess)
    if action == "rebase":
        return evolution.rebase(a.get("name") or "", resolve=bool(a.get("resolve", False)),
                                self_flag=sf, repo=repo, sess=sess)
    if action in ("continue", "continue-op"):
        return evolution.continue_op(a.get("name") or "", self_flag=sf, repo=repo, sess=sess)
    if action in ("abort", "abort-op"):
        return evolution.abort_op(a.get("name") or "", self_flag=sf, repo=repo, sess=sess)
    if action in ("failure", "boot-failure"):
        return {"ok": True, "failure": evolution.boot_failure()}
    if action in ("ack-failure", "ack_failure"):
        return evolution.ack_boot_failure()
    if action in ("webuifailure", "webui-failure", "webui_failure"):
        from longrun.core import webui_guard as _wg
        return {"ok": True, "failure": _wg.failure()}
    if action in ("ack-webuifailure", "ack_webui_failure", "ack-webui-failure"):
        from longrun.core import webui_guard as _wg
        return _wg.ack_failure()
    return {"ok": False, "error": "unknown evolve action %r" % action}


def _matrix(args, run_id):
    """Execute Matrix self-evolution suite actions."""
    from longrun.core import matrix
    from longrun.tools import matrix_guard
    action = str((args or {}).get("action") or "status").strip().lower()
    if action in ("status", "info"):
        return matrix.status()
    if action in ("seams", "list_seams"):
        return matrix.seams_catalog()
    if action == "scaffold":
        return matrix.scaffold(
            args.get("kind") or "tool",
            args.get("name") or "",
            description=args.get("description") or "",
        )
    if action == "enable":
        return matrix.set_enabled(True)
    if action == "disable":
        return matrix.set_enabled(False)
    if action in ("hotload", "reload"):
        return matrix.hotload()
    if action in ("remove", "uninstall"):
        return matrix.remove(args.get("kind") or "tool", args.get("name") or "")
    if action == "checkpoint_save":
        return matrix.checkpoint_save(args.get("slot"), label=args.get("label") or "")
    if action == "checkpoint_rollback":
        return matrix.checkpoint_rollback(args.get("slot"))
    if action == "git_commit":
        return matrix.git_commit(args.get("message") or "matrix update")
    if action == "git_log":
        return matrix.git_log(limit=args.get("limit") or 20)
    if action == "git_diff":
        return matrix.git_diff(rev=args.get("rev"))
    if action == "git_reset":
        return matrix.git_reset(rev=args.get("rev") or "HEAD")
    if action == "git_push":
        return matrix.git_push(remote=args.get("remote") or "origin")
    if action == "test":
        return matrix.run_test(
            script_name=args.get("script") or "test_matrix.py",
            code=args.get("code"),
            install_deps=args.get("install_deps"),
            timeout_secs=args.get("timeout_secs") or 60,
            target=args.get("target"),
        )
    if action == "verify_target":
        return matrix.verify_target(args.get("kind") or "tool", args.get("name") or "")
    if action == "load_module":
        # Arbitrary Matrix modules are NOT discovered at boot: load one on demand.
        loaded = matrix.load_module(args.get("name") or "")
        return {k: v for k, v in loaded.items() if k != "module"} | {
            "loaded": bool(loaded.get("ok"))}
    if action == "promote_to_nucleous":
        with matrix_guard.NUCLEOUS_EXEC_LOCK:
            return matrix.promote_to_nucleous(
                args.get("kind") or "tool", args.get("name") or "")
    if action == "clean_trash":
        return matrix.clean_trash(keep_recent=args.get("keep_recent") or 0)
    if action == "webui_init":
        return matrix.webui_init()
    if action == "webui_reset":
        return matrix.webui_reset()
    if action == "restart":
        # Deprecated shim: `matrix.restart` canonicalises to `harness.restart`
        # before dispatch, so this branch only runs when canonicalisation was
        # skipped. The mechanics live in `longrun.core.restart`.
        return _harness(args, run_id)
    return {"ok": False, "error": "unknown matrix action %r" % action}


def _gated_tool(tool, args, run_id=None):
    """Run one GATED tool (`_origin` exclusive or delegation) through its gate.

    A tool PROMOTED from Matrix into `src/longrun/tools/promoted/` carries its
    schema-owned `_origin` (exclusive or delegation), so the registry routes it
    HERE — but the Architect dispatcher's `_SUBTOOL_MAP` is a
    hardcoded map that only knows the hand-written tools (`agent.*`, `job.*`, ...). A
    promoted tool therefore answered `unknown exclusive tool` (exit 127) although the
    registry advertised it, the file imported cleanly and `discover_promoted_tools()`
    listed it. The gate ran; the handler was missing.

    The gate still runs FIRST for both classes; when the Architect dispatcher does not
    know the NAME, the call falls through to the promoted-tool executor — the substrate
    the promotion itself created. The unknown-tool error is preserved when neither side
    knows the tool.
    """
    from longrun.agent import architect as _lra
    res = _lra.execute(tool, args, run_id=run_id)
    if res.get("exit_code") != 127:          # known handler, or a real denial
        res.setdefault("backend", "host")
        res.setdefault("sandboxed", False)
        return res
    try:
        from longrun.core import matrix as _mtx
        pmap = _mtx.discover_promoted_tools()
        if tool in pmap or (tool + ".run") in pmap:
            res = _mtx.execute_promoted_tool(tool, args, run_id=run_id)
            res.setdefault("backend", "host")
            res.setdefault("sandboxed", False)
            return res
    except Exception:  # noqa: BLE001 — the promoted path is an addition, not a dependency
        pass
    res.setdefault("backend", "host")
    res.setdefault("sandboxed", False)
    return res


def _agent_record(ref):
    """Resolve a session id, an agent id ('A3') or an agent name to its record."""
    from longrun.agent import agents as agents_mod
    raw = str(ref or "").strip()
    if not raw:
        return None
    reg = agents_mod.REGISTRY
    rec = reg.resolve(raw)                    # session id or A-id
    if rec:
        return rec
    low = raw.lower()
    for a in reg.list()["agents"]:
        if str(a.get("name") or "").strip().lower() == low:
            return a
    return None


def _workspace(args, run_id):
    """`workspace.set` — re-root ONE agent or its WHOLE org subtree.

    Authority model: the harness supervisor (or a session granted
    `allow_architect`) may target any agent; every other caller may only
    re-root itself or an agent BELOW it in the `reports_to` chain, so a teammate
    can never hijack a peer's folder. The write goes through the single writer
    `AgentRegistry.set_workspace`, which keeps the org record and the session
    (`rules.resolve_workspace`) in lockstep.
    """
    from longrun.agent import agents as agents_mod
    from longrun.memory import stores

    def _err(msg):
        return {"ok": False, "tool": "workspace.set", "exit_code": 2, "error": msg}

    raw = str(args.get("workspace") or "").strip()
    if not raw:
        return _err("workspace path required")
    scope = str(args.get("scope") or "self").strip().lower()
    if scope not in ("self", "subtree"):
        return _err("scope must be 'self' or 'subtree'")
    create = args.get("create")
    create = True if create is None else bool(create)

    reg = agents_mod.REGISTRY
    caller = str(run_id or "").strip()
    target_ref = str(args.get("agent") or "").strip()
    target = _agent_record(target_ref) if target_ref else _agent_record(caller)
    if target_ref and target is None:
        return _err("agent not found: %s" % target_ref)

    try:
        from longrun.agent import architect as lra
        privileged = lra.session_has_access(caller)
    except Exception:  # noqa: BLE001 — a gate failure must not grant access
        privileged = False
    caller_rec = _agent_record(caller)
    if not privileged:
        if caller_rec is None:
            return _err("session %r is not an agent: it can only re-root itself, "
                        "and no agent record exists for it" % caller)
        if target is None:
            target = caller_rec
        if (caller_rec["id"] != target["id"]
                and caller_rec["id"] not in reg.chain_of_command(target["id"])):
            return _err("agent %s is not above %s in the org chart — only itself "
                        "or a subordinate can be re-rooted"
                        % (caller_rec["id"], target["id"]))

    # Authorized: only now may the request touch the filesystem, so a refused
    # call can never leave a folder behind.
    path = os.path.abspath(os.path.expanduser(raw))
    if os.path.dirname(path) == path:
        return _err("refusing the filesystem root as a workspace: %s" % path)
    if os.path.exists(path) and not os.path.isdir(path):
        return _err("not a folder: %s" % path)
    if not os.path.isdir(path):
        if not create:
            return _err("no such folder: %s" % path)
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as exc:
            return _err("cannot create folder %s: %s" % (path, exc))

    records = [target] if target else []
    if scope == "subtree" and target and target.get("id"):
        records = [reg.resolve(aid) for aid in reg.subtree(target["id"])]
    if not records:
        # A bare session with no agent record: pin the folder on the session,
        # which is exactly what `rules.resolve_workspace` reads at turn time.
        if not caller:
            return _err("no agent or session to re-root")
        rec = {"id": None, "session": caller, "name": None,
               "workspace": None}
        records = [rec]

    changed = []
    for rec in records:
        if not rec:
            continue
        sid = str(rec.get("session") or "")
        if rec.get("id"):
            res = reg.set_workspace(rec["id"], path)
            if not res.get("ok"):
                return dict(res, tool="workspace.set", exit_code=2)
            previous = res.get("previous")
        else:
            previous = None
            sess = stores.load_session(sid) if sid else None
            if sess is None:
                continue
            previous = sess.get("workspace")
            if previous != path:
                sess["workspace"] = path
                stores.save_session(sess)
            try:
                from longrun.core.events import publish
                publish("workspace.update", session=sid, workspace=path, ok=True)
            except Exception:  # noqa: BLE001 — an event must never block a write
                pass
        changed.append({"agent": rec.get("id"), "name": rec.get("name"),
                        "session": sid, "previous": previous,
                        "workspace": path})

    try:
        from longrun.memory import autoidx
        autoidx.start(path)             # same background index a folder gets in the UI
    except Exception:  # noqa: BLE001 — indexing is best effort
        pass
    return {
        "ok": True,
        "tool": "workspace.set",
        "exit_code": 0,
        "workspace": path,
        "scope": scope,
        "agents": changed,
        "count": len(changed),
        "stdout": "workspace set for %d agent(s) [scope=%s]: %s"
                  % (len(changed), scope, path),
    }


def _docs_tool(args, run_id):
    """v1051d: an AGENT writes a reviewed plan/spec and locks the session.

    Self, or a DIRECT report's idle session (the same predicate as `dispatch`).
    The planner is a separate model call with no tools, so `context` carries what
    the caller already read. Approval, rejection and unlock are the OPERATOR's
    acts and are deliberately absent: an agent must not release its own gate.
    """
    from longrun.plan import docs as _docs
    args = args or {}
    action = str(args.get("action") or "status").strip().lower()
    caller = str(run_id or "").strip()
    target = str(args.get("session") or "").strip() or caller
    if not caller:
        return {"ok": False, "exit_code": 1, "error": "no calling session",
                "stdout": "no calling session"}
    if action not in ("plan", "spec", "status"):
        return {"ok": False, "exit_code": 1,
                "error": "unknown action %r (plan|spec|status)" % action,
                "stdout": "unknown action %r (plan|spec|status)" % action}
    if target != caller:
        try:
            from longrun.agent import architect as _arch_gate
            _ok, member = _arch_gate.can_delegate(caller, target)
            if not _ok:
                raise ValueError("not one of your direct reports")
            target = str(member.get("session") or "").strip()
            if not target:
                raise ValueError("that teammate has no session")
        except ValueError as exc:
            return {"ok": False, "exit_code": 1, "error": str(exc), "stdout": str(exc)}
        except Exception as exc:  # noqa: BLE001 — a permission probe must answer, not crash
            msg = "permission check failed: %s" % exc
            return {"ok": False, "exit_code": 1, "error": msg, "stdout": msg}
    try:
        if action == "status":
            st = _docs.status(target)
            a = st.get("active") or {}
            return {"ok": True, "exit_code": 0, "session": target,
                    "plan_mode": bool(st.get("plan_mode")), "active": a,
                    "stdout": ("docs: plan_mode=%s status=%s\n%s"
                               % (bool(st.get("plan_mode")), a.get("status") or "-",
                                  a.get("path") or "(no document)"))}
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            msg = "prompt required for docs.%s" % action
            return {"ok": False, "exit_code": 1, "error": msg, "stdout": msg}
        ctx = str(args.get("context") or "")
        make = _docs.create_plan if action == "plan" else _docs.create_spec
        # origin="tool": the agent is ACTING, so this request carries the
        # implement intent — the only origin the auto-policy may authorise.
        res = make(target, prompt, extra_context=ctx, owner=(target == caller), origin="tool")
    except ValueError as exc:
        return {"ok": False, "exit_code": 1, "error": str(exc), "stdout": str(exc)}
    except Exception as exc:  # noqa: BLE001 — the model must see the reason, not a crash
        msg = "document generation failed: %s" % exc
        return {"ok": False, "exit_code": 1, "error": msg, "stdout": msg}
    return {"ok": True, "exit_code": 0, "session": target,
            "kind": res.get("kind"), "path": res.get("path"),
            "rel_path": res.get("rel_path"), "status": res.get("status"),
            "plan_mode": res.get("plan_mode"),
            "stdout": ("%s written: %s\nstatus=%s plan_mode=%s implement=%s — the operator "
                       "approves the document from the bar or `forge.py docs approve`, and "
                       "authorises the implementation with ▶ / `forge.py docs implement`"
                       % (res.get("kind") or action, res.get("rel_path") or res.get("path"),
                          res.get("status"), res.get("plan_mode"), bool(res.get("implement"))))}


_DISPATCH = {"shell": _shell_hinted, "shell.exec": _shell_hinted,
             "context.apply": _context_apply, "context.recover": _context_recover,
             "context.list": _context_list,
             "context.grep": _context_grep, "context.count": _context_count,
             "fs.read": _fs_read, "fs.write": _fs_write, "fs.edit": _fs_edit,
             "diff": _diff,
             "human": _human, "human.ask": _human,
             "git": _git, "git.run": _git,
             "http": _http, "http.fetch": _http,
             "browser": _browser, "browser.fetch": _browser,
             "self": self_tool, "skills": _skills, "memory": _memory, "web": _web,
             "improve": _improve,
             "reconcile": _reconcile, "reconcile.run": _reconcile,
             "sessions": _sessions, "index": _index,
             "workspace": _workspace, "workspace.set": _workspace,
             "knowledge": _knowledge, "chapters": _chapters, "context": _context,
             "docs": _docs_tool,
             # JAG-426: baseline tools every standard harness ships
             "python": _python, "python.run": _python,
             "process": _process,
             "glob": _glob, "glob.list": _glob,
             "matrix": _matrix, "harness": _harness, "evolve": _evolve}


def normalize_args(tool: str, args: Any) -> Any:
    """Repair the three shapes a model gets wrong without changing the request.

    (a) one extra `{"args": {...}}` layer wrapping a flat argument object;
    (b) a SINGLE value wrapped in a one-element list where the schema declares a
        scalar (`{"tool_id": ["x"]}`) — that is one value, not a batch, so it is
        unwrapped instead of spending a round on a usage error. A list with more
        than one element is NOT coerced: the tool takes one value per call and
        `_shape_notes` says so.
    (c) a key the model knows by ANOTHER name (`cmd` -> `command`, `id` ->
        `agent` on a single-required tool) — `_repair_arg_names`, which never
        guesses an ambiguous one.
    """
    args = _unwrap_nested_args(tool, args)
    if not isinstance(args, dict):
        return args
    props = _schema_props(tool)
    out = args
    for key, value in args.items():
        spec = props.get(key) or {}
        if (spec.get("type") in _SCALAR_TYPES
                and isinstance(value, (list, tuple)) and len(value) == 1):
            if out is args:
                out = dict(args)
            out[key] = value[0]
    return _repair_arg_names(tool, out)


def _unwrap_nested_args(tool: str, args: Any) -> Any:
    """Merge a duplicate `{"args": {...}}` layer into the argument object.

    H3 (2026-11-14): a live run sent `fs.read` as
    `{"path": "...", "args": {"start_line": 10, "end_line": 40}}`. The old
    helper only unwrapped when a REQUIRED key was missing outside, so a call
    whose required key was present kept the wrapper: the range was dropped, the
    whole file was read, and the model (told "unknown argument 'args' … ignored")
    re-issued the call — the 8 identical warnings in `run_44ea468b`, and a
    contributor to re-read thrash. A tool that does NOT declare `args` cannot be
    given one, so a dict under that key can only be the model's extra layer.
    Outer keys WIN, nested keys fill what is absent, and the nested object is
    gone afterwards (the declared schema is the only shape the tool accepts).

    A tool that DOES declare `args` (the `git` tool: a string) is never
    rewritten — there a dict is a real type error, reported by `_shape_notes`.

    2026-11-15 (session `fd98ee64e89f`): the same envelope arrives from a model
    that writes the JSON protocol's example verbatim — `args` as a JSON STRING
    plus a sibling `tool` name. Neither was repaired, so `shell.exec` and
    `fs.read` failed with "unknown argument 'args'/'tool'" and empty required
    fields. Decode the string and drop the `tool` sibling (unless the schema
    really declares `tool`, as `self` does).
    """
    if not isinstance(args, dict):
        return args
    nested = args.get("args")
    if isinstance(nested, str) and nested.lstrip()[:1] in ("{", "["):
        try:
            nested = json.JSONDecoder().raw_decode(nested.lstrip())[0]
        except (TypeError, ValueError):
            nested = None
    if not isinstance(nested, dict):
        return args
    try:
        from longrun.tools import registry
        schema = ((registry.tool_spec(tool) or {}).get("schema") or {})
        props = dict(schema.get("properties") or {})
    except Exception:  # noqa: BLE001 — normalization must never block a call
        return args
    if not props or "args" in props:
        return args

    def absent(value: Any) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    drop = {"args"} if "tool" in props else {"args", "tool"}
    merged = {key: value for key, value in args.items() if key not in drop}
    for key, value in nested.items():
        if key not in merged or absent(merged[key]):
            merged[key] = value
    return merged


def _required_names(tool: str, args: Any) -> list[str]:
    """Required argument names for THIS call.

    JAG-530: a schema may declare ``required_waived_by`` (e.g. `shell` requires
    `command` for action=run but not for the actions that execute nothing), so a
    flat `required` list is honoured only when the request does not waive it.
    """
    try:
        from longrun.tools import registry
        schema = ((registry.tool_spec(tool) or {}).get("schema") or {})
    except Exception:  # noqa: BLE001 — validation must never block a call
        return []
    got = args if isinstance(args, dict) else {}
    for key, waived in (schema.get("required_waived_by") or {}).items():
        if key in got and got[key] in (waived or []):
            return []
    return list(schema.get("required") or [])


def _missing_required(tool: str, args: Any) -> list[str]:
    """Required argument names absent from the schema-level object."""
    required = _required_names(tool, args)
    got = args if isinstance(args, dict) else {}
    return [key for key in required if key not in got or got[key] is None]


def _empty_required(tool: str, args: Any) -> list[str]:
    """Required string arguments supplied as empty or whitespace-only values."""
    required = _required_names(tool, args)
    got = args if isinstance(args, dict) else {}
    return [key for key in required if isinstance(got.get(key), str)
            and not got[key].strip()]


def _missing_any_of(tool: str, args: Any) -> list[list[str]]:
    """Return required-field alternatives when none of their branches match."""
    try:
        from longrun.tools import registry
        schema = ((registry.tool_spec(tool) or {}).get("schema") or {})
        alternatives = list(schema.get("anyOf") or [])
    except Exception:  # noqa: BLE001 — validation must never block a call
        return []
    got = args if isinstance(args, dict) else {}
    groups = []
    for branch in alternatives:
        required = list(branch.get("required") or [])
        if all(key in got and got[key] is not None
               and not (isinstance(got[key], str) and not got[key].strip())
               for key in required):
            return []
        if required:
            groups.append(required)
    return groups


#: JSON-schema types that hold ONE value. A model that wraps one of these in a
#: list has wrapped a single value, not asked for a batch (see `_shape_notes`).
_SCALAR_TYPES = ("string", "number", "integer", "boolean")

#: Keys the HARNESS adds to the arguments before dispatch (JAG-163 pins the
#: session workspace as the tool's working directory). They are not the model's
#: arguments, so a shape note must never blame the model for one of them —
#: measured live 2026-10-30: every usage error also said "unknown argument
#: 'workspace'", which buries the real mistake the model made.
HARNESS_ARG_KEYS = frozenset({"workspace"})

#: Names a model REACHES FOR that mean a declared argument. Measured 2026-10-31 on
#: the live event DB: 25 usage errors were this and nothing else — `cmd` for
#: `command` (8x), `id` for the entity of every `*.get`, `session_id` for
#: `session`, `find` for `search`, `path` for `pattern`. Each one costs a whole
#: round (the model must re-issue the call) and some turns ended there. A synonym
#: that is unambiguous inside ONE tool's schema is repaired instead of billed.
_ARG_ALIASES = {
    "cmd": "command", "command_line": "command", "cmdline": "command",
    "shell_command": "command", "script": "command",
    "sid": "session", "session_id": "session", "sessionid": "session",
    "find": "search", "old_string": "search", "old_str": "search",
    "old_text": "search", "needle": "search", "search_text": "search",
    "new_string": "replace", "new_str": "replace", "new_text": "replace",
    "replacement": "replace", "replace_with": "replace", "content": "replace",
    "q": "query", "query_string": "query", "keywords": "query",
    # 2026-11-03 live: `grep.search` was called with `query` and `context`. Every
    # other searching tool here names its term `query` (web/memory/knowledge), and
    # the old grep handler even read `query` as a fallback — but the declared
    # argument is `pattern`, so the validator billed a round for a synonym the
    # tool itself half-accepted. One vocabulary, repaired at the gate.
    "query": "pattern",
    "file": "path", "filename": "path", "filepath": "path", "file_path": "path",
    "glob": "pattern", "wildcard": "pattern",
    "text": "content", "body": "content", "data": "content",
}

#: An argument whose only content is "which thing" — the shape a `*.get` takes.
#: `{"id": "A1"}` for `agent.get` is unambiguous: the tool has ONE required
#: identifier and the name it was given is not declared, so it can only be that.
_IDENT_ARG_NAMES = frozenset({"id", "name", "key", "ref", "target", "identifier"})


def _schema_shape(tool: str) -> tuple:
    """`(properties, required)` of a tool's argument object, `({}, [])` when unknown."""
    try:
        from longrun.tools import registry
        schema = ((registry.tool_spec(tool) or {}).get("schema") or {})
        return (dict(schema.get("properties") or {}),
                list(schema.get("required") or []))
    except Exception:  # noqa: BLE001 — validation must never block a call
        return {}, []


def _repair_arg_names(tool: str, args: dict) -> dict:
    """Rename an argument the model knows by a DIFFERENT (but unambiguous) name.

    Two rules, both provable from the schema alone:

    (a) a declared synonym (`cmd` -> `command`), applied only when the synonym is
        not itself declared and the target is;
    (b) a tool with exactly ONE required argument that received one undeclared key
        shaped like an identifier (`{"id": "A1"}` on `agent.get`) — renames it to
        that required argument. An AMBIGUOUS key is never repaired: `glob.list`
        with `{"path": ...}` could mean `root` or `pattern`, so it stays a usage
        error with the did-you-mean hint rather than a silently wrong search.
    """
    props, required = _schema_shape(tool)
    if not props or not isinstance(args, dict):
        return args
    out = args
    for key in list(args):
        if str(key) in props or str(key) in HARNESS_ARG_KEYS or str(key).startswith("_"):
            continue
        target = _ARG_ALIASES.get(str(key).lower())
        if not target or target not in props or target in args:
            continue
        if out is args:
            out = dict(args)
        out[target] = out.pop(key)
    if out is not args:
        return out
    undeclared = [k for k in args
                  if str(k) not in props and str(k) not in HARNESS_ARG_KEYS
                  and not str(k).startswith("_")]
    absent = [r for r in required if not args.get(r)]
    if len(required) == 1 and len(undeclared) == 1 and absent == list(required):
        name = str(undeclared[0]).lower()
        if name in _IDENT_ARG_NAMES or name.endswith("_id") or name == required[0] + "id":
            out = dict(args)
            out[required[0]] = out.pop(undeclared[0])
    return out


def _schema_props(tool: str) -> dict:
    """The declared properties of a tool's argument object ({} when unknown)."""
    return _schema_shape(tool)[0]


def _shape_notes(tool: str, args: Any) -> list[tuple[str, str]]:
    """Problems with the SHAPE of the arguments: (kind, message) pairs.

    `kind` is "unknown" (a key this tool does not declare) or "scalar" (a list
    where the schema declares ONE value). Measured 2026-10-30:
    `pmcp__gateway.describe` was called with `{"tool_ids": [...]}` twice — the
    reply only said "missing REQUIRED argument(s) 'tool_id'", which reads as "you
    passed nothing" to a model that DID pass a similar key, so it repeated the
    call and then closed the turn. An unknown key must be named, with the
    accepted arguments, or the model cannot see its own mistake.
    """
    props = _schema_props(tool)
    if not isinstance(args, dict) or not props:
        return []
    # A canonical `<namespace>.<subtool>` call has the action INJECTED by the
    # dispatcher (`args.setdefault("action", injected_action)`), and the derived
    # per-subtool schema does not redeclare it — so it is not a key the model
    # sent and not one that was ignored. Warning about it told every action tool
    # call a lie on success ("unknown argument 'action' … ignored"); the warning
    # stays for keys the model really made up.
    subtool = "." in str(tool or "")
    notes = []
    for key, value in args.items():
        if str(key).startswith("_") or str(key) in HARNESS_ARG_KEYS:
            continue
        if subtool and str(key) == "action":
            continue
        spec = props.get(key)
        if spec is None:
            near = difflib.get_close_matches(str(key), list(props), n=1, cutoff=0.6)
            notes.append(("unknown",
                          "unknown argument %r%s — %s accepts: %s"
                          % (key, (" (did you mean %r?)" % near[0]) if near else "",
                             tool, ", ".join(sorted(props)))))
            continue
        ptype = (spec or {}).get("type")
        if ptype in _SCALAR_TYPES and isinstance(value, (list, tuple, dict)):
            if isinstance(value, (list, tuple)):
                n = len(value)
                shape = "a list of %d" % n
            else:
                n = 1
                shape = "an object"
            notes.append(("scalar",
                          "%r must be a %s, you sent %s%s"
                          % (key, ptype, shape,
                             " — this tool takes ONE value per call" if n > 1 else "")))
        elif ptype == "string" and isinstance(value, (int, float, bool)):
            # 2026-11-08: `fs.read {"path": 12345}` passed every check and the
            # handler's `str(...)` turned the model's mistake into the string
            # "12345", so the answer read "no such file: .../12345" — a bad path
            # blamed on the filesystem. A declared string is a string; a number
            # here is a programming error the gate must name (exit 64).
            notes.append(("type", "%r must be a string, you sent %s %r — quote it"
                          % (key, type(value).__name__, value)))
        elif ptype in ("integer", "number") and (
                spec.get("minimum") is not None or spec.get("maximum") is not None):
            # 7c0065b52175: a declared range used to be advisory. The handler then
            # clamped the value in silence (a -5 timeout became 1 second), so the
            # caller could not tell which limit actually ran.
            lo, hi = spec.get("minimum"), spec.get("maximum")
            num = value
            if isinstance(value, bool):
                notes.append(("type", "%r must be an %s, you sent a boolean"
                              % (key, ptype)))
                continue
            if isinstance(value, str):
                # a3f1a74a2726 A6: a numeric STRING for an integer argument is accepted.
                try:
                    num = int(value) if ptype == "integer" else float(value)
                except (TypeError, ValueError):
                    notes.append(("type",
                                  "%r must be an %s, you sent str %r — pass a number"
                                  % (key, ptype, value)))
                    continue
            elif not isinstance(value, (int, float)):
                continue  # a list/object was already named by the scalar branch
            if (lo is not None and num < lo) or (hi is not None and num > hi):
                notes.append(("range",
                              "%r is out of range: %s..%s (you sent %r)"
                              % (key,
                                 lo if lo is not None else "-inf",
                                 hi if hi is not None else "+inf", value)))
    return notes


#: List-valued keys that carry a tool's PAYLOAD. Present and EMPTY -> no data.
_PAYLOAD_LIST_KEYS = ("files", "matches", "hits", "rows", "lines", "processes",
                      "results", "items")
#: `stdout` sentinels that mean "I searched and found nothing".
_EMPTY_STDOUT = {"", "(no match)", "(no matches)", "(none)", "none"}


def _result_is_empty(res: Any) -> bool:
    """True ONLY when a success POSITIVELY carries no payload.

    Conservative by construction: an unrecognised shape is NOT empty, so a real
    answer is never turned into a refusal. Used to decide that an IGNORED
    argument, not the world, produced the empty answer.
    """
    if not isinstance(res, dict):
        return False
    for key in _PAYLOAD_LIST_KEYS:
        if isinstance(res.get(key), list):
            return len(res[key]) == 0
    out = res.get("stdout")
    return isinstance(out, str) and out.strip().lower() in _EMPTY_STDOUT


def _window_label(state: dict) -> str:
    """The measured window of a repair close, both corpora named (round 39).

    `repair_states` counts session files AND harness run records after the fix;
    a reader must see which of the two carried the denominator, because a class
    that lives only in run records has no session to be judged by.
    """
    n_sess = int(state.get("sessions_since") or 0)
    n_runs = int(state.get("runs_since") or 0)
    label = "%d session(s)" % n_sess
    if n_runs:
        label += " + %d run record(s)" % n_runs
    return label


def _missing_args_reply(tool: str, missing: list[str],
                        empty: list[str] | None = None,
                        missing_any: list[list[str]] | None = None,
                        args: Any = None) -> dict[str, Any]:
    """A failure that teaches: which args are required, their types, the example."""
    empty = list(empty or [])
    missing_any = list(missing_any or [])
    try:
        from longrun.tools import diag
        full = (diag.tools_report(tool=tool) or {}).get("tool") or {}
    except Exception:  # noqa: BLE001
        full = {}
    props = full.get("properties") or {}
    problems = []
    if missing:
        problems.append("missing REQUIRED argument(s) %s"
                        % ", ".join(repr(name) for name in missing))
    if empty:
        problems.append("REQUIRED argument(s) present but empty %s"
                        % ", ".join(repr(name) for name in empty))
    if missing_any:
        groups = [" + ".join(group) for group in missing_any]
        problems.append("provide at least one REQUIRED argument set: %s"
                        % " OR ".join(groups))
    # The key the model actually sent may simply not exist on this tool: without
    # naming it, the reply reads as "you passed nothing".
    shape = [text for _kind, text in _shape_notes(tool, args)] if args is not None else []
    problems.extend(shape)
    required = list(full.get("required") or missing or empty)
    arg_names = list(dict.fromkeys(
        required + [name for group in missing_any for name in group]))
    # Round 30 (R4): the register measured 20 `shell.exec · missing-argument`
    # failures, 11 of them retried in the SAME shape — the long error text above
    # did not land. The error keeps the evidence; the hint is the one short line
    # the model acts on, built from the tool's OWN example (never invented).
    example = full.get("example_args") or {}
    hint = ("the call shape is {\"args\": %s} — required: %s"
            % (json.dumps(example, ensure_ascii=False, default=str),
               ", ".join(required) or (" OR ".join(
                   " + ".join(group) for group in missing_any)) or "…"))
    return {"ok": False, "tool": tool, "exit_code": 64,
            "missing_args": missing, "empty_args": empty,
            "missing_any_of": missing_any, "shape_problems": shape,
            "hint": hint,
            "error": ("%s: %s. Required: %s. "
                      "Arg types: %s. Accepted arguments: %s. Example call: %s"
                      % (tool, "; ".join(problems),
                         ", ".join(required) or (" OR ".join(
                             " + ".join(group) for group in missing_any)),
                         {name: (props.get(name) or {}).get("type")
                          for name in arg_names},
                         ", ".join(sorted(props)) or "(none)",
                         {"action": "tool", "tool": tool,
                          "args": full.get("example_args") or {}})),
            "schema": {"required": required,
                       "anyOf": full.get("anyOf") or [],
                       "properties": props}}


def _tool_failure(tool, kind, phase, error, exc=None, exit_code=1):
    """One STRUCTURED failure shape for every tool failure (287f17aaa3ae).

    Before this, a handler crash, an unknown tool and a dispatch failure
    reached the caller as a bare `error` string: no kind, no phase, no
    exception type — so a caller could not isolate, retry or escalate the
    failure, and a non-dict handler result crashed the dispatcher itself
    on `res["tool"] = tool`. Every failure path in dispatch/execute now
    returns this shape (flat `error`/`exit_code` kept for the verdict
    contract in 192aa5d8d385), and `_dispatch_execute` backfills it for
    handler-reported failures, so NO failure leaves without a `failure`.
    """
    return {"ok": False, "tool": tool, "error": str(error),
            "exit_code": exit_code,
            "failure": {"kind": kind, "tool": tool, "phase": phase,
                        "error_type": (type(exc).__name__ if exc is not None
                                       else kind),
                        "message": str(error)}}


def _ensure_failure(res):
    """Backfill `failure` on a handler-reported failure result. Pure-ish."""
    if not isinstance(res, dict) or res.get("ok") or res.get("failure"):
        return res
    if res.get("missing_args") or res.get("empty_args") or res.get("missing_any_of"):
        kind, phase = "usage", "validation"
    elif res.get("hook_blocked") or res.get("decision_blocked") or res.get("denied"):
        kind, phase = "blocked", "gate"
    elif res.get("timeout"):
        kind, phase = "timeout", "execution"
    elif res.get("cancelled"):
        kind, phase = "cancelled", "execution"
    elif res.get("exit_code") == 127:
        kind, phase = "unknown_tool", "lookup"
    elif res.get("invalid_input"):
        kind, phase = "usage", "validation"
    else:
        kind, phase = "semantic", "handler"
    res["failure"] = {"kind": kind, "tool": res.get("tool"), "phase": phase,
                      "error_type": kind,
                      "message": str(res.get("error") or "")}
    return res


def _dispatch_execute_raw(tool, args, run_id=None):
    args = normalize_args(tool, args)
    missing = _missing_required(tool, args)
    empty = _empty_required(tool, args)
    missing_any = _missing_any_of(tool, args)
    if missing or empty or missing_any:
        return _missing_args_reply(tool, missing, empty, missing_any, args=args)
    # A value the tool CANNOT use (a list where the schema declares one value, a
    # number where it declares a string) is a broken call even when every required
    # NAME is present: without this the handler received the raw value and failed
    # later with a nonsense message ("no such file: ['/tmp/a', '/tmp/b']", "no such
    # file: .../12345") the model cannot act on.
    _broken = [text for kind, text in _shape_notes(tool, args)
               if kind in ("scalar", "type", "range")]
    if _broken:
        return _missing_args_reply(tool, [], [], [], args=args)
    fn = _DISPATCH.get(tool)
    injected_action = None
    if fn is None and "." in str(tool or "") and "__" not in str(tool or ""):
        ns, sub = str(tool).split(".", 1)
        if ns in _DISPATCH and ns not in ("fs",):
            fn = _DISPATCH[ns]
            injected_action = sub
    if fn is None:
        # JAG-538: gated tools are `namespace.tool` with no prefix to key on, so the
        # registry schema's own `_origin` is the routing contract (7597c6d8188c: `job.*`
        # routes here too, with the delegation gate instead of the dual one).
        try:
            from longrun.tools import registry as _registry
            _sch = ((_registry.tool_spec(tool) or {}).get("schema") or {})
        except Exception:  # noqa: BLE001
            _sch = {}
        if _sch.get("_origin") in ("exclusive", "delegation"):
            res = _gated_tool(tool, args, run_id=run_id)
            res["tool"] = tool
            res["args"] = args or {}
            return res
    if fn is None:
        try:
            from longrun.core import matrix as _mtx
            pmap = _mtx.discover_promoted_tools()
            if tool in pmap or (tool + ".run") in pmap:
                res = _mtx.execute_promoted_tool(tool, args, run_id=run_id)
                res["tool"] = tool
                res["args"] = args or {}
                return res
            mmap = _mtx.discover_tools()
            if tool in mmap or (tool + ".run") in mmap:
                res = _mtx.execute_tool(tool, args, run_id=run_id)
                res["tool"] = tool
                res["args"] = args or {}
                return res
        except Exception as e:  # noqa: BLE001
            res = _tool_failure(tool, "dispatch", "dispatch",
                                "Matrix tool dispatch failed: %s" % e, exc=e)
            res["origin"] = "matrix"
            return res
        # external MCP tools (<client>__<tool>) route through the MCP client
        if "__" in tool:
            try:
                from longrun.interop import mcp_client
                res = mcp_client.call_tool(tool, args, run_id=run_id)
                res["duration_ms"] = res.get("duration_ms", 0)
                res["tool"] = tool
                return res
            except Exception as e:  # noqa: BLE001
                return _tool_failure(tool, "dispatch", "dispatch",
                                     "external MCP call failed: %s" % e, exc=e)
        return _tool_failure(tool, "unknown_tool", "lookup",
                             "no implementation for tool %r" % tool,
                             exit_code=127)
    args = dict(args or {})
    if injected_action is not None:
        # R160 bug hunt: the subtool is decided by the TOOL NAME, so an explicit
        # `action` in the arguments must agree with it. `setdefault` used to
        # leave a conflicting value in place, and the namespace handler obeys the
        # argument: `memory.recall {"action":"forget"}` ran a physical delete
        # while the gate had judged a read. Fail closed instead of silently
        # running a different subtool from the one policy approved. No explicit
        # action is the normal shape — the name alone decides.
        explicit = str(args.get("action") or "").strip().lower()
        if explicit:
            try:
                from longrun.tools import registry as _registry
                if _registry.canonical_name(ns, args) != tool:
                    return {"ok": False, "exit_code": 64,
                            "error": ("tool %r resolves to a different subtool than its "
                                      "arguments ask for (%r); one call cannot be two "
                                      "subtools" % (tool, args.get("action"))),
                            "tool": tool, "args": args}
            except Exception:  # noqa: BLE001 — a naming probe must not block a handler
                pass
        args.setdefault("action", injected_action)
    try:
        res = fn(args, run_id)
    except Exception as e:  # noqa: BLE001
        res = _tool_failure(tool, "crash", "handler",
                            "tool error: %s" % e, exc=e)
    if not isinstance(res, dict):
        # A handler owes a result dict; anything else used to crash HERE on
        # `res["tool"] = tool` and escape as an unstructured harness crash.
        res = _tool_failure(
            tool, "invalid_result", "handler",
            "tool handler returned %s, expected a result dict"
            % type(res).__name__)
        res["args"] = args
        return res
    res["tool"] = tool
    res["args"] = args
    # 2026-11-08: an UNDECLARED argument was dropped in silence when the call
    # otherwise succeeded, so a typo ("startline" for "start_line") read the whole
    # file and looked correct.
    # 2026-11-17: when the call SUCCEEDS but returns NO payload, the ignored key is
    # the likely cause and the empty answer is a LIE the model acts on — measured on
    # session `architect` msg 19: `glob.list {"pattern":..,"path":..}` searched the
    # default root, returned `(no match)`, and the model concluded the file did not
    # exist. An empty answer next to a dropped argument is INVALID_INPUT (exit 64),
    # never a result. Otherwise the call stays non-fatal and only warns (a3f1a74a2726 A3).
    _ignored = [text for kind, text in _shape_notes(tool, args) if kind == "unknown"]
    if _ignored:
        # R4 (staged): count the occurrence in the existing rule-hit ledger — on
        # BOTH branches — so a week of evidence decides whether the refusal may ship.
        try:
            from longrun.tools import registry as _reg
            # Round 81: the record keeps the call that carried the undeclared
            # argument — the argument name alone names no call.
            _subj = _reg.tool_subject(tool, args)
            for _text in _ignored:
                _reg.note_rule_hit(tool, "unknown_arg", _text, _subj)
        except Exception:  # noqa: BLE001 — counting must never fail a call
            pass
        if res.get("ok") and _result_is_empty(res):
            res = {"ok": False, "tool": tool, "args": args, "exit_code": 64,
                   "invalid_input": True, "ignored_args": list(_ignored),
                   "stdout": res.get("stdout"),
                   "warning": "; ".join(_ignored) + " — ignored",
                   "error": ("%s: %s — the call returned NO result, so the dropped "
                             "argument is the likely cause. This is NOT 'it does not "
                             "exist': fix the argument NAME and call again."
                             % (tool, "; ".join(_ignored)))}
        elif res.get("ok"):
            res["warning"] = "; ".join(_ignored) + " — ignored"
    return res


def _verdict_exit_code(res):
    """Map a tool result to the ONE deterministic exit-code table.

    0 success · 1 semantic failure · 64 usage · 124 timeout
    125 sandbox exec error (only the sandbox sets it) · 126 blocked
    127 unknown tool / no implementation · 130 cancelled
    """
    if res.get("missing_args") or res.get("empty_args") or res.get("missing_any_of"):
        return 64
    if res.get("hook_blocked") or res.get("decision_blocked"):
        return 126
    if res.get("timeout"):
        return 124
    if res.get("cancelled"):
        return 130
    raw = res.get("exit_code")
    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    if res.get("ok"):
        return 0
    error = str(res.get("error") or "")
    if "no implementation" in error or "unknown tool" in error:
        return 127
    return 1


def _dispatch_execute(tool, args, run_id=None):
    """Execute one tool and normalize its verdict before anyone reads it.

    Every return path (usage error, unknown tool, Matrix/MCP dispatch failure,
    handler result, crash) gets exactly one integer `exit_code` and a boolean
    `ok`. A handler that reports `ok:false` without a code becomes 1; only the
    sandbox may claim 125. `ok` and `exit_code` can never disagree.
    """
    res = _dispatch_execute_raw(tool, args, run_id)
    if not isinstance(res, dict):
        res = {"ok": True, "stdout": str(res)}
    res.setdefault("tool", tool)
    res.setdefault("args", args or {})
    _ensure_failure(res)
    code = _verdict_exit_code(res)
    if "ok" not in res:
        res["ok"] = code == 0
    elif res.get("ok") is True and code != 0:
        res["ok"] = False
    elif res.get("ok") is False and code == 0:
        code = 1
    res["exit_code"] = code
    return res


_SCRUB_NAME_FRAGS = ("TOKEN", "SECRET", "PASSWORD", "PRIVATE_KEY", "API_KEY")


def secret_values():
    """Operator secrets that must never be shown to a model (79bc40383511).

    Values (never names) of secret-like env vars plus the same names parsed
    from the repo .env (the file Settings > Keys writes — agents can read it
    through shell/fs). Rebuilt per call: env and .env can change at runtime.
    """
    vals = set()

    def _take(name, val):
        _un = str(name or "").upper()
        if (isinstance(val, str) and len(val) >= 8
                and any(_frag in _un for _frag in _SCRUB_NAME_FRAGS)):
            vals.add(val)

    try:
        for _k, _v in os.environ.items():
            _take(_k, _v)
    except Exception:  # noqa: BLE001
        pass
    try:
        _env = os.path.join(_paths.REPO_ROOT, ".env")
        with open(_env, encoding="utf-8", errors="replace") as _f:
            for _line in _f.read().splitlines():
                _line = _line.strip()
                if not _line or _line.startswith("#") or "=" not in _line:
                    continue
                _k, _, _v = _line.partition("=")
                _v = _v.strip().strip("\"'")
                _take(_k.strip(), _v)
    except OSError:  # noqa: BLE001 — no .env, nothing to add
        pass
    # 29bf71f5ec10: the webhook store's own secrets. `list_hooks` redacts them, but the
    # file lives in the repo data home where `fs.read` is auto-approved, so a
    # plain `fs.read data/webhooks.json` used to hand them to the model.
    try:
        from longrun.core import webhooks as _wh
        for _v in _wh.secret_values():
            if isinstance(_v, str) and len(_v) >= 8:
                vals.add(_v)
    except Exception:  # noqa: BLE001 — the scrubber must survive a broken store
        pass
    return sorted(vals, key=len, reverse=True)


# 29bf71f5ec10: a URL that carries a credential IN the userinfo (`https://user:token@host`)
# is the shape a git remote, a `.git-credentials` line and a pasted clone URL all
# share. It is redacted by PATTERN: the value is not ours to know in advance.
# The COLON is required on purpose: `ssh://git@host` is a username, not a secret,
# and redacting it would confuse a reader of a git config.
_URL_USERINFO = re.compile(r"(?i)\b(https?|ftps?|ssh|git)://[^/\s:@]+:[^/\s@]+@")

# d3174ef75e60: the token-only userinfo the colon rule deliberately left out
# (`https://<token>@host` — GitHub/Forgejo PAT auth). A credential value Longrun
# KNOWS (`secret_values`) is already redacted by value; this catches an UNKNOWN
# one — a pasted clone URL in a log the model reads. Restricted to the web schemes
# (an `ssh://`/`git://` `user@` is a username) and to a long, colon-free userinfo
# (>= 20 chars), so an ordinary username stays readable.
_URL_TOKEN_USERINFO = re.compile(r"(?i)\b(https?|ftps?)://([^/\s:@]{20,})@")


def scrub_text(text, vals=None):
    """Redact operator secret VALUES and credential URLs from model-bound TEXT.

    ONE home for the text redaction rule behind `_scrub_result_secrets`
    (79bc40383511): a known secret value becomes `[redacted-secret]`; a URL
    userinfo credential (`user:token@`, or the token-only `https://<token>@`,
    d3174ef75e60) becomes `[redacted]`. Shared so the tool-result scrubber AND
    the model's own outgoing answer apply the SAME redaction (operator rule:
    secrets never in chat, the diagram's "output filter"). `vals` is the caller's
    already-resolved `secret_values()` when it scrubs many strings at once (the
    walker) — `None` means resolve here. Fail-open: never breaks the caller.
    """
    if not isinstance(text, str) or not text:
        return text
    if vals is None:
        try:
            vals = secret_values()
        except Exception:  # noqa: BLE001 — scrub must never break a caller
            vals = []
    for _v in vals:
        if _v in text:
            text = text.replace(_v, "[redacted-secret]")
    text = _URL_USERINFO.sub(lambda m: m.group(1) + "://[redacted]@", text)
    return _URL_TOKEN_USERINFO.sub(lambda m: m.group(1) + "://[redacted]@", text)


def _scrub_result_secrets(res):
    """Redact operator secret VALUES from a model-bound tool result (79bc40383511).

    Single choke point: `execute()` is the only road a tool observation takes
    to the model, so one scrub here covers shell, fs, git, python and every
    future tool. Names are kept (`LONGRUN_TOKEN=[redacted]`), values are not.
    Skips short values (avoid nuking ordinary words) and never touches keys.
    29bf71f5ec10: the webhook store's secrets are part of `secret_values`, and a URL's
    userinfo credential is redacted by pattern (see `_URL_USERINFO`, and
    `_URL_TOKEN_USERINFO` for the token-only form, d3174ef75e60). The text rule
    itself is `scrub_text`, shared with the answer-side output filter; `secret_values`
    is resolved ONCE here so a large result does not re-read the .env per string.
    """
    try:
        vals = secret_values()
    except Exception:  # noqa: BLE001 — scrub must never break a tool call
        vals = []
    if not isinstance(res, dict):
        return res

    def _walk(node, _seen):
        if isinstance(node, str):
            return scrub_text(node, vals)
        if id(node) in _seen:
            return node
        if isinstance(node, dict):
            _seen.add(id(node))
            for _k in list(node.keys()):
                if isinstance(_k, str):
                    node[_k] = _walk(node[_k], _seen)
            return node
        if isinstance(node, (list, tuple)):
            # v616b: preserve the CONTAINER TYPE — registry/matrix return
            # list SUBCLASSES with magic membership (e.g. _NamespacedToolList
            # answers "echo_plus" for ["echo_plus.run"]). A plain-list rebuild
            # silently killed that contract and broke v500-C.
            _seen.add(id(node))
            _out = [_walk(_x, _seen) for _x in node]
            if isinstance(node, tuple):
                return tuple(_out)
            try:
                return type(node)(_out)
            except Exception:  # noqa: BLE001
                return _out
        return node

    try:
        return _walk(res, set())
    except Exception:  # noqa: BLE001
        return res


def execute(tool, args, run_id=None):
    """Run a tool through the lifecycle hooks (JAG-69), then dispatch.

    `PreToolUse` may BLOCK the call (hook exit 2); `PostToolUse` receives the
    observation. Both are deterministic shell scripts — the model is not asked.
    """
    args = normalize_args(tool, args)
    # JAG-535: a legacy `namespace` + {action: sub} call is the SAME tool as the
    # canonical `namespace.sub` the registry advertises. Canonicalise BEFORE the
    # hooks / decision layer / dispatch so the policy lookup, the `required`
    # validation and the recorded tool name can never disagree.
    try:
        from longrun.tools import registry as _reg
        tool = _reg.canonical_name(tool, args)
    except Exception:  # noqa: BLE001 — naming nicety must never block a tool call
        pass
    try:
        from longrun.tools import hooks
        pre = hooks.run("PreToolUse", tool=tool, args=args or {}, run_id=run_id)
    except Exception:  # noqa: BLE001 — a hook must never break tool execution
        pre = {"blocked": False}
    if pre.get("blocked"):
        res = _tool_failure(tool, "blocked", "gate",
                            "blocked by PreToolUse hook: %s" % pre.get("reason"),
                            exit_code=126)
        res["args"] = args or {}
        res["hook_blocked"] = True
        return res
    # JAG-426 (Domain 6): the local decision layer may reject a futile/denied action
    # BEFORE the approval round-trip. `mode: null` is a no-op and every error fails
    # OPEN, so this can never block a legitimate call.
    try:
        from longrun.model import decision as _decision
        _v = _decision.pre_tool(tool, args)
        if not _v.get("ok", True):
            res = _tool_failure(
                tool, "blocked", "gate",
                "blocked by the decision layer: %s" % _v.get("reason"),
                exit_code=126)
            res["args"] = args or {}
            res["decision_blocked"] = True
            res["decision_model"] = _v.get("model")
            return res
    except Exception:  # noqa: BLE001 — the decision layer must never break a tool
        pass
    # Defense in depth: `registry.classify` guards the CALLER's door, but this
    # function is also reachable directly — a self-evolved Matrix tool runs every
    # step through it, so a step naming a hard-denied action would execute with
    # `ok=True` while its generated docstring claimed to "never bypass a gate".
    # The hard deny is the ONE boundary `approvals.mode=full` never lifts, so
    # re-assert it here, side-effect free (no approval round-trip, no firing
    # accounting), immediately before the dispatch. `deny_hit` is the same judge
    # `classify` uses, so the two can never drift.
    try:
        _hit = registry.deny_hit(tool, args or {})
    except Exception:  # noqa: BLE001 — the guard must never break a tool call
        _hit = ""
    if _hit:
        res = _tool_failure(tool, "blocked", "gate",
                            "matches hard-deny pattern %r" % _hit, exit_code=126)
        res["args"] = args or {}
        res["denied"] = True
        return res
    res = None
    try:
        res = _dispatch_execute(tool, args, run_id=run_id)
    except Exception as e:  # noqa: BLE001 — a tool must never crash the harness
        res = _tool_failure(tool, "crash", "dispatch",
                            "tool crashed: %s" % e, exc=e)
        res["args"] = args or {}
    # 79bc40383511: operator secrets must NEVER reach the model. An agent with shell
    # can `grep` the repo .env, lift LONGRUN_TOKEN and curl the HTTP API around
    # the tool gate (observed: J22 dispatched via shell+curl after job.get was
    # rightly denied). Scrub here — the ONE choke point every model-bound tool
    # result passes — so the credential is unstealable through ANY tool.
    res = _scrub_result_secrets(res)
    try:
        from longrun.tools import hooks
        obs = (res.get("observation") or res.get("error") or res.get("content")
               or res.get("stdout"))
        hooks.run("PostToolUse", tool=tool, args=args or {}, observation=obs,
                  run_id=run_id)
    except Exception:  # noqa: BLE001
        pass
    return res


# Transport/metadata keys that are never the payload the model needs.
_OBS_NOISE = ("tool", "ok", "exit_code", "backend", "sandboxed", "duration_ms",
              "status", "approval")
# The REQUEST echoed back (never a payload) plus the terminal metadata that only
# repeats what the model just sent. Measured 2026-12-06 (session e29b47815bf3):
# `sed -n '1955,2000p'` on a 360-line file printed nothing, and the no-body
# fallback answered the model with its OWN call —
# `result: {"terminal": true, "workspace": …, "command": …, "args": {…}}` —
# instead of "no output", so the model retried the same empty range and then
# emitted an invalid action (the useless `Retry` the operator saw).
_OBS_ECHO = ("args", "command", "workspace", "terminal", "cwd", "shell")
# What a SUCCESS with nothing to show says instead of an empty/echoed result.
_OBS_NOTHING = "(no output — the call succeeded and returned nothing)"


def observation(res, max_chars=1600):
    """Render a tool result as the agent's observation line.

    JAG-347: the payload MUST always reach the model. The renderer used to emit
    only stdout/stderr/path, so any tool whose payload lives elsewhere (fs.read ->
    `content`; fs.write/fs.edit -> counters; self/improve -> structured dicts)
    answered the model with an EMPTY observation (exit=0, no error) and the agent
    acted blind. Now: stdout/stderr/content/path, then an explicit `observation`
    string, and - when the tool produced none of those - a JSON fallback of its
    remaining fields, so no tool can ever render as empty again.

    JAG-523: the FIRST line is always the deterministic verdict
    ``[tool] exit=<code> ok=<bool> backend=… sandboxed=…``. The harness is not an
    LLM, so this line carries the same exit-code table as `_verdict_exit_code`.
    A failure no longer collapses into a bare ``[tool] ERROR: …`` line: the
    verdict header, the message, any partial stdout/stderr and the remaining
    structured fields (kind/name/path/line/sha256/…) all survive.
    """
    head = ("[%s] exit=%s ok=%s backend=%s sandboxed=%s"
            % (res.get("tool"), res.get("exit_code"), res.get("ok"),
               res.get("backend"), res.get("sandboxed")))
    if res.get("background") and res.get("running"):
        # 2026-11-05: a background START has no exit code — the command has not
        # finished. `exit=0` here would read as "it succeeded", which is exactly
        # the confusion the operator reported; say what is true instead.
        head = ("[%s] job %s STARTED — still running, no exit code yet"
                % (res.get("tool"), res.get("job")))
    if not res.get("ok") and res.get("error"):
        bits = [head, "ERROR: " + _truncate(str(res["error"]).strip(), max_chars)]
        _f = res.get("failure")
        if isinstance(_f, dict) and _f.get("kind"):
            bits.append("failure: kind=%s phase=%s type=%s"
                        % (_f.get("kind"), _f.get("phase"), _f.get("error_type")))
        if res.get("warning"):
            bits.append("warning: " + _truncate(str(res["warning"]).strip(), max_chars))
        if res.get("hint"):
            bits.append("hint: " + _truncate(str(res["hint"]).strip(), max_chars))
        if str(res.get("stdout") or "").strip():
            bits.append("stdout: " + _truncate(str(res["stdout"]).strip(), max_chars))
        if str(res.get("stderr") or "").strip():
            bits.append("stderr: " + _truncate(str(res["stderr"]).strip(), max_chars))
        if res.get("content") is not None and not res.get("stdout"):
            bits.append("content: " + _truncate(str(res["content"]).strip(), max_chars))
        # M10c: a timeout (exit 124) has an UNKNOWN outcome — the call may have
        # completed before the timeout fired (Paperclip `runner-api-tools.md`:
        # never auto-replay a mutation whose outcome is unknown). Tell the
        # model to inspect first instead of re-issuing blindly.
        if res.get("exit_code") == 124:
            bits.append("OUTCOME UNKNOWN — the call may have completed before "
                        "the timeout. Do NOT re-issue blindly: inspect first "
                        "(read back the target state) and only then decide. "
                        "A duplicate write is worse than a slow one.")
        extras = {k: v for k, v in res.items()
                  if k not in _OBS_NOISE and k not in _OBS_ECHO
                  and k not in ("error", "observation", "content", "stdout", "stderr", "warning", "hint")}
        if extras:
            bits.append("result: " + _truncate(
                json.dumps(extras, ensure_ascii=False, default=str), max_chars))
        return "\n".join(bits)
    bits = [head]
    has_body = False
    # Fix6: a sandbox/host-execution warning must never be silent. The old code
    # only surfaced it inside the JSON fallback (no-body results), so every
    # normal shell result hid "ran on the host" from the model.
    #
    # 4318a894abcd: a warning/hint is a POINTER, not a payload. Counting them as the body
    # made `self {action:"tools", tool:"fs.write"}` render 146 chars — the verdict
    # line plus "hint: paths, config, docs…" — while the contract the system
    # prompt promises sat in `info["tools"]` and the fallback below was skipped.
    if res.get("warning"):
        bits.append("warning: " + _truncate(str(res["warning"]).strip(), max_chars))
    if res.get("hint"):
        bits.append("hint: " + _truncate(str(res["hint"]).strip(), max_chars))
    if str(res.get("stdout") or "").strip():
        bits.append("stdout: " + _truncate(str(res["stdout"]).strip(), max_chars))
        has_body = True
    if str(res.get("stderr") or "").strip():
        bits.append("stderr: " + _truncate(str(res["stderr"]).strip(), max_chars))
        has_body = True
    if res.get("content") is not None and not res.get("stdout"):
        bits.append("content: " + _truncate(str(res["content"]).strip(), max_chars))
        has_body = True
    if res.get("path"):
        bits.append("path: " + str(res["path"]))
    if res.get("observation"):
        bits.append(_truncate(str(res["observation"]).strip(), max_chars))
        has_body = True
    # 2026-12-07 (operator: "non puoi vedere lo stato dei checkboxes con i tool built
    # in? se e' cosi' fixa subito"): the structured payload was attached ONLY when the
    # result had no stdout. `webui.inspect` answers `{section, settings: {...}, stdout:
    # "inspected …"}`, so `has_body` was already True and the ENTIRE payload was
    # DROPPED — the tool announced it had inspected the section and showed nothing.
    # A tool whose answer IS a struct must render it whether or not it also carries a
    # human-readable line.
    extras = {k: v for k, v in res.items()
              if k not in _OBS_NOISE and k not in _OBS_ECHO
              and k not in ("path", "content", "stdout", "stderr", "warning", "hint")}
    if extras:
        bits.append("result: " + _truncate(
            json.dumps(extras, ensure_ascii=False, default=str), max_chars))
    elif not has_body:
        # A success with no payload must SAY SO. Before this line the only
        # thing left was the request echo, which reads as a result.
        bits.append(_OBS_NOTHING)
    return "\n".join(bits)
