"""pin_lib — the pin system's shared mechanics: LANES, re-pin records, audits.

WHY (2027-01-01, pin-design mandate; diagnosis in the operator's review of
run 2027-01-01_030636Z): the acceptance suite's dominant failure mode was
the TEXT FREEZE — pins asserting exact source/prompt/label text or a
hand-maintained central enumeration, going red on deliberate, already
merged changes with the behaviour intact (15 of 21 reds in the sample
run). No tool distinguished "the text moved" from "the behaviour
regressed", so adjudication was an agent's prose in a commit subject,
and a re-pin (editing the expectation until green) was indistinguishable
from blessing a regression.

This module is the mechanism that replaces the prose:

  * LANES. Every pin carries an explicit header, `# PIN-LANE: gate` (the
    default, blocking) or `# PIN-LANE: quarantine (<kind>) — <reason>`.
    Quarantine pins still RUN in every battery and their reds are
    REPORTED (count + names + logs); they never gate check.sh or the
    battery exit code. The lane is metadata on the pin itself — never a
    filename guess.
  * RE-PIN RECORDS. A sanctioned re-pin (forge.py pins repin) appends a
    `# REPIN-LOG <date> sha256=<diff-hash> checks=<n> justification: …`
    header line to the pin. The audit below recomputes the hash of a
    pin's last change and flags a change no record covers — as far as
    mechanically detectable (see `audit_history` for the honest limit).
  * AUTHORING LINT. A heuristic scan for NEW or MODIFIED pins that freeze
    source text (the class the doctrine forbids). It is a GATE on the
    gate lane: scripts/check.sh fails when one fires; a declared
    `# PIN-LANE: quarantine (...)` pin is the sanctioned exception.

One home: the battery (scripts/pin_lanes.py), check.sh and forge.py all
read lanes/records through here, so the three can never drift apart.
"""
import hashlib
import os
import re
import subprocess

LANE_GATE = "gate"
LANE_QUARANTINE = "quarantine"
LANE_KINDS = ("text-freeze", "enumeration-ratchet")

_HEADER_RE = re.compile(
    r"^#\s*PIN-LANE:\s*(gate|quarantine)\b(?:\s*\(([^)]*)\))?\s*(?:—|--)?\s*(.*)$")
_REPIN_RE = re.compile(
    r"^#\s*REPIN-LOG\s+(\S+)\s+sha256=([0-9a-f]{64})\s+checks=(\d+)\s+"
    r"justification:\s*(.*)$")
_SCAN_LINES = 16

#: The date the REPIN-LOG requirement took effect. Pin changes BEFORE this
#: date are grandfathered by the audit (the record could not exist yet);
#: the audit's window starts here, never in the un-recordable past.
REPIN_ERA_START = "2027-01-01"


def _head_lines(path, n=_SCAN_LINES):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return [next(fh, "") for _ in range(n)]
    except OSError:
        return []


def lane_of(path):
    """(lane, kind, reason) for one pin file; default is the blocking gate."""
    for line in _head_lines(path):
        m = _HEADER_RE.match(line.rstrip("\n"))
        if m:
            return (m.group(1), (m.group(2) or "").strip(),
                    (m.group(3) or "").strip())
    return (LANE_GATE, "", "")


def classify_dir(accdir):
    """{stem: (lane, kind, reason)} for every acceptance pin in `accdir`."""
    out = {}
    try:
        names = sorted(os.listdir(accdir))
    except OSError:
        return out
    for name in names:
        if name.endswith(".py"):
            out[name[:-3]] = lane_of(os.path.join(accdir, name))
    return out


def quarantine_stems(accdir):
    """The stems whose lane is quarantine (they report, they never gate)."""
    return sorted(stem for stem, (lane, _k, _r) in classify_dir(accdir).items()
                  if lane == LANE_QUARANTINE)


def repin_entries(path):
    """The REPIN-LOG records in one pin's header, oldest first."""
    out = []
    for line in _head_lines(path, 64):
        m = _REPIN_RE.match(line.rstrip("\n"))
        if m:
            out.append({"date": m.group(1), "sha256": m.group(2),
                        "checks": int(m.group(3)),
                        "justification": m.group(4).strip()})
    return out


def check_call_count(text):
    """How many `check(` assertions a pin source carries (coverage floor)."""
    return len(re.findall(r"(?m)^\s*check\(|(?<![\w.])check\(", text))


def _diff_content_lines(diff_text):
    """The expectation-bearing lines of a unified diff, normalised.

    Only +/- content lines count, and lines carrying the pin's own
    bookkeeping (PIN-LANE / REPIN-LOG headers) are excluded: the record a
    re-pin writes must hash the EXPECTATION change, not the act of
    recording it, or the hash could never match the committed diff.
    """
    out = []
    for line in (diff_text or "").splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line[:1] in ("+", "-"):
            if "REPIN-LOG" in line or "PIN-LANE:" in line:
                continue
            out.append(line)
    return out


def diff_hash(diff_text):
    """The sha256 a REPIN-LOG entry records for one pin-file diff."""
    body = "\n".join(_diff_content_lines(diff_text))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def diff_is_bookkeeping_only(diff_text):
    """True when a pin diff touches no expectation-bearing line at all
    (header/comment-only change — a classification edit, not a re-pin)."""
    return not any(line[1:].strip() and not line[1:].strip().startswith("#")
                   for line in _diff_content_lines(diff_text))


def run_git(repo, *argv):
    proc = subprocess.run(["git", "-C", repo] + list(argv),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return proc.stdout


def worktree_pin_changes(repo, accdir_rel="tests/acceptance"):
    """Pin files whose working-tree/staged diff is NOT covered by a record.

    Returns [(relpath, diffhash)]. A change is covered when the pin's
    header carries a REPIN-LOG entry whose sha256 equals the hash of the
    CURRENT diff (staged + unstaged combined) for that file. This is the
    mechanically detectable core of the no-silent-repin rule: a hand edit
    that was never passed through `forge.py pins repin --accept` hashes
    differently from every record in the file.
    """
    out = []
    names = run_git(repo, "status", "--porcelain", "--", accdir_rel)
    if names is None:
        return out
    for line in names.splitlines():
        rel = line[3:].strip()
        if not rel.endswith(".py") or " -> " in rel:
            continue
        diff = run_git(repo, "diff", "HEAD", "--", rel) or ""
        if not diff or diff_is_bookkeeping_only(diff):
            continue
        h = diff_hash(diff)
        entries = repin_entries(os.path.join(repo, rel))
        if all(e["sha256"] != h for e in entries):
            out.append((rel, h))
    return out


def audit_history(repo, since=REPIN_ERA_START, accdir_rel="tests/acceptance"):
    """Flag pins whose LAST change (at/after `since`) no REPIN-LOG covers.

    For each pin, take the newest commit touching it since `since`; hash
    that commit's diff for the file; the change is covered iff the pin at
    HEAD carries a REPIN-LOG entry with that hash. Returns
    [(stem, commit, diffhash)].

    HONEST LIMIT: this sees only each pin's NEWEST change — an uncovered
    re-pin buried under a later covered one is invisible here — and only
    changes inside the audited window. It is a tripwire for the common
    case (a pin edited and committed without the sanctioned path), not a
    proof that no silent re-pin ever happened.
    """
    out = []
    log = run_git(repo, "log", "--since", since, "--format=%H", "--", accdir_rel)
    if log is None:
        return out
    seen = set()
    for commit in log.split():
        diff = run_git(repo, "show", "--format=", commit, "--", accdir_rel)
        if not diff:
            continue
        for rel in re.findall(r"(?m)^\+\+\+ b/(tests/acceptance/\S+\.py)$", diff):
            if rel in seen:
                continue
            part = run_git(repo, "show", "--format=", commit, "--", rel) or ""
            if diff_is_bookkeeping_only(part):
                continue
            seen.add(rel)
            h = diff_hash(part)
            entries = repin_entries(os.path.join(repo, rel))
            if all(e["sha256"] != h for e in entries):
                out.append((os.path.basename(rel)[:-3], commit[:12], h))
    return out


# --------------------------------------------------------------------------
# Authoring lint (item 3, a GATE since 2027-01-02): heuristic. It flags a NEW
# or MODIFIED pin that READS a file under src/ or webui/ into a variable and
# then asserts string MEMBERSHIP against that variable (the text-freeze
# shape). It cannot see freezes built from constants, imported helpers or
# rendered output — those remain doctrine (CODING_STANDARDS) plus review.
# `gate_lint_violations` is the ONE gate predicate: scripts/check.sh fails
# on a gate-lane violation; a declared quarantine pin is exempt.
# --------------------------------------------------------------------------
_ASSIGN_RE = re.compile(r"(?m)^\s*(\w+)\s*=\s*")
_SRC_RE = re.compile(r"[\"']src[\"']|[\"']webui[\"']|/src/|/webui/|_read_spa")


def authoring_lint(path):
    """[reason, …] if a pin file shows the text-freeze shape, else [].

    A variable counts as SOURCE TEXT when its assignment window (the
    statement, up to 500 chars) opens/reads a path under src/ or webui/;
    a membership assert against such a variable is the freeze shape.
    Nested calls (os.path.join inside open) defeated a one-line regex in
    the first proof — hence the window, not the line.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    if not _SRC_RE.search(text):
        return []
    textvars = set()
    for m in _ASSIGN_RE.finditer(text):
        window = text[m.start():m.start() + 500]
        if ("open(" in window or "read_text(" in window
                or "_read(" in window) and _SRC_RE.search(window) \
                and (".read()" in window or "read_text(" in window
                     or "_read(" in window):
            textvars.add(m.group(1))
    reasons = []
    for var in sorted(textvars):
        if re.search(r"\S+\s+(?:not\s+)?in\s+%s\b" % re.escape(var), text) \
                or re.search(r"\b%s\s*\[" % re.escape(var), text):
            reasons.append(
                "asserts membership against `%s`, text read from src/webui "
                "(text-freeze shape)" % var)
            break
    return reasons


def unrunnable_pin(path):
    """True when a pytest-style pin can NEVER fail under `python3 <file>`.

    2027-01-01 (autodebug 20270101-1540, class `unrunnable_pin`): the battery runs
    every pin as `python3 <file>` (tests/battery.sh `_isolated_py`). A module whose
    assertions live ONLY inside `def test_*` functions, with no `__main__` and no
    module-level call, therefore exits 0 having asserted NOTHING — measured on
    a0703591b92c, 12580550314c, e32ebb071ceb, f0ab54774c16, reported GREEN for a
    whole round while the diagram gate it guards was RED. A pin the harness can
    never fail is worse than no pin: it converts a red gate into a green report.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return False
    if not re.search(r"^def test_", text, re.M):
        return False                      # check()-style pin: runs at import
    if "__main__" in text:
        return False                      # carries a runner
    if re.search(r"^(?:test_\w+)\s*\(", text, re.M):
        return False                      # calls its own tests at module level
    return True


def unrunnable_pins(accdir):
    """[(name, reason)] for every pin under `accdir` that cannot fail.

    ONE predicate, TWO callers: `scripts/pin_authoring_lint.py` (prints) and
    `tests/acceptance/<guard pin>` (asserts), so the rule has a single home.
    """
    out = []
    try:
        names = sorted(os.listdir(accdir))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".py"):
            continue
        p = os.path.join(accdir, fn)
        if unrunnable_pin(p):
            out.append((fn, "pytest-style def test_* with no __main__ and no "
                            "module-level call — `python3 <file>` exits 0 having "
                            "asserted nothing"))
    return out


def changed_pin_files(repo, accdir_rel="tests/acceptance"):
    """Pin files NEW or MODIFIED relative to HEAD (untracked, added, edited, renamed).

    Deleted pins are excluded; a rename contributes its NEW path. The
    authoring gate scans THIS set (2027-01-02): a pin edited in the working
    tree is as new as an untracked one.
    """
    out = []
    # -uall: a fresh checkout may hold the whole tests/acceptance dir untracked;
    # plain porcelain would collapse it to `?? tests/acceptance/` and miss every
    # new pin (measured in the gate's own fixture).
    names = run_git(repo, "status", "--porcelain", "-uall", "--", accdir_rel)
    if names is None:
        return out
    for line in names.splitlines():
        code, rel = line[:2], line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        if not rel.endswith(".py") or "D" in code:
            continue
        if any(c in code for c in "?AMRC"):
            out.append(rel)
    return out


def gate_lint_violations(repo, accdir_rel="tests/acceptance"):
    """[(relpath, reason)] for NEW/MODIFIED GATE-lane pins in the text-freeze shape.

    ONE gate predicate: scripts/pin_authoring_lint.py (and through it
    check.sh / preship) calls this; nothing re-implements the rule. A pin
    already declared `# PIN-LANE: quarantine (...)` is a recorded exception
    and never violates; a gate-lane pin (the default) in the freeze shape does.
    """
    out = []
    for rel in changed_pin_files(repo, accdir_rel):
        path = os.path.join(repo, rel)
        lane, _kind, _reason = lane_of(path)
        if lane != LANE_GATE:
            continue
        for reason in authoring_lint(path):
            out.append((rel, reason))
            break
    return out
