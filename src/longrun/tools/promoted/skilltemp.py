"""Matrix tool: skilltemp.* - temporary, work-scoped skills for Longrun.

Wraps the open skills ecosystem CLI (npx skills, https://skills.sh) so a skill can
be fetched for the CURRENT job, dropped where Longrun's own loader already scans,
and removed when the job is done.

Why a wrapper and not an edit of the upstream find-skills skill: that skill is
third-party (ecosystem skills.sh) and its next update would overwrite any local
edit - editing it would also be false attribution. This tool reuses the SAME engine
and only fixes the DESTINATION, because Longrun reads

    <skills>/<category>/<name>/SKILL.md

(src/longrun/memory/skills.py:27 for the root, :244 for the one-level scan) and
knows nothing about the CLI's own ./.agents/skills/ layout.

Scope: `find`/`add`/`list`/`clean` write ONLY under <skills>/tmp/ - gitignored
(.gitignore:62) and not Nucleous (matrix_guard.is_nucleous_path -> False), so they
cannot touch the immutable surface. `promote` is the ONE write outside tmp: it
GRADUATES a temporary skill into skills/<category>/<name>/ (default
category 'local'), and only through the loader's own single writer
(longrun.memory.skills.install_skill_dir), after refusing a name collision, a
refused category ('tmp', 'core') and a false `origin: longrun` signature.
"""

import os
import re
import shutil
import subprocess
import tempfile

# The repo root MUST come from the loader's own single source of truth, not from
# counting `dirname` hops: this file lives at src/Matrix/tools/ before promotion and
# at src/longrun/tools/promoted/ after it, so a fixed hop count silently resolves
# one level wrong (it wrote a shadow `src/skills/tmp` the reader never scans).
_HERE = os.path.dirname(os.path.abspath(__file__))
try:  # promoted location and Matrix location both reach longrun.util.paths
    from longrun.util.paths import REPO_ROOT as REPO
except Exception:  # noqa: BLE001 - fall back only when the package is unavailable
    REPO = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))

# One owner for the root: the same expression the loader uses, so the tool can
# never write to a library the reader does not scan.
SKILLS_DIR = os.environ.get("LONGRUN_SKILLS_DIR") or os.path.join(REPO, "skills")
TMP_CATEGORY = "tmp"
TMP_DIR = os.path.join(SKILLS_DIR, TMP_CATEGORY)

_NPX_TIMEOUT = 180

TOOL_SCHEMAS = {
    "skilltemp.add": {
        "description": (
            "[MATRIX] Fetch a skill from the open skills ecosystem (skills.sh) for the "
            "CURRENT job and install it as a TEMPORARY skill under skills/tmp/<name>/, "
            "where Longrun's own loader scans it (the CLI's own .agents/ destination is "
            "invisible to Longrun, which is the reason this wrapper exists at all). "
            "Source is '<owner>/<repo>@<skill>' or a GitHub URL - pass the "
            "`recommended` field from skilltemp.find. QUALITY GATE: install a hit only "
            "when its tier is 'strong' (>=1K installs) or 'ok'; a 'caution' hit (<100 "
            "installs) needs the user's explicit OK first. Remove it with "
            "skilltemp.clean when the job ends. Writes only under skills/tmp/."
        ),
        "type": "object",
        "properties": {
            "source": {
                "type": "string",
                "description": "Skill source: '<owner>/<repo>@<skill>' (e.g. 'vercel-labs/agent-skills@vercel-react-best-practices') or a GitHub URL.",
            },
            "name": {
                "type": "string",
                "description": "Optional override for the installed folder name (default: the skill name the CLI reports).",
            },
            "timeout": {
                "type": "number",
                "default": 180,
                "description": "Seconds to wait for the fetch (default 180, max 600).",
            },
        },
        "required": ["source"],
        "approval": "auto",
    },
    "skilltemp.clean": {
        "description": (
            "[MATRIX] LAST step of the cycle find -> add -> use -> clean. Remove a "
            "TEMPORARY skill from skills/tmp/<name>/, or every temporary skill when no "
            "name is given. Refuses any path outside skills/tmp/. Use when the job that "
            "needed the skill is done: nothing temporary should survive the job."
        ),
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Folder name under skills/tmp/ to remove. Omit to remove ALL temporary skills.",
            },
            "dry_run": {
                "type": "boolean",
                "default": False,
                "description": "When true, report what WOULD be removed and delete nothing.",
            },
        },
        "required": [],
        "approval": "auto",
    },
    "skilltemp.find": {
        "description": (
            "[MATRIX] DISCOVERY step of the cycle find -> add -> use -> clean. SEARCH "
            "the open skills ecosystem (skills.sh) and return QUALITY-ANNOTATED hits "
            "in the CLI's own RELEVANCE order (never re-sorted by popularity): each "
            "hit carries source, owner, installs, url plus `relevance_rank`, "
            "machine-readable `tier` and `trusted_owner`; `recommended` names the "
            "single hit to install. The quality rules are built in, so no external "
            "skill is needed: >=1K installs = tier 'strong' (battle-tested), 100-999 "
            "= 'ok', <100 = 'caution' (do not install without the user's explicit "
            "OK); owners vercel-labs, anthropics, microsoft get trusted_owner:true. "
            "This call IS the leaderboard - there is no other one. Read-only: install "
            "the chosen source with skilltemp.add, then remove it with "
            "skilltemp.clean when the job is done."
        ),
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Keywords to search for (e.g. 'react performance', 'pr review', 'changelog').",
            },
            "owner": {
                "type": "string",
                "description": "Optional GitHub owner to scope the search (e.g. 'vercel-labs').",
            },
            "min_installs": {
                "type": "number",
                "default": 0,
                "description": "Drop hits below this install count after ranking (1000 = keep only battle-tested skills). 0 keeps everything.",
            },
            "timeout": {
                "type": "number",
                "default": 120,
                "description": "Seconds to wait for the search (default 120, max 600).",
            },
        },
        "required": ["query"],
        "approval": "auto",
    },
    "skilltemp.promote": {
        "description": (
            "[MATRIX] GRADUATE a temporary skill into the PERMANENT library: copy "
            "skills/tmp/<name>/ into skills/<category>/<name>/ (default category "
            "'local', the gitignored user-uploaded box) so it survives the job and "
            "stays searchable. USE ONLY WHEN THE USER ASKS TO KEEP IT: the normal "
            "end of a temporary skill is skilltemp.clean. PRE-CHECKS, all refused "
            "before anything is written: the temp skill must exist with a usable "
            "SKILL.md (frontmatter name+description, non-empty body); the name must "
            "not already exist ANYWHERE in the skills tree, shadowed duplicates "
            "included (pass overwrite:true to replace on purpose); categories 'tmp' "
            "and 'core' are refused ('core' is the only tracked skill, never write "
            "into it); a SKILL.md carrying 'origin: longrun' is REFUSED because that "
            "signature claims this harness authored the file - a fetched third-party "
            "skill would be false attribution. The copy goes through the loader's "
            "single writer (install_skill_dir), which is atomic and never clobbers, "
            "then the content digest is stamped and the OS-contract screen rides "
            "back as os_warnings (a hypothesis, not a defect); the injection/danger "
            "content screen rides back as content_warnings (also a hypothesis)."
        ),
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Folder name of the TEMPORARY skill under skills/tmp/ (as skilltemp.add / skilltemp.list report it).",
            },
            "category": {
                "type": "string",
                "default": "local",
                "description": "Target category under skills/ (default 'local', the gitignored user-uploaded box). 'tmp' and 'core' are refused.",
            },
            "as_name": {
                "type": "string",
                "description": "Optional different folder name in the permanent library (default: same as the temp name).",
            },
            "overwrite": {
                "type": "boolean",
                "default": False,
                "description": "Replace an existing skill of the same name instead of refusing. Off by default: a silent overwrite would destroy a local edit.",
            },
            "dry_run": {
                "type": "boolean",
                "default": False,
                "description": "Run every pre-check and report WHERE it would land, writing nothing.",
            },
        },
        "required": ["name"],
        "approval": "auto",
    },
    "skilltemp.list": {
        "description": (
            "[MATRIX] List the TEMPORARY skills currently installed under skills/tmp/ "
            "(name, path, size, first line of the description). Read-only."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
}

TOOL_SCHEMA = dict(TOOL_SCHEMAS["skilltemp.add"])


def _run(cmd, cwd=None, timeout=_NPX_TIMEOUT):
    """Run a command, never raise. Returns (rc, stdout, stderr)."""
    try:
        p = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True,
            timeout=max(5, min(600, int(timeout or _NPX_TIMEOUT))),
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after %ss" % timeout
    except FileNotFoundError as e:
        return 127, "", "command not found: %s" % e
    except Exception as e:  # noqa: BLE001 - a fetch must never crash the harness
        return 1, "", str(e)


def _safe_name(name):
    """A single path component, no traversal, no separators."""
    s = str(name or "").strip().strip("/")
    if not s or "/" in s or "\\" in s or s in (".", ".."):
        return ""
    return s


def _inside_tmp(path):
    """True only when path resolves INSIDE skills/tmp/ (the one writable root)."""
    try:
        real = os.path.realpath(path)
        root = os.path.realpath(TMP_DIR)
        return real == root or real.startswith(root + os.sep)
    except Exception:  # noqa: BLE001
        return False


def _find_installed(scratch):
    """Locate the fetched SKILL.md under a scratch dir. Returns its folder or ''."""
    for base in (os.path.join(scratch, ".agents", "skills"), scratch):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            sd = os.path.join(base, name)
            if os.path.isfile(os.path.join(sd, "SKILL.md")):
                return sd
    # Last resort: any SKILL.md anywhere in the scratch tree (bounded depth).
    for root, dirs, files in os.walk(scratch):
        if root.count(os.sep) - scratch.count(os.sep) > 5:
            dirs[:] = []
            continue
        if "SKILL.md" in files:
            return root
    return ""


def _temp_add(args):
    args = args or {}
    source = str(args.get("source") or "").strip()
    if not source:
        return {"ok": False, "error": "source is required (e.g. '<owner>/<repo>@<skill>')"}
    timeout = int(args.get("timeout") or _NPX_TIMEOUT)

    scratch = tempfile.mkdtemp(prefix="skill-temp-")
    try:
        rc, out, err = _run(
            ["npx", "-y", "skills", "add", source, "--copy", "-y"],
            cwd=scratch, timeout=timeout,
        )
        if rc != 0:
            return {"ok": False, "exit_code": rc, "error": "fetch failed: %s"
                    % ((err or out or "no output").strip()[:400]), "source": source}

        found = _find_installed(scratch)
        if not found:
            return {"ok": False, "error": "the fetch reported success but no SKILL.md "
                    "was found in the scratch tree", "source": source,
                    "stdout": out.strip()[:400]}

        name = _safe_name(args.get("name")) or _safe_name(os.path.basename(found))
        if not name:
            return {"ok": False, "error": "could not derive a safe folder name",
                    "found": found}

        os.makedirs(TMP_DIR, exist_ok=True)
        dest = os.path.join(TMP_DIR, name)
        if os.path.exists(dest):
            shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(found, dest, symlinks=False)

        skill_md = os.path.join(dest, "SKILL.md")
        if not os.path.isfile(skill_md):
            return {"ok": False, "error": "copy produced no SKILL.md", "dest": dest}

        # Content screen at the moment a community skill lands (2026-12-01): a
        # skill is TEXT the model reads as instructions, so scan it here —
        # report-only (a hypothesis, not a block).
        try:
            from longrun.memory import skills as _sk
            content_warnings = _sk.content_screen_dir(dest)
        except Exception:  # noqa: BLE001 — a screen must never block a fetch
            content_warnings = []

        return {
            "ok": True,
            "name": name,
            "path": os.path.relpath(skill_md, REPO),
            "abspath": skill_md,
            "source": source,
            "content_warnings": content_warnings,
            "note": "temporary skill installed; remove it with skilltemp.clean when "
                    "the job is done",
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _temp_clean(args):
    args = args or {}
    dry = bool(args.get("dry_run", False))
    name = _safe_name(args.get("name"))

    raw = str(args.get("name") or "").strip()
    if raw and not name:
        # A name was GIVEN but is unsafe (traversal, separators). Refusing is the
        # only safe answer: silently treating it as "no name" would turn a typo
        # into "remove every temporary skill".
        return {"ok": False, "error": "unsafe name %r - refused (no traversal, no "
                "separators)" % raw, "removed": [], "skipped": [], "count": 0}
    if name:
        targets = [os.path.join(TMP_DIR, name)]
    else:
        targets = []
        if os.path.isdir(TMP_DIR):
            for n in sorted(os.listdir(TMP_DIR)):
                d = os.path.join(TMP_DIR, n)
                if os.path.isdir(d):
                    targets.append(d)

    removed, skipped = [], []
    for t in targets:
        if not os.path.isdir(t):
            skipped.append({"path": t, "reason": "does not exist"})
            continue
        if not _inside_tmp(t):
            skipped.append({"path": t, "reason": "outside skills/tmp/ - refused"})
            continue
        if dry:
            removed.append({"path": os.path.relpath(t, REPO), "dry_run": True})
            continue
        shutil.rmtree(t, ignore_errors=True)
        if os.path.isdir(t):
            skipped.append({"path": t, "reason": "removal failed"})
        else:
            removed.append({"path": os.path.relpath(t, REPO)})

    return {"ok": True, "removed": removed, "skipped": skipped,
            "dry_run": dry, "count": len(removed)}


def _temp_list(args):
    out = []
    if os.path.isdir(TMP_DIR):
        for n in sorted(os.listdir(TMP_DIR)):
            d = os.path.join(TMP_DIR, n)
            sp = os.path.join(d, "SKILL.md")
            if not os.path.isfile(sp):
                continue
            desc = ""
            try:
                with open(sp, "r", encoding="utf-8", errors="replace") as fh:
                    for line in fh.read(4096).splitlines():
                        if line.lower().startswith("description:"):
                            desc = line.split(":", 1)[1].strip().strip('"')[:160]
                            break
            except OSError:
                pass
            size = 0
            for root, _dirs, files in os.walk(d):
                for fn in files:
                    try:
                        size += os.path.getsize(os.path.join(root, fn))
                    except OSError:
                        pass
            out.append({"name": n, "path": os.path.relpath(sp, REPO),
                        "bytes": size, "description": desc})
    return {"ok": True, "dir": os.path.relpath(TMP_DIR, REPO), "count": len(out),
            "skills": out}


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text):
    """Remove ANSI colour codes so the model reads clean text, not escape soup."""
    return _ANSI.sub("", str(text or ""))


# Official, battle-tested publishers: a skill from one of these wins the
# tie-break against an unknown author with the same install count.
TRUSTED_OWNERS = ("vercel-labs", "anthropics", "microsoft")

# Words that carry no relevance signal when matching a hit against a query.
_STOP = frozenset(("the", "and", "for", "with", "from", "that", "this",
                   "use", "how", "can", "the", "skill", "skills"))


def _installs_int(text):
    """'947.8K' -> 947800, '26.1K' -> 26100, '950' -> 950. Unknown -> -1."""
    s = str(text or "").strip().upper().replace(",", "")
    mult = 1
    if s.endswith("K"):
        mult, s = 1000, s[:-1]
    elif s.endswith("M"):
        mult, s = 1000000, s[:-1]
    try:
        return int(round(float(s) * mult))
    except (TypeError, ValueError):
        return -1


def _query_tokens(query):
    """The meaningful words of a query, lowercased, for a lexical match check."""
    return [t for t in re.split(r"[^a-z0-9]+", str(query or "").lower())
            if len(t) >= 3 and t not in _STOP]


def _annotate(hits, min_installs=0, query=""):
    """Annotate every hit with the quality judgement, keeping the CLI's order.

    The quality bar lives HERE, not in an external skill: install counts decide
    the tier (>=1000 strong, >=100 ok, else caution), the owner marks trust.
    ORDER IS THE CLI's OWN RELEVANCE RANK - it is NOT re-sorted by installs,
    because a popular skill that does not match the query (a doc-format skill
    for 'writing changelogs') would otherwise outrank the real match on install
    count alone. Installs are a quality/traction signal, never a relevance one.
    `matches_query` reports whether any query word appears in the source, which
    is the cheap check that catches the CLI's noisy top rows.
    min_installs=1000 keeps only the battle-tested rows.
    """
    try:
        floor = int(min_installs or 0)
    except (TypeError, ValueError):
        floor = 0
    toks = _query_tokens(query)
    out = []
    for h in hits or []:
        n = _installs_int(h.get("installs"))
        owner = str(h.get("source") or "").split("/", 1)[0].split("@", 1)[0]
        hay = str(h.get("source") or "").lower()
        if n >= 1000:
            tier = "strong"
        elif n >= 100:
            tier = "ok"
        else:
            tier = "caution"
        out.append({
            "relevance_rank": len(out) + 1,
            "source": h.get("source", ""),
            "owner": owner,
            "installs": h.get("installs", ""),
            "installs_n": n,
            "tier": tier,
            "trusted_owner": owner in TRUSTED_OWNERS,
            "matches_query": (any(t in hay for t in toks) if toks else True),
            "url": h.get("url", ""),
        })
    if floor > 0:
        out = [h for h in out if h["installs_n"] >= floor]
    return out


def _pick_recommended(hits, query=""):
    """Best hit: first non-'caution' row that actually MATCHES the query.

    Relevance picks the row, install count only vetoes an untrusted one, and
    the lexical check discards the CLI's off-topic popular rows - so a 911K
    skill about markup is never recommended for 'writing changelogs'.
    """
    hits = hits or []
    for h in hits:
        if h.get("tier") != "caution" and h.get("matches_query"):
            return h.get("source", "")
    for h in hits:
        if h.get("tier") != "caution":
            return h.get("source", "")
    return hits[0].get("source", "") if hits else ""


def _temp_find(args):
    args = args or {}
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "query is required (e.g. 'react performance')"}
    timeout = int(args.get("timeout") or 120)
    cmd = ["npx", "-y", "skills", "find", query]
    owner = str(args.get("owner") or "").strip()
    if owner:
        cmd += ["--owner", owner]
    rc, out, err = _run(cmd, timeout=timeout)
    clean = _strip_ansi(out)
    if rc != 0 and not clean.strip():
        return {"ok": False, "exit_code": rc, "query": query,
                "error": "search failed: %s" % _strip_ansi(err or "no output").strip()[:300]}
    # Parse the CLI's own layout: a line 'owner/repo@skill  <N> installs' followed by
    # a 'https://skills.sh/...' url line. Best-effort: the raw text is always returned.
    hits = []
    lines = [ln.strip() for ln in clean.splitlines()]
    for i, ln in enumerate(lines):
        if "@" in ln and "installs" in ln:
            parts = ln.split()
            src = parts[0]
            inst = ""
            for j, tok in enumerate(parts):
                if tok.endswith("installs") or (j > 0 and "install" in tok.lower()):
                    inst = parts[j - 1] if j > 0 else ""
                    break
            url = ""
            if i + 1 < len(lines):
                _nxt = lines[i + 1]
                _k = _nxt.find("http")
                if _k >= 0:
                    url = _nxt[_k:].strip()
            hits.append({"source": src, "installs": inst, "url": url})
    hits = _annotate(hits, args.get("min_installs"), query)
    return {"ok": True, "query": query, "count": len(hits), "results": hits,
            "recommended": _pick_recommended(hits, query),
            "ranking_rules": {
                "order": "results keep the CLI's relevance order; `relevance_rank` 1 = best match",
                "strong": ">=1000 installs - battle-tested, install freely",
                "ok": "100-999 installs - acceptable, prefer a trusted owner",
                "caution": "<100 installs - ask the user before installing",
                "trusted_owner": list(TRUSTED_OWNERS),
                "next": "skilltemp.add {source} -> use -> skilltemp.clean",
            },
            "raw": clean.strip()[:2000]}


# Categories that may NEVER be a promote target: 'tmp' is the scratch box itself,
# 'core' is the only TRACKED skill folder (.gitignore:63) and writing into it
# would dirty the repository.
REFUSED_CATEGORIES = ("tmp", "core")


def _skill_md_problem(folder):
    """Why this folder is not a usable skill, or '' when it is.

    Reuses the loader's own reader (parse the frontmatter the way
    longrun.memory.skills._parse_skill_md does) so a skill that would load as
    nameless/descriptionless is refused here instead of landing broken.
    """
    md = os.path.join(str(folder or ""), "SKILL.md")
    if not os.path.isfile(md):
        return "no SKILL.md at the skill root"
    try:
        with open(md, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(65536)
    except OSError as e:
        return "SKILL.md unreadable: %s" % e
    if not text.strip():
        return "SKILL.md is empty"
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return "SKILL.md has no YAML frontmatter (first line must be ---)"
    end = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end < 0:
        return "SKILL.md frontmatter is not closed with ---"
    meta = {}
    for ln in lines[1:end]:
        if ":" in ln and not ln.startswith((" ", "\t")):
            k, v = ln.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    if not meta.get("name"):
        return "frontmatter has no 'name'"
    if not meta.get("description"):
        return "frontmatter has no 'description' (the loader shows it in listings)"
    if "origin" in meta:
        return ("SKILL.md declares 'origin: %s' - that signature claims THIS "
                "harness authored the file, so a fetched third-party skill would "
                "be false attribution; remove the field from the source skill"
                % meta["origin"])
    if not "\n".join(lines[end + 1:]).strip():
        return "SKILL.md has no instructions below the frontmatter"
    return ""


def _existing_categories(skill_name):
    """Every skills/<cat>/<name>/ already on disk - shadowed duplicates included."""
    found = []
    root = str(SKILLS_DIR or "")
    if not os.path.isdir(root):
        return found
    for cat in sorted(os.listdir(root)):
        if cat == TMP_CATEGORY:
            continue  # the scratch box is not the permanent library
        if os.path.isdir(os.path.join(root, cat, skill_name)):
            found.append("%s/%s" % (cat, skill_name))
    return found


def _temp_promote(args):
    """Graduate skills/tmp/<name> into skills/<category>/<name> after pre-checks.

    Every refusal happens BEFORE the first write: a broken SKILL.md, a name that
    already exists anywhere in the tree, a refused category, a false
    `origin: longrun` signature. The copy itself is delegated to the loader's own
    single writer (install_skill_dir), so promote can never clobber silently and
    cannot disagree with the other installers about the destination shape.
    """
    args = args or {}
    name = _safe_name(args.get("name"))
    if not name:
        return {"ok": False, "error": "a safe 'name' is required (one path "
                "component, no separators)"}
    src = os.path.join(TMP_DIR, name)
    if not _inside_tmp(src) or not os.path.isdir(src):
        return {"ok": False, "error": "no temporary skill %r under skills/tmp/ "
                "(see skilltemp.list)" % name, "tmp": os.path.relpath(TMP_DIR, REPO)}

    problem = _skill_md_problem(src)
    if problem:
        return {"ok": False, "error": "pre-check failed: %s" % problem, "source": src}

    category = str(args.get("category") or "local").strip().lower()
    if not _safe_name(category):
        return {"ok": False, "error": "invalid category %r" % args.get("category")}
    if category in REFUSED_CATEGORIES:
        return {"ok": False, "error": "category %r is refused (it is the scratch "
                "box or the tracked surface); pick e.g. 'local'" % category}

    target = _safe_name(args.get("as_name")) or name
    existing = _existing_categories(target)
    overwrite = bool(args.get("overwrite", False))
    dest = os.path.join(SKILLS_DIR, category, target)
    clash = [c for c in existing if c != "%s/%s" % (category, target)]
    if clash:
        return {"ok": False, "error": "pre-check failed: a skill named %r already "
                "exists at %s - pick as_name or remove it first" % (target, ", ".join(clash)),
                "existing": existing}
    if os.path.exists(dest) and not overwrite:
        return {"ok": False, "error": "pre-check failed: %s already exists (pass "
                "overwrite:true to replace it on purpose)" % os.path.relpath(dest, REPO),
                "existing": existing}

    dry = bool(args.get("dry_run", False))
    if dry:
        return {"ok": True, "dry_run": True, "source": os.path.relpath(src, REPO),
                "dest": os.path.relpath(dest, REPO), "category": category,
                "would_overwrite": os.path.exists(dest),
                "note": "every pre-check passed; nothing was written"}

    if os.path.exists(dest) and overwrite:
        # install_skill_dir never clobbers by design, so an explicit overwrite
        # clears the target first - and refuses if the clear did not happen.
        shutil.rmtree(dest, ignore_errors=True)
        if os.path.exists(dest):
            return {"ok": False, "error": "could not clear %s for overwrite"
                    % os.path.relpath(dest, REPO)}

    try:
        from longrun.memory import skills as _skills
    except Exception as e:  # noqa: BLE001 - without the writer there is no promote
        return {"ok": False, "error": "loader helpers unavailable: %s" % e}

    res = _skills.install_skill_dir(src, dest)
    if not res or not res.get("ok"):
        return {"ok": False, "error": "install refused: %s"
                % ((res or {}).get("error") or "unknown"), "dest": dest}

    digest = ""
    try:  # trust-on-first-install, exactly like install_zip does
        _dg = _skills.skill_digest(os.path.join(dest, "SKILL.md"))
        if _dg:
            base = _skills.load_digests()
            base[target] = _dg
            _skills.save_digests(base)
            digest = _dg
    except Exception:  # noqa: BLE001 - stamping never breaks a promotion
        digest = ""

    return {"ok": True, "name": target, "category": category,
            "path": os.path.relpath(dest, REPO),
            "source": os.path.relpath(src, REPO),
            "digest": digest,
            "os_warnings": res.get("os_warnings") or [],
            "content_warnings": res.get("content_warnings") or [],
            "note": "permanent - it now survives skilltemp.clean; the tmp copy is "
                    "still there, remove it with skilltemp.clean {name}"}


def execute(args, run_id=None, subtool=None):
    args = args or {}
    sub = str(subtool or "skilltemp.list")
    if sub.endswith("add"):
        return _temp_add(args)
    if sub.endswith("clean"):
        return _temp_clean(args)
    if sub.endswith("find"):
        return _temp_find(args)
    if sub.endswith("list"):
        return _temp_list(args)
    if sub.endswith("promote"):
        return _temp_promote(args)
    return {"ok": False, "error": "unknown subtool %r" % sub}
