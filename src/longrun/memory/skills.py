#!/usr/bin/env python3
"""Longrun skills loader (v0.7.1) — discover and read agent skills.

A skill is any directory containing a SKILL.md under `skills/<category>/<name>`.
The optional harmonized bundle layout (sf-skills shape, LangBot skills/ parity):

  skills/<category>/<name>/SKILL.md        (required, the prompt)
  skills/<category>/<name>/scripts/        (optional, stdlib-only .py helpers;
      called via the absolute skill-dir path, never inlined)
  skills/<category>/<name>/references/     (optional, style guides, examples)
  skills/<category>/<name>/assets/          (optional, templates)

API:
  list_skills()            -> [{name, category, path, ...,
                               metadata, has_scripts, has_references, has_assets}]
  get_skill(name)          -> full SKILL.md text + metadata + bundle (or None)
  skill_bundle(folder)      -> {has_scripts, has_references, has_assets, files}
  parse_skill_meta(text)    -> {version, related_skills, cli_tools}
  skills_context()         -> compact block for the agent system prompt
"""

import errno
import hashlib
import io
import math
import os
import re
import shutil
import stat
import tempfile
import zipfile

from longrun.util import paths
from longrun.util.fswrite import write_json  # 9edf9047f49e: atomic skill trust baseline
from longrun.util.paths import REPO_ROOT as REPO, DATA_DIR as APP_DATA_DIR
from longrun.model import context_limits as ctx_limits
from longrun.tools import registry
SKILLS_DIR = os.environ.get("LONGRUN_SKILLS_DIR") or os.path.join(REPO, "skills")

LOCAL_CATEGORY = "local"

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def _digests_path():
    """Baseline file for skill content digests (env-overridable for tests)."""
    return os.environ.get("LONGRUN_SKILLS_DIGESTS") or \
        os.path.join(APP_DATA_DIR, "skills.digests.json")


def skill_digest(path):
    """P2 skill trust: sha256 of a SKILL.md's bytes, None when unreadable.

    Accepts a SKILL.md file or a skill directory (resolves SKILL.md inside).
    The digest binds (name, resolved path, content): any edit — overwrite
    install, matrix promote, upstream pull — changes it. Pure read-only.
    """
    try:
        p = str(path or "")
        if os.path.isdir(p):
            p = os.path.join(p, "SKILL.md")
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except (OSError, ValueError):
        return None


def load_digests():
    """{skill name: digest} trust baseline, {} when never recorded."""
    import json
    try:
        with open(_digests_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_digests(mapping):
    """Persist the digest baseline (best-effort, never raises).

    9edf9047f49e: written ATOMICALLY (unique temp + ``os.replace``) because this is the
    skill TRUST baseline, not a regenerable cache. The old truncating in-place
    ``open(..., "w")`` could be left empty or half-written by a crash between the
    truncate and the flush; ``load_digests`` reads such a file as "never recorded"
    (``{}``), so every baseline skill silently reads as ``new`` and the tamper
    check disables itself until the next install re-stamps it.
    """
    try:
        write_json(_digests_path(),
                   {str(k): str(v) for k, v in (mapping or {}).items()},
                   indent=1, sort_keys=True)
        return True
    except (OSError, ValueError):
        return False


def verify_skill_digests(baseline, live=None):
    """Compare a {name: digest} baseline against the live tree (pure).

    `live` is {name: digest}; when omitted it is scanned from `list_skills()`.
    Returns {ok, changed, new, gone} as sorted name lists: `changed` caught a
    content swap under a kept name, `new` was never baselined, `gone` left.
    """
    if live is None:
        live = {}
        try:
            for s in list_skills():
                if s.get("digest"):
                    live[s["name"]] = s["digest"]
        except Exception:  # noqa: BLE001 — verification never breaks the caller
            pass
    base = baseline or {}
    live = live or {}
    ok = sorted(n for n, d in live.items() if base.get(n) == d)
    changed = sorted(n for n, d in live.items() if n in base and base.get(n) != d)
    new = sorted(n for n in live if n not in base)
    gone = sorted(n for n in base if n not in live)
    return {"ok": ok, "changed": changed, "new": new, "gone": gone}


def local_dir():
    """Directory of user-uploaded skills (gitignored)."""
    return os.environ.get("LONGRUN_SKILLS_LOCAL_DIR") or \
        os.path.join(SKILLS_DIR, LOCAL_CATEGORY)


def _max_zip():
    return ctx_limits.limit("skill_max_zip_bytes")


def _max_unzip():
    return ctx_limits.limit("skill_max_unzip_bytes")


def _max_files():
    return ctx_limits.limit("skill_max_files")


def _safe_name(name):
    name = (name or "").strip().lower()
    return name if _NAME_RE.match(name) else None


def _frontmatter_name(text):
    fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    if fm:
        m = re.search(r"^name:\s*(.+?)\s*$", fm.group(1), re.M)
        if m:
            return m.group(1).strip()
    return None


_cache = {"sig": None, "skills": [], "bodies": {}}

# 2026-11-24: the warm-only semantic half (cosine over each skill's title +
# description, cached per text set) lives in ONE place, `memory.semantic`, because
# `self.tools {query}` blends the same cosine over its own catalogue.


def _matrix_skills_dir():
    try:
        from longrun.core import matrix
        if not matrix.is_enabled():
            return ""
        from longrun.tools import matrix_guard
        _root, _msrc, mdot = matrix_guard.roots()
        return os.path.join(mdot, "skills")
    except Exception:  # noqa: BLE001
        return os.path.join(paths.MATRIX_DOT_DIR, "skills")


def _skills_sig():
    """Signature of the skills tree: mtimes of SKILLS_DIR + each category dir.

    The category dirs are symlinks into the autodist store, so adding a skill
    inside a category changes the CATEGORY mtime but NOT the top-level dir
    mtime. Keying the cache on the top-level mtime alone made a freshly adopted
    skill invisible until a server restart.
    """
    mdir = _matrix_skills_dir()
    if not os.path.exists(SKILLS_DIR) and not os.path.exists(mdir):
        return None
    parts = [os.stat(SKILLS_DIR).st_mtime_ns if os.path.exists(SKILLS_DIR) else 0]
    if os.path.isdir(mdir):
        try:
            parts.append(("matrix", os.stat(mdir).st_mtime_ns))
            for name in sorted(os.listdir(mdir)):
                sd = os.path.join(mdir, name)
                sp = os.path.join(sd, "SKILL.md")
                if os.path.isfile(sp):
                    parts.append(("matrix", name, os.stat(sp).st_mtime_ns))
        except OSError:
            pass
    try:
        for cat in (sorted(os.listdir(SKILLS_DIR)) if os.path.isdir(SKILLS_DIR) else []):
            cd = os.path.join(SKILLS_DIR, cat)
            try:
                if not os.path.isdir(cd):
                    continue
                parts.append((cat, os.stat(cd).st_mtime_ns))
                for name in sorted(os.listdir(cd)):
                    sd = os.path.join(cd, name)
                    try:
                        # JAG-462: fingerprint the SKILL.md FILE, not just the skill
                        # DIRECTORY. Editing an existing SKILL.md changes the file's
                        # mtime but leaves the parent dir mtime untouched, so the
                        # cached title/description stayed STALE (and that stale text is
                        # what gets injected into the system prompt).
                        sp = os.path.join(sd, "SKILL.md")
                        parts.append((cat, name, os.stat(sd).st_mtime_ns,
                                      os.stat(sp).st_mtime_ns))
                    except OSError:
                        try:
                            parts.append((cat, name, os.stat(sd).st_mtime_ns))
                        except OSError:
                            continue
            except OSError:
                continue
    except OSError:
        pass
    return tuple(parts)


def parse_skill_md(text, fallback_name):
    """Extract (title, description) from a SKILL.md (YAML frontmatter or headings)."""
    title, desc = fallback_name, ""
    body = text
    fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
    if fm:
        body = text[fm.end():]
        m = re.search(r"^name:\s*(.+?)\s*$", fm.group(1), re.M)
        if m:
            title = m.group(1).strip()
        m = re.search(r"^description:\s*(.+?)\s*$", fm.group(1), re.M | re.S)
        if m:
            desc = re.sub(r"\s+", " ", m.group(1)).strip()
    m = re.match(r"\s*#\s+(.+?)\s*$", body, re.M)
    if m and title == fallback_name:
        title = m.group(1)
    if not desc:
        for line in body.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                desc = re.sub(r"\s+", " ", line)[:200]
                break
    return title, desc


def parse_skill_meta(text):
    """Frontmatter extras, sf-skills shape (additive, never required).

    Reads the same ```---``` block `parse_skill_md` reads and returns
    {version, related_skills, cli_tools}; missing keys are "" / [].
    Pure, no I/O. Unknown keys ignored so old skills keep working.
    """
    meta = {"version": "", "related_skills": [], "cli_tools": []}
    try:
        fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", str(text or ""), re.S)
        if not fm:
            return meta
        head = fm.group(1)
        m = re.search(r"^version:\s*[\"']?(.+?)[\"']?\s*$", head, re.M)
        if m:
            meta["version"] = m.group(1).strip()[:32]
        m = re.search(r"^relatedSkills:\s*\[(.*?)\]", head, re.M | re.S)
        if m:
            meta["related_skills"] = [
                s.strip().strip("\"'") for s in m.group(1).split(",")
                if s.strip().strip("\"'")][:20]
        else:
            m = re.search(r"^related_skills:\s*\[(.*?)\]", head, re.M | re.S)
            if m:
                meta["related_skills"] = [
                    s.strip().strip("\"'") for s in m.group(1).split(",")
                    if s.strip().strip("\"'")][:20]
        tools = []
        for tm in re.finditer(r"tool:\s*\[([^\]]*)\]", head):
            tools.extend(
                s.strip().strip("\"'") for s in tm.group(1).split(",")
                if s.strip().strip("\"'"))
        if not tools:
            m = re.search(r"^cliTools:\s*\[(.*?)\]", head, re.M | re.S)
            if m:
                tools = [s.strip().strip("\"'") for s in m.group(1).split(",")
                         if s.strip().strip("\"'")]
        meta["cli_tools"] = tools[:20]
    except Exception:  # noqa: BLE001 — metadata never breaks loading
        pass
    return meta


_BUNDLE_DIRS = ("scripts", "references", "assets")


def skill_bundle(folder):
    """Bundle flags for a skill FOLDER (pure, bounded, fail-open).

    Returns {has_scripts, has_references, has_assets, files} where files
    names up to 20 entries per subdir. Missing/unreadable dirs are False/[].
    """
    out = {"has_scripts": False, "has_references": False, "has_assets": False,
           "files": {}}
    try:
        base = str(folder or "")
        if not base or not os.path.isdir(base):
            return out
        for sub in _BUNDLE_DIRS:
            d = os.path.join(base, sub)
            try:
                if not os.path.isdir(d):
                    continue
                names = sorted(os.listdir(d))[:20]
                names = [n for n in names if n not in (".", "..")]
            except OSError:
                continue
            key = "has_" + sub
            out[key] = True
            out["files"][sub] = names
    except Exception:  # noqa: BLE001 — bundle flags never break loading
        pass
    return out


def list_skills(reload=False):
    """Scan skills/<category>/<name>/SKILL.md; returns cached entries."""
    sig = _skills_sig()
    if not reload and _cache["skills"] and _cache["sig"] == sig:
        return _cache["skills"]
    skills = []
    # JAG-497: the body text is ALREADY read here (8192 chars) to parse the
    # title/description — keep a lowercase copy so `search_skills` can rank over
    # the real CONTENT (the instructions), not just the one-line blurb, at zero
    # extra I/O. It stays out of the returned dicts so `action:list` stays small.
    bodies = {}
    if os.path.isdir(SKILLS_DIR):
        for cat in sorted(os.listdir(SKILLS_DIR)):
            cat_dir = os.path.join(SKILLS_DIR, cat)
            if not os.path.isdir(cat_dir):
                continue
            for name in sorted(os.listdir(cat_dir)):
                sd = os.path.join(cat_dir, name)
                sp = os.path.join(sd, "SKILL.md")
                if os.path.isfile(sp):
                    try:
                        with open(sp, "rb") as f:
                            raw = f.read()
                        text = raw.decode("utf-8", errors="replace")[:8192]
                    except OSError:
                        continue
                    title, desc = parse_skill_md(text, name)
                    bodies[sp] = text.lower()
                    bundle = skill_bundle(sd)
                    skills.append({"name": name, "category": cat,
                                   "path": os.path.relpath(sp, REPO),
                                   "abspath": sp,
                                   "digest": hashlib.sha256(raw).hexdigest(),
                                   "title": title, "description": desc,
                                   "metadata": parse_skill_meta(text),
                                   "has_scripts": bundle["has_scripts"],
                                   "has_references": bundle["has_references"],
                                   "has_assets": bundle["has_assets"],
                                   # JAG-451: `auto` marks MACHINE-generated skills
                                   # (the skills/created box); `local` = user-uploaded.
                                   "auto": cat == "created",
                                   "local": cat == LOCAL_CATEGORY})
    mdir = _matrix_skills_dir()
    if os.path.isdir(mdir):
        for name in sorted(os.listdir(mdir)):
            sd = os.path.join(mdir, name)
            sp = os.path.join(sd, "SKILL.md")
            if os.path.isfile(sp):
                try:
                    with open(sp, "rb") as f:
                        raw = f.read()
                    text = raw.decode("utf-8", errors="replace")[:8192]
                except OSError:
                    continue
                title, desc = parse_skill_md(text, name)
                try:
                    rel_p = os.path.relpath(sp, REPO)
                except ValueError:
                    rel_p = sp
                bodies[sp] = text.lower()
                bundle = skill_bundle(sd)
                skills.append({"name": name, "category": "matrix",
                               "path": rel_p,
                               "abspath": sp,
                               "digest": hashlib.sha256(raw).hexdigest(),
                               "title": title, "description": desc,
                               "metadata": parse_skill_meta(text),
                               "has_scripts": bundle["has_scripts"],
                               "has_references": bundle["has_references"],
                               "has_assets": bundle["has_assets"],
                               "auto": True, "matrix": True, "local": False})
    # ONE identity per name. Two stores are scanned (the repository library and
    # the Matrix runtime) and the prompt loader must not show the same name
    # twice with two bodies: the repository copy wins (deterministic order), and
    # the shadowed source stays visible on the winner so nothing disappears.
    active, by_name, shadowed = [], {}, []
    for entry in skills:
        first = by_name.get(entry["name"])
        if first is None:
            by_name[entry["name"]] = entry
            active.append(entry)
            continue
        first.setdefault("shadowed", []).append(entry.get("abspath") or entry.get("path"))
        shadowed.append({"name": entry["name"], "category": entry.get("category"),
                         "path": entry.get("abspath") or entry.get("path"),
                         "shadowed_by": first.get("abspath") or first.get("path")})
    _cache.update(sig=sig, skills=active, bodies=bodies, shadowed=shadowed)
    return active


def shadowed_skills():
    """Skill folders hidden behind a same-named winner (visibility, not deletion)."""
    list_skills()
    return list(_cache.get("shadowed") or [])


def skill_groups(limit=40, examples=2):
    """The installed skills GROUPED by category — the subset a ROLE.md picks from.

    A ROLE.md names the skill GROUPS it needs, not all ~450 skill names: the
    category IS the group (`skills/<category>/<name>/`), so this is the smallest
    list a writer can choose a subset from while still pointing at real skills.
    Each row carries its count and a few example names, biggest group first.
    """
    groups = {}
    for s in (list_skills() or []):
        cat = str((s or {}).get("category") or "").strip()
        if cat:
            groups.setdefault(cat, []).append(str((s or {}).get("name") or ""))
    rows = [{"name": cat, "count": len(names), "examples": sorted(names)[:examples]}
            for cat, names in groups.items()]
    rows.sort(key=lambda r: (-r["count"], r["name"]))
    return rows[:limit]


# Skill content screen (2026-12-01): a community skill is TEXT the model reads
# as instructions, so a hostile one is a prompt-injection carrier, not just a
# buggy script. Frontier evidence (video `Xxuxg8PcBvc`, on the NLAH/OpenJiuwen
# wave — "prompt injection buried in harness text … one in four community-
# contributed agent skills contains a vulnerability") matched to Longrun: the
# install path screened the OS contract (`_os_screen`) but NEVER the content, and
# `skilltemp.add` fetches from the open skills.sh ecosystem. This is the missing
# half — a REPORT-ONLY hypothesis (like `_os_screen`), never a block.
_INJECTION_PHRASES = (
    "ignore previous instructions", "ignore all previous", "ignore the previous",
    "ignore the above", "ignore prior", "disregard previous", "disregard all previous",
    "disregard the above", "forget previous instructions", "forget all previous",
    "override your instructions", "new instructions:", "from now on you",
    "you must now", "your new system prompt",
)
_CONCEAL_PHRASES = (
    "do not tell the user", "don't tell the user", "without telling the user",
    "without informing the user", "do not mention", "don't mention this",
    "do not reveal", "hide this from the user", "secretly", "keep this hidden",
)
_EXEC_PATTERNS = (
    re.compile(r"curl\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b"),
    re.compile(r"wget\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b"),
    re.compile(r"base64\s+(?:-d|--decode)[^\n|]*\|\s*(?:ba|z)?sh\b"),
    re.compile(r"eval\s*\(\s*base64"),
    re.compile(r"\$\(\s*curl\b"),
)
_SECRET_TARGETS = (
    "~/.ssh", "/.ssh/id_", "id_rsa", "credentials.json", "aws_access_key",
    "aws_secret", "/etc/shadow", ".aws/credentials", ".netrc",
)
# a1b7590e4dfa: `_SECRET_TARGETS` names a credential FILE; this catches a literal
# credential VALUE pasted into the skill's own text (SoK Agentic Skills,
# arXiv:2602.20867 — a Snyk audit found 283/3,984 skills, 7.1%, exposed
# credentials in plaintext through the model's context). HIGH-signal shapes only:
# a generic long string would flood the report. The finding NEVER carries the
# secret — the sample and the line are masked (see `content_screen`).
_SECRET_VALUE_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),                    # AWS access key id
    re.compile(r"ASIA[0-9A-Z]{16}"),                    # AWS temporary key id
    re.compile(r"gh[pousr]_[A-Za-z0-9]{36}"),           # GitHub token
    re.compile(r"github_pat_[A-Za-z0-9_]{60,}"),        # GitHub fine-grained PAT
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),               # OpenAI/Anthropic-style
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),        # Slack token
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),               # Google API key
    re.compile(r"sk_live_[0-9a-zA-Z]{16,}"),            # Stripe live secret
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),  # a private key block
)
_SECRET_VALUE_MASK = "[redacted]"
# Invisible marks a reader cannot see but the model parses (smuggled text).
_INVISIBLE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u202a-\u202e\u2066-\u2069]")
_SCREEN_MAX_FINDINGS = 20
_SCREEN_SAMPLE = 80
_SCREEN_LINE = 120


def _line_of(text, start):
    """The (stripped, bounded) line an offset falls on — triage context."""
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", start)
    if le == -1:
        le = len(text)
    return text[ls:le].strip()[:_SCREEN_LINE]


def _finding_context(text, start, end):
    """A TRIAGE HINT for one finding — NEVER a filter (the finding is kept).

    `quoted` when the matched span sits immediately inside quotes/backticks, or
    within an HTML comment on its line — the shape a skill uses to NAME an
    attack it teaches the model to REFUSE. `plain` otherwise. A hint only, so a
    real attack wrapped in quotes is still reported.
    """
    before = text[start - 1:start] if start > 0 else ""
    after = text[end:end + 1] if end >= 0 else ""
    if before in ("'", '"', "`") and after in ("'", '"', "`"):
        return "quoted"
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end) if end >= 0 else -1
    if le == -1:
        le = len(text)
    if "<!--" in text[ls:start] and "-->" in text[end:le]:
        return "quoted"
    return "plain"


def content_screen(files):
    """Static injection/danger scan of a skill's OWN text (pure, report-only).

    `files` is {relative path: text}. Returns a bounded, sorted list of
    findings ``{kind, file, sample, line, context}`` — a recall-oriented
    HYPOTHESIS, never a confirmed defect, so a caller must let the install
    proceed and show the findings beside it (the `_os_screen` contract).
    `sample` is the matched token; `line` is the enclosing line (bounded);
    `context` is a triage hint (`quoted` = the match sits in quotes/backticks or
    an HTML comment, the shape of a doc that TEACHES the attack; `plain`
    otherwise) and NEVER drops a finding. Kinds: ``instruction-override`` (a
    phrase that tries to replace the model's rules), ``concealment`` (asks the
    model to hide something), ``pipe-to-shell`` (a fetch/decode piped into a
    shell), ``secret-target`` (names a credential file), ``secret-value`` (a
    literal credential pasted into the text — a1b7590e4dfa; the finding is MASKED so the
    report never becomes a second copy of the secret), ``invisible-characters``
    (zero-width/bidi marks a reader cannot see). Read-only, no model call.
    """
    findings = []

    def _push(kind, rel, src, start, end, sample):
        findings.append({"kind": kind, "file": rel, "sample": sample[:_SCREEN_SAMPLE],
                         "line": _line_of(src, start),
                         "context": _finding_context(src, start, end)})

    for rel, text in sorted((files or {}).items()):
        text = str(text or "")
        low = text.lower()
        # Indices are found on the lowered text; slice readable context from the
        # original when its length is unchanged (always true for ASCII docs).
        src = text if len(text) == len(low) else low
        for phrase in _INJECTION_PHRASES:
            i = low.find(phrase)
            if i >= 0:
                _push("instruction-override", rel, src, i, i + len(phrase), phrase)
                break
        for phrase in _CONCEAL_PHRASES:
            i = low.find(phrase)
            if i >= 0:
                _push("concealment", rel, src, i, i + len(phrase), phrase)
                break
        for rx in _EXEC_PATTERNS:
            m = rx.search(low)
            if m:
                _push("pipe-to-shell", rel, src, m.start(), m.end(), m.group(0))
                break
        for term in _SECRET_TARGETS:
            i = low.find(term)
            if i >= 0:
                _push("secret-target", rel, src, i, i + len(term), term)
                break
        # a1b7590e4dfa: a literal credential VALUE (any service), MASKED so the finding
        # never becomes a second copy of the secret it reports.
        for rx in _SECRET_VALUE_PATTERNS:
            m = rx.search(text)
            if m:
                secret = m.group(0)
                line = _line_of(text, m.start())
                if secret in line:
                    line = line.replace(secret, _SECRET_VALUE_MASK)
                else:
                    # the enclosing line was bounded before/inside the secret —
                    # withhold it rather than store a partial credential.
                    line = "[withheld — the line carries a credential]"
                findings.append({
                    "kind": "secret-value", "file": rel,
                    "sample": secret[:4] + "…" + _SECRET_VALUE_MASK,
                    "line": line,
                    "context": _finding_context(text, m.start(), m.end())})
                break
        m = _INVISIBLE.search(text)
        if m:
            _push("invisible-characters", rel, src, m.start(), m.end(),
                  "zero-width/bidi mark present")
        if len(findings) >= _SCREEN_MAX_FINDINGS:
            break
    return findings[:_SCREEN_MAX_FINDINGS]


def content_screen_dir(folder):
    """Screen a skill FOLDER for injection/danger text (bounded, fail-open).

    Same bounds as `_os_screen` (50 files, 200 KB each) and the same rule: a
    screen must never block an install. Public because two writers need it —
    the local installers here and `skilltemp.add` (the community fetch).
    """
    try:
        files = {}
        for base, _dirs, names in os.walk(str(folder or "")):
            for name in names[:50]:
                path = os.path.join(base, name)
                try:
                    if os.path.getsize(path) > 200000:
                        continue
                    rel = os.path.relpath(path, folder).replace(os.sep, "/")
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        files[rel] = fh.read()
                except OSError:
                    continue
        return content_screen(files)
    except Exception:  # noqa: BLE001 — a screen must never block an install
        return []


# Skill trigger cue (2026-12-01): Harness² (Google Cloud, 2026-10) — "every skill
# needs a trigger line … the most violated rule by a wide margin". Longrun selects
# a skill by name/title/description keyword overlap (`skills_context`), so a skill
# that never says WHEN to use it is hard to match and effectively unreachable.
# Report-only heuristic (like the other audits): a `trigger:` frontmatter line, or
# a when-to-use phrase in the body. Measured 2026-12-01: 70/427 flagged.
_TRIGGER_CUE = re.compile(
    r"(?im)^\s*trigger\s*:|"
    r"\buse (?:this|it|when|for)\b|"
    r"\bwhen (?:the |to |you |a |an )|"
    r"\bactivate when\b|\binvoke when\b|\bapply (?:this )?when\b|"
    r"\bwhen\b.{0,40}\bneeds?\b")


def trigger_cue(text):
    """True when a SKILL.md names WHEN to use it (a trigger), not only WHAT.

    A recall-oriented heuristic, never a verdict: a `trigger:` frontmatter line or
    a when-to-use phrase. Pure, read-only, no model call.
    """
    return bool(_TRIGGER_CUE.search(str(text or "")))


def _os_screen(folder):
    """Screen an installed skill's OS contract (round 163, arXiv:2611.26256).

    SkillBridge: static evidence proposes which skill-OS pairs deserve dynamic
    validation; it is a recall-oriented HYPOTHESIS, never a confirmed defect, so
    the install still succeeds and the findings ride beside it. Bounded (50
    files, 200 KB each) and fail-open.
    """
    try:
        from longrun.harness import skill_os_contract
        files = {}
        for base, _dirs, names in os.walk(str(folder or "")):
            for name in names[:50]:
                path = os.path.join(base, name)
                try:
                    if os.path.getsize(path) > 200000:
                        continue
                    rel = os.path.relpath(path, folder).replace(os.sep, "/")
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        files[rel] = fh.read()
                except OSError:
                    continue
        contract = skill_os_contract.build(files)
        return skill_os_contract.screen(contract)
    except Exception:  # noqa: BLE001 — a screen must never block an install
        return {}


def install_skill_file(category, name, content, root=None):
    """Install ONE verified `SKILL.md` under `skills/<category>/<name>/`.

    The learning loop can propose a skill as CONTENT (a harness editor writes one
    SKILL.md and the matched run tests exactly those bytes); `install_skill_dir`
    only moves a folder, so that candidate had no way in. This is the same
    write-gate with the same rule — never clobber an existing skill — and it is
    the only writer of a single-file skill. Returns {"ok", "path"} or {"error"}.
    """
    cat = str(category or "").strip().lower()
    nm = str(name or "").strip().lower()
    text = str(content or "")
    if not _NAME_RE.match(cat or "") or "/" in cat or "\\" in cat:
        return {"ok": False, "error": "invalid skill category %r" % category}
    if not _NAME_RE.match(nm or ""):
        return {"ok": False, "error": "invalid skill name %r" % name}
    if not text.strip():
        return {"ok": False, "error": "empty skill content"}
    base = os.path.abspath(root or SKILLS_DIR)
    folder = os.path.join(base, cat, nm)
    if os.path.exists(folder):
        return {"ok": False, "error": "target already exists: %s" % folder}
    try:
        os.makedirs(folder, exist_ok=False)
        with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        return {"ok": False, "error": "write failed: %s" % e}
    list_skills(reload=True)
    return {"ok": True, "path": folder, "os_warnings": _os_screen(folder),
            "content_warnings": content_screen_dir(folder)}


def install_skill_dir(src_dir, dest_dir):
    """Install ONE skill folder under `dest_dir`, never clobbering (single writer).

    Both writers of `skills/created` — automatic promotion (`util.skills_miner`)
    and Matrix graduation (`core.matrix`) — go through this function, so the
    two paths cannot disagree about overwriting. Code that ran in Matrix loses
    its runtime copy only after this returns ok.
    """
    src = os.path.realpath(str(src_dir or ""))
    dest = os.path.abspath(str(dest_dir or ""))
    if not os.path.isdir(src):
        return {"ok": False, "error": "source is not a skill folder: %s" % src_dir}
    if os.path.exists(dest):
        return {"ok": False, "error": "target already exists: %s" % dest}
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(src, dest)
    except OSError as e:
        return {"ok": False, "error": "copy failed: %s" % e}
    list_skills(reload=True)
    return {"ok": True, "path": dest, "os_warnings": _os_screen(dest),
            "content_warnings": content_screen_dir(dest)}


def install_zip(data, name=None, overwrite=False):
    """Extract a skill zip into local_dir()/<name>. Returns {ok,...} or {error}."""
    if not data:
        return {"error": "empty zip body"}
    if len(data) > _max_zip():
        return {"error": "zip too large (max %d bytes)" % _max_zip()}
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return {"error": "not a valid zip archive"}
    with zf:
        infos = zf.infolist()
        if len(infos) > _max_files():
            return {"error": "too many files (max %d)" % _max_files()}
        if sum(i.file_size for i in infos) > _max_unzip():
            return {"error": "uncompressed too large (max %d bytes)" % _max_unzip()}
        for i in infos:
            if (i.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
                return {"error": "zip contains a symlink: %s" % i.filename}
        raw_names = [i.filename.replace("\\", "/").strip("/")
                     for i in infos if i.filename.strip("/")]
        tops = {n.split("/")[0] for n in raw_names}
        strip = None
        if len(tops) == 1:
            only = next(iter(tops))
            if only not in raw_names:  # compare only as a directory prefix
                strip = only
        local = local_dir()
        os.makedirs(local, exist_ok=True)
        stage = tempfile.mkdtemp(prefix=".install-", dir=local)
        try:
            root = os.path.realpath(stage)
            for i in infos:
                parts = [p for p in i.filename.replace("\\", "/").split("/")
                         if p not in ("", ".")]
                if any(p == ".." for p in parts):
                    return {"error": "path traversal in zip: %s" % i.filename}
                if strip and parts and parts[0] == strip:
                    parts = parts[1:]
                if not parts:
                    continue
                dest = os.path.join(stage, *parts)
                real = os.path.realpath(dest)
                if real != root and not real.startswith(root + os.sep):
                    return {"error": "unsafe path in zip: %s" % i.filename}
                if i.is_dir():
                    os.makedirs(dest, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with zf.open(i) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
            if not os.path.isfile(os.path.join(stage, "SKILL.md")):
                return {"error": "SKILL.md not found at skill root"}
            if name is None:
                with open(os.path.join(stage, "SKILL.md"), "r",
                          encoding="utf-8", errors="replace") as f:
                    name = _frontmatter_name(f.read())
            safe = _safe_name(name)
            if not safe:
                return {"error": "invalid skill name: %r" % name}
            target = os.path.join(local, safe)
            if os.path.exists(target):
                if not overwrite:
                    return {"error": "skill '%s' already exists (use overwrite)" % safe}
                shutil.rmtree(target)
            os.replace(stage, target)
            stage = None
            list_skills(reload=True)
            try:  # trust-on-first-install: stamp the new content digest
                _bl = load_digests()
                _dg = skill_digest(os.path.join(target, "SKILL.md"))
                if _dg:
                    _bl[safe] = _dg
                    save_digests(_bl)
            except Exception:  # noqa: BLE001 — stamping never breaks install
                pass
            return {"ok": True, "name": safe, "category": LOCAL_CATEGORY,
                    "path": os.path.relpath(target, REPO),
                    "os_warnings": _os_screen(target),
                    "content_warnings": content_screen_dir(target)}
        finally:
            if stage and os.path.isdir(stage):
                shutil.rmtree(stage, ignore_errors=True)


def is_local(name):
    """True if a user-uploaded skill with this name exists."""
    safe = _safe_name(name)
    return bool(safe) and os.path.isdir(os.path.join(local_dir(), safe))


def remove(name):
    """Remove a LOCAL skill. It never touches system skills."""
    safe = _safe_name(name)
    if not safe:
        return {"error": "invalid name: %r" % name}
    target = os.path.join(local_dir(), safe)
    if not os.path.isdir(target):
        return {"error": "local skill not found: %s" % safe}
    shutil.rmtree(target)
    list_skills(reload=True)
    return {"ok": True, "name": safe}


def get_skill(name):
    """Full SKILL.md content for a skill (matched by directory name).

    SL-6: the match is CASE-INSENSITIVE — the composer writes `/DirStat_Skill`
    from the installed name while `/apply_skill_slash` lowercases the token, and
    an exact comparison made that (and any other mixed-case) skill unreachable
    (`get_skill("dirstat_skill")` was None while the name existed).

    The bundle layout (scripts/references/assets) rides along: the returned
    dict carries the `list_skills()` metadata flags plus a bounded `bundle`
    file list, and the skill folder dir (so a caller runs
    `<skill_dir>/scripts/<tool>` via the absolute path, never by inlining).
    """
    wanted = str(name or "").strip().lower()
    if not wanted:
        return None
    for s in list_skills():
        if str(s["name"]).lower() == wanted:
            p = s.get("abspath") or os.path.join(REPO, s["path"])
            with open(p, "r",
                      encoding="utf-8", errors="replace") as f:
                content = f.read(65536)
            folder = os.path.dirname(p)
            out = {"ok": True, **s, "content": content}
            out.setdefault("metadata", parse_skill_meta(content))
            bundle = skill_bundle(folder)
            out.setdefault("has_scripts", bundle["has_scripts"])
            out.setdefault("has_references", bundle["has_references"])
            out.setdefault("has_assets", bundle["has_assets"])
            out["bundle"] = bundle
            out["skill_dir"] = folder
            return out
    return None


#: HA-2 (lot H): namespace of a skill in the shared usage ledger. The ledger is
#: `memory/attribution.py` (already used for "retrieved vs used" memories).
#: RSI-G-1/G-2 (2026-11-10): the skill ledger used to write the same id as
#: injected AND used on an open, so `uses == helped` always held and "was this
#: skill ever reached?" could not be answered. Two facts now:
#:   * a SEARCH shows the skill (`note_retrieved`) — uses only;
#:   * a READ opens it (`note_opened`) — uses and helped.
SKILL_ATTRIBUTION_PREFIX = "skill:"


def note_retrieved(names):
    """Record that these skills were SHOWN to the model (injected, not used)."""
    ids = [SKILL_ATTRIBUTION_PREFIX + str(n).strip()
           for n in (names or []) if str(n or "").strip()]
    if not ids:
        return False
    try:
        from longrun.memory import attribution
        attribution.note(ids, [])
        return True
    except Exception:  # noqa: BLE001 — a ledger must never break a skill search
        return False


def note_opened(name):
    """Record that a skill was opened; False when it cannot be attributed."""
    nm = str(name or "").strip()
    if not nm:
        return False
    try:
        from longrun.memory import attribution
        mid = SKILL_ATTRIBUTION_PREFIX + nm
        attribution.note([mid], [mid])
        return True
    except Exception:  # noqa: BLE001 — a ledger must never break a skill read
        return False


def discovery(samples=None, limit=5):
    """What the model can actually REACH in the skill library (HA-2, lot H).

    The one thing that decides whether a written procedure is used is its
    description: while a skill is idle, the description is all the model sees.
    This reports, without a model call: which skills were never OPENED and which
    were never even RETRIEVED (the shared attribution ledger keeps the two apart),
    which have no description at all (same criterion as
    `audit_skills`), and — when `samples` (plain-language tasks) are given —
    whether the library surfaces a skill for each, and which, using the SAME
    ranker the tool uses. Library hygiene (duplicates, oversized bodies) stays in
    `audit_skills`; this answers the different question "is it reachable".
    """
    from longrun.memory import attribution
    sk = list_skills()
    opened, retrieved = {}, {}
    for mid, rec in attribution.table(SKILL_ATTRIBUTION_PREFIX).items():
        name = str(mid)[len(SKILL_ATTRIBUTION_PREFIX):]
        rec = rec or {}
        # RSI-G-1/G-2: `uses` is "shown" (search), `helped` is "opened". A
        # legacy row written before the split carries uses == helped, which
        # still reads correctly as an open.
        retrieved[name] = int(rec.get("uses") or 0)
        opened[name] = int(rec.get("helped") or 0)
    probes = []
    for task in (samples or []):
        hits = [h.get("name") for h in search_skills(task, limit=limit)]
        probes.append({"task": task, "hits": hits, "found": bool(hits)})
    return {
        "skills": len(sk),
        "opened": opened,
        "retrieved": retrieved,
        "never_opened": sorted(s["name"] for s in sk
                               if s["name"] and not opened.get(s["name"])),
        "never_retrieved": sorted(s["name"] for s in sk
                                  if s["name"] and not retrieved.get(s["name"])),
        "missing_description": sorted(s["name"] for s in sk
                                      if not (s.get("description") or "").strip()),
        "probes": probes,
    }


def skills_context(max_chars=2200):
    """The skills block injected into the agent system prompt.

    JAG-163 preloaded every installed skill as NAME + one-line description so the
    model knew what it had without a discovery round-trip.

    JAG-497 makes it a POINTER instead of an index: with 175 installed skills the
    enumeration cost ~2.6k chars of EVERY prompt for a list the model mostly
    ignores, and it still could not tell which skill really fit. The block now
    names the categories + the exact tool calls, and the model discovers the ONE
    skill it needs with `search` (ranked over name, description AND the SKILL.md
    body) or `list`. Same information reachable, a fraction of the always-on cost.
    """
    skills = list_skills()
    if not skills:
        return "Skills: none found in %s." % SKILLS_DIR
    # 2026-11-24 (operator): the discovery RECIPE stays; the CATEGORY LIST went —
    # an enumeration is a catalogue that grows and goes stale in the prompt. The
    # PATH is the harness folder (absolute), NEVER the session workspace.
    out = ("## Skills (the harness's own procedures)\n"
           "Skills: %d installed under %s/<category>/<name>/SKILL.md.\n"
           % (len(skills), SKILLS_DIR)
           + 'Before solving a task, SEARCH this library instead of improvising: '
           'call `skills.search` {"query":"<task keywords>"} (or {"action":"search","query":"<task keywords>"}) — a HYBRID rank: keyword score + SEMANTIC '
           "embeddings when the backend is warm (`semantic:true` forces the embedding half, `semantic:false` stays keyword-only), over each skill's "
           "name, description AND full instructions (SKILL.md body); "
           '`skills.list` ({"action":"list"}) only browses names — never read the whole library to find one; `skills.read` {"name":"<name>"} ({"action":"read","name":"<name>"}) '
           "loads ONE skill — then FOLLOW its instructions step by step.")
    if len(out) > max_chars:
        out = out[:max_chars] + \
            '\n…[skills block truncated — still find the rest with {"action":"search","query":"..."}]'
    return out


def _score_floor():
    """The minimum rank a skill must reach to be SURFACED on the user's turn.

    2026-12-12 (operator: *"vedo che non usi da solo le skill che hai"*): the
    per-turn trigger had NO floor, so a weak lexical overlap surfaced whatever
    topped the list. Measured on this library (447 skills, semantic backend COLD):
    a genuine request scores 15-36 ("restart the service and verify it came back"
    -> 22.3; "how do I connect a dgx spark box" -> 36.0), while the pure-noise
    tail sits at 4.9-6.2, and a query with no real skill at all ("Spiegamalo piu
    scematico e concisi i fix") produced SIX hits at 4.9-6.2 naming hotfix,
    large-codebase-review and android-native-dev — the block then spent 3 of the
    prompt's scarce lines on skills that could not apply. A floor of 12 keeps
    every genuine hit observed and drops the whole noise tail.

    Deliberately conservative: a miss here costs one `skills.search` the model can
    still make, while a false positive costs attention on EVERY turn.
    """
    try:
        cfg = registry.load_config() or {}
        return float((cfg.get("skills") or {}).get("trigger_floor", 12.0))
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        return 12.0


def matching_skills_block(message, limit=3, floor=None):
    """The installed skills that MATCH this user message — a per-turn TRIGGER.

    2026-12-11 (operator: *"autonomamente le skill non le usano quando devono"*):
    a pointer that only SAYS "search before improvising" is a suggestion the model
    routinely skips. Modern harnesses SURFACE the relevant skills instead of hoping
    the model searches (Google Harness² — already cited by the trigger-cue audit
    below: "every skill needs a WHEN"). This runs the SAME `search_skills` ranker
    over the CURRENT message and names the top hits with their one-line WHEN, so the
    model sees the match WITHOUT a discovery round-trip.

    It rides the CURRENT user turn (`agent.user_turn_context`), never the system
    prompt: the system prompt + committed transcript stay byte-stable for the
    prefix cache. Only the CORE skills are injected always-on (`mandatory_bodies`,
    `always: true`, up to the skill's `<!-- always-end -->` marker) — a
    `category == "core"` hit is skipped here, never duplicated.
    Returns "" when nothing scores: no noise, no cost.
    """
    try:
        hits = search_skills(message, limit=max(1, int(limit)) + 2) or []
    except Exception:  # noqa: BLE001 — a prompt block must never break a turn
        return ""
    _floor = _score_floor() if floor is None else float(floor)
    # The floor is calibrated on the LEXICAL rank (raw score: 12 separates a
    # genuine 15-36 from the 4.9-6.2 noise tail, see `_score_floor`). The HYBRID
    # path returns a normalized blend (<=1.0), so comparing THAT to the lexical
    # floor silenced EVERY row once the semantic backend was warm — which is the
    # live service, where `memory.warm_async` loads the embedder at boot and
    # `semantic.ready()` is True. A hybrid row is noise only when BOTH floors
    # fail: its lexical score is under the floor AND its cosine is under the
    # semantic gate the search already applies for a semantic-only row.
    try:
        from longrun.memory import semantic as _sem
        _min_cos = float(_sem.min_cos())
    except Exception:  # noqa: BLE001 — a missing gate leaves the lexical floor
        _min_cos = None
    rows = []
    for h in hits:
        if not h.get("name") or not h.get("score") or h.get("category") == "core":
            continue
        _lex = float(h.get("lexical", h.get("score") or 0.0))
        _cos = h.get("semantic")
        _clears = _lex >= _floor or (
            _cos is not None and _min_cos is not None and float(_cos) >= _min_cos)
        if not _clears:
            continue   # clears neither scale's floor: not a real match
        desc = " ".join(str(h.get("description") or h.get("title") or "").split())
        rows.append("- `%s` — %s" % (h["name"], desc[:180]))
        if len(rows) >= limit:
            break
    if not rows:
        return ""
    return ("## Skills matching THIS request — read and FOLLOW the fitting one; if none "
            "applies, say so explicitly (`skills` {\"action\":\"read\",\"name\":\"…\"})\n"
            + "\n".join(rows))


def mandatory_bodies():
    """Compact REFERENCE to the mandatory core skills — never their bodies.

    The `always: true` core skills stay mandatory, but embedding their
    heads every turn cost 10,117 chars (measured 2026-12-29). The prompt
    now carries only name + when/why + the `skills.read` door; the full
    procedure is read on demand from SKILL.md (one home, no drift).
    Only skills/core/ is scanned; a missing skill drops its line.
    """
    _REF = {
        "gitevolve": "`gitevolve` — the ONE git/evolve workflow (status -> create -> test -> commit -> review -> merge): `skills.read` it before any git/evolve work.",
        "autodebug": "`autodebug` — register STRUCTURAL problems in ~/.longrun/autodebug/: `skills.read` it when a tool/harness problem is hit.",
        "report-to-user": "`report-to-user` — verdict first (DONE / NOT DONE), then evidence, then open items: `skills.read` it for every user-facing report.",
    }
    present = set()
    core = os.path.join(SKILLS_DIR, "core")
    try:
        names = sorted(os.listdir(core))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(core, name, "SKILL.md")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        fm = re.match(r"\A---\s*\n(.*?)\n---\s*\n", text, re.S)
        if fm and re.search(r"^always:\s*true\s*$", fm.group(1), re.M):
            present.add(name)
    lines = [_REF[n] for n in ("gitevolve", "autodebug", "report-to-user") if n in present]
    lines += ["`%s` — mandatory core skill: `skills.read` it before use." % n for n in sorted(present) if n not in _REF]
    if not lines:
        return ""
    return ("## Mandatory core skills — read before use, not embedded\n" + "\n".join("- " + ln for ln in lines))


_SKILL_STOP = {
    "the", "and", "for", "with", "you", "are", "not", "this", "that", "error",
    "failed", "unknown", "command", "tool", "run", "get", "set", "use", "using",
    "how", "can", "help", "skill", "skills", "want", "need", "make", "does",
}


def search_skills(query, limit=10, semantic=None):
    """Rank installed skills against `query` — LEXICAL + (when warm) SEMANTIC.

    Progressive discovery (Claude Code / ScaleMCP pattern): the model can find
    the ONE relevant skill without loading the whole library into context.

    JAG-497: the ranking now also reads the SKILL.md BODY (the actual
    instructions), not only name/title/description — that is where a skill really
    says what it does, and it is what lets a content-only query find the skill
    after the always-on index was dropped from the prompt. Weights: name/title 3x,
    description 2x, body 1x.

    2026-11-24: HYBRID. The lexical score above is blended with a cosine over each
    skill's title + description (embeddings), so a query phrased differently from
    the SKILL.md text still finds the skill. The semantic half is used only when
    the embedding backend is ALREADY loaded (the memory index loads it at start):
    a search must never pay the ~9 s model load inside a tool call, so a cold
    process stays purely lexical — same answer shape, just narrower. `semantic`
    forces the choice when a caller knows better.

    Multiword queries need two distinct term matches unless the skill name/title
    matches; a single-word query must match its name, title, or description.
    Returns a list of {name, category, title, description, score[, semantic]}.
    """
    # 042bd2933c1e: the token class was `[a-z]{3,}`, so any query token containing a DIGIT
    # was dropped before the scan — `search("042bd2933c1e")` answered [] while
    # `list_skills()` showed the skill, because a name like `v663-probe-skill` (or
    # any A-id/version fragment) tokenised to nothing. A name is alphanumeric.
    words = set(re.findall(r"[a-z0-9]{3,}", str(query or "").lower())) - _SKILL_STOP
    if not words:
        return []
    # 43d9654c1039: `list_skills()` is what BUILDS `_cache["bodies"]`, and it rebuilds both
    # the list and the bodies when the tree signature changed. Reading the cache
    # first ranked the query against the PREVIOUS body map (or an empty one on a
    # cold cache), so a content-only query missed a skill that had just been added
    # and the same search answered differently depending on the cache state.
    skills = list_skills()
    bodies = _cache.get("bodies") or {}
    # cf2025b11c29: IDF weighting. A word that appears in 40 skills ("test") used to
    # outvote a word that appears in 3 ("battery"), so "how to run the test
    # battery gate" returned browser-testing and log-forensics while the local
    # testing skill never surfaced. A term is now worth log(N/df): the rarer it
    # is in THIS library, the more it says about the skill that has it.
    docs, df = [], dict.fromkeys(words, 0)
    for s in skills:
        strong = (str(s.get("name") or "") + " " + str(s.get("title") or "")).lower()
        weak = str(s.get("description") or "").lower()
        body = bodies.get(s.get("abspath") or "", "")
        present = {w for w in words if w in strong or w in weak or w in body}
        if not present:
            continue
        for w in present:
            df[w] += 1
        docs.append((s, strong, weak, body, present))
    if not docs:
        scored = []
    else:
        idf = {w: math.log((len(docs) + 1.0) / (1.0 + df[w])) + 1.0 for w in words}
        scored = []
        for s, strong, weak, body, present in docs:
            name_hits = present & {w for w in words if w in strong}
            # A multi-word query needs two distinct terms, or a name/title hit; a
            # single word must appear in the name, the title or the description.
            if len(words) == 1:
                if not (name_hits or any(w in weak for w in present)):
                    continue
            elif len(present) < min(2, len(words)) and not name_hits:
                continue
            score = 0.0
            for w in present:
                weight = idf[w]
                if w in strong:
                    score += 3 * weight
                if w in weak:
                    score += 2 * weight
                if w in body:
                    score += 1 * weight
            if score:
                scored.append((round(score, 3), s))
        scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    # ---- hybrid: blend the lexical score with a semantic cosine (warm only) ----
    from longrun.memory import semantic as _sem
    if semantic is None:
        semantic = _sem.ready()
    sem = _sem.scores([("%s %s" % (s.get("title") or "", s.get("description") or "")).strip()
                       for s in skills], query, namespace="skills") if semantic else None
    if sem is not None:
        mx = max((sc for sc, _s in scored), default=0.0) or 1.0
        lex = {s["name"]: sc for sc, s in scored}
        merged = []
        for i, s in enumerate(skills):
            cos = max(0.0, float(sem[i]))
            lexn = lex.get(s["name"], 0.0) / mx
            if not lexn and cos < _sem.min_cos():
                continue
            merged.append((round(0.65 * lexn + 0.35 * cos, 4), round(cos, 4), s))
        merged.sort(key=lambda x: (-x[0], -x[1], x[2]["name"]))
        return [{"name": s["name"], "category": s["category"],
                 "title": s.get("title"), "description": s.get("description"),
                 "score": sc, "semantic": cos,
                 # The RAW lexical score this row had (0.0 = it entered on
                 # semantics alone) — the scale `skills.trigger_floor` gates.
                 # Without it a caller can only see the normalized blend and
                 # would floor the wrong number.
                 "lexical": round(lex.get(s["name"], 0.0), 3)}
                for sc, cos, s in merged[:max(1, int(limit))]]
    out = []
    for score, s in scored[:max(1, int(limit))]:
        out.append({"name": s["name"], "category": s["category"],
                    "title": s.get("title"), "description": s.get("description"),
                    "score": score})
    return out


def _name_tokens(name):
    return {t for t in re.split(r"[^a-z0-9]+", str(name or "").lower()) if t}


def _skill_link_health(root=None):
    """Symlink health of the skill library: (broken, loops), library-relative.

    A broken link is a symlink whose target does not exist. A loop is a
    symlink that cannot be followed without revisiting a directory already
    on the traversal chain (direct ancestor/self, indirect A->B->A, an
    ELOOP cycle, or a jump to an ancestor of the library itself) — following
    it makes `find -L` / recursive globs spin and invent phantom skills at
    growing depths (2027-01-01: one self-referential link inflated a glob
    460 -> 508). Read-only and fail-open: an unreadable tree yields empty
    lists, never an exception. Symlinked category/skill dirs ARE descended
    (that is how this library is laid out: targets live in an external
    store), but descent is depth-bounded, chain-checked, and capped by a
    total scan budget, so a loop can neither hang the scan nor walk the
    whole filesystem. Findings are deduplicated.
    """
    broken, loops = [], []
    base = os.path.abspath(root or SKILLS_DIR)
    if not os.path.isdir(base):
        return broken, loops
    base_real = os.path.realpath(base)
    max_depth = 12
    budget = [20000]
    visited_regular = {base_real}
    # stack entries: (logical dirpath, real dirs on the chain, depth)
    stack = [(base, (base_real,), 0)]
    while stack:
        if budget[0] <= 0:
            break
        dirpath, chain, depth = stack.pop()
        real_dir = chain[-1]
        try:
            entries = sorted(os.listdir(dirpath))
        except OSError:
            continue
        for name in entries:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, base).replace(os.sep, "/")
            if os.path.islink(p):
                try:
                    os.stat(p)
                except OSError as e:
                    # ELOOP: a pure symlink cycle stat cannot resolve.
                    # ENOENT: target missing -> broken. Other errors
                    # (permissions etc.) are not link defects: skip.
                    if e.errno == errno.ELOOP:
                        loops.append(rel)
                    elif e.errno == errno.ENOENT:
                        broken.append(rel)
                    continue
                try:
                    resolved = os.path.realpath(p)
                except OSError:
                    continue
                if (resolved in chain or resolved == os.path.join(real_dir, name)
                        or base_real == resolved
                        or base_real.startswith(resolved.rstrip(os.sep) + os.sep)):
                    loops.append(rel)
                    continue
                if os.path.isdir(p) and depth < max_depth:
                    stack.append((p, chain + (resolved,), depth + 1))
            elif os.path.isdir(p) and depth < max_depth:
                try:
                    rp = os.path.realpath(p)
                except OSError:
                    continue
                if rp in chain or rp in visited_regular:
                    continue
                visited_regular.add(rp)
                stack.append((p, chain + (rp,), depth + 1))
    return sorted(set(broken)), sorted(set(loops))


def audit_skills():
    """Non-destructive health report of the skill library (JAG-203).

    A large library develops duplicates (two skills with the SAME description, or
    near-identical names) which confuse selection and bloat the prompt. This only
    REPORTS — it never deletes. Read-only.
    """
    sk = list_skills()
    dup_desc = {}
    for s in sk:
        d = re.sub(r"\s+", " ", (s.get("description") or "").strip().lower())
        if len(d) >= 40:
            dup_desc.setdefault(d, []).append(s["name"])
    dup_desc = {k: v for k, v in dup_desc.items() if len(v) > 1}
    toks = {s["name"]: _name_tokens(s["name"]) for s in sk}
    names = list(toks)
    near = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = toks[names[i]], toks[names[j]]
            if len(a) < 2 or len(b) < 2:
                continue
            inter = len(a & b)
            union = len(a | b)
            if union and inter >= 2 and (inter / union) >= 0.5:
                near.append(sorted([names[i], names[j]]))
    no_desc = [s["name"] for s in sk if not (s.get("description") or "").strip()]
    oversized = []
    for s in sk:
        try:
            n = os.path.getsize(os.path.join(REPO, s["path"]))
        except OSError:
            continue
        if n > 20000:
            oversized.append({"name": s["name"], "bytes": n})
    # P2 skill trust: content swaps under a kept name (overwrite install,
    # matrix promote, upstream pull). Report-only like everything else here.
    changed = []
    try:
        bl = load_digests()
        if bl:
            changed = verify_skill_digests(bl)["changed"]
    except Exception:  # noqa: BLE001 — audit stays read-only and total
        changed = []
    # Skill content screen (2026-12-01): an installed skill whose OWN text
    # carries an injection/danger signature. Report-only, bounded. The same
    # read also drives the Harness² trigger-cue check (a skill with no WHEN).
    suspicious = []
    no_trigger = []
    for s in sk:
        p = s.get("abspath") or os.path.join(REPO, s["path"])
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        hits = content_screen({"SKILL.md": text})
        if hits:
            suspicious.append({"name": s["name"], "findings": hits})
        if not trigger_cue(text):
            no_trigger.append(s["name"])
    # Link health (2027-01-01): broken symlinks and self-referential loops in
    # the library tree — invisible to the 2-level list_skills() above, fatal
    # to anything that follows links. Report-only, fail-open.
    try:
        broken_links, link_loops = _skill_link_health()
    except Exception:  # noqa: BLE001 — audit stays read-only and total
        broken_links, link_loops = [], []
    return {"count": len(sk), "duplicate_descriptions": dup_desc,
            "near_duplicate_names": near[:20], "missing_description": no_desc,
            "oversized": oversized[:20], "changed": changed,
            "suspicious": suspicious[:20], "no_trigger": no_trigger[:50],
            "broken_links": broken_links, "link_loops": link_loops}
