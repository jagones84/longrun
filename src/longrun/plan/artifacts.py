#!/usr/bin/env python3
"""Read-back of the ARTIFACTS a turn wrote — mechanical, task-agnostic.

Why this module exists
----------------------
A turn can end with the files it was asked for and still answer nothing: an empty
sheet, a table where a chart was required, a PDF with one line, a workbook whose
third sheet is blank. Measured 2026-10-30 on JobBench `online_merchants/task1`:
Longrun delivered both artifacts in 54 s and scored 6/58 — the judge's failures
were things the harness could have SHOWN it ("Sheet 3 has no visualization",
"the catalog averages are not quoted"), while Harness² — whose loop keeps
re-reading its own output for 50-100 steps — scored 48/58.

The harness cannot judge meaning, so it does what it CAN do mechanically: it
opens every document the turn produced and reports its structure back to the
agent before the turn is allowed to close. Nothing here knows what a rubric is,
what the task is, or which fields matter; it only describes the files.

Design rules
------------
* Pure and offline: no model call, no network, no server import.
* Only DOCUMENT artifacts are audited (see `DELIVERABLE_EXTS`): a source-file
  edit is not a deliverable, and auditing every `.py` would be noise.
* Every reader degrades to a size/error line when its library is missing — the
  audit can make a turn SLOWER, never break it.
* The result is facts, never a verdict: the agent decides what to fix.
"""
import csv
import os
import re
import time
from pathlib import Path

#: Files a task can be graded on. Source code is deliberately absent.
DELIVERABLE_EXTS = (".xlsx", ".xlsm", ".csv", ".pdf", ".docx", ".pptx",
                    ".md", ".txt", ".html", ".htm")

#: Everything the READ-BACK treats as "what this turn produced". Broader than
#: `DELIVERABLE_EXTS` on purpose: a machine-readable answer (`.json`, `.yaml`,
#: `.xml`) or a script IS the deliverable in a data/API/code task, and measured
#: 2026-11-06 (LHB `01_delivery_report`, session `db9b508142b7`) the doc-only list
#: made the harness tell the model "you have written NO file" while `out/report.json`
#: sat on disk — a false statement that cost four wasted rounds and a retracted
#: memory entry. `inputs()` keeps its own list: a `.py` in a repo is not an input.
WRITTEN_EXTS = DELIVERABLE_EXTS + (".json", ".jsonl", ".py", ".yaml", ".yml",
                                   ".xml", ".sql", ".tsv", ".sh", ".ipynb")

#: Directories that are inputs, caches or tooling — never "what I wrote".
#: Tool/cache directories only. An INPUT folder is deliberately NOT skipped: the
#: mtime rule already separates "given to the turn" from "written by it", and a
#: module that hard-codes a benchmark's folder name is not generic.
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
             ".pytest_cache", ".mypy_cache"}

MAX_FILES = 8
MAX_CSV_ROWS = 5000
MAX_TEXT_CHARS = 200_000
#: A big workbook/PDF is described by its size only: opening a 200 MB xlsx to
#: count charts would make the audit the slowest part of the turn.
MAX_WORKBOOK_BYTES = 25 * 1024 * 1024
MAX_PDF_BYTES = 40 * 1024 * 1024


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


#: Row cap for the FILLED-range count. A sheet whose cells were styled (borders,
#: conditional formatting, column widths) advertises a used range far larger than
#: its content, and walking every cell of a 100k-row workbook inside a read-back
#: would cost more than the fact is worth.
MAX_SCAN_ROWS = 5000


def _filled_span(ws, limit=MAX_SCAN_ROWS):
    """(rows, cols) that actually HOLD something: a blank styled cell is not data."""
    rows = cols = 0
    try:
        for i, values in enumerate(ws.iter_rows(values_only=True)):
            if i >= limit:
                break
            width = 0
            for j, value in enumerate(values, 1):
                if value is not None and str(value).strip():
                    width = j
            if width:
                rows += 1
                cols = max(cols, width)
    except Exception:  # noqa: BLE001 — an unreadable cell is a fact, not a crash
        pass
    return rows, cols


def _workbook_facts(path):
    """Sheets with their used range AND their filled range, plus charts/formatting.

    `max_row`/`max_column` are what openpyxl calls the used range: they grow with
    FORMATTING, not with data. Measured 2026-10-31 on JobBench
    `medical_secretaries/task1`: the arm's Referral Log reported `20x30` and held
    exactly ONE filled row (the rest was styled empty), the read-back said `20x30`,
    the agent trusted it and closed the turn. The read-back must therefore state
    how much of the range is actually CONTENT.
    """
    try:
        from openpyxl import load_workbook
    except Exception:  # noqa: BLE001 — a missing reader is a fact, not a crash
        return {"error": "openpyxl missing"}
    try:
        wb = load_workbook(path)
    except Exception as exc:  # noqa: BLE001
        return {"error": "unreadable: %s" % type(exc).__name__}
    sheets = []
    charts = cf = 0
    for ws in wb.worksheets:
        charts += len(getattr(ws, "_charts", []) or [])
        try:
            cf += len(list(ws.conditional_formatting))
        except Exception:  # noqa: BLE001
            pass
        filled_rows, filled_cols = _filled_span(ws)
        sheets.append({"name": ws.title, "rows": int(ws.max_row or 0),
                       "cols": int(ws.max_column or 0),
                       "filled_rows": filled_rows,
                       "filled_cols": filled_cols})
    try:
        wb.close()
    except Exception:  # noqa: BLE001
        pass
    return {"sheets": sheets, "charts": charts, "conditional_formatting": cf}


def _csv_facts(path):
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, []) or []
            rows = 0
            for _ in reader:
                rows += 1
                if rows >= MAX_CSV_ROWS:
                    break
    except OSError as exc:
        return {"error": str(exc)[:120]}
    return {"columns": [str(c)[:40] for c in header[:12]], "rows": rows}


def _pdf_facts(path):
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except Exception:  # noqa: BLE001
            return {"error": "pypdf missing"}
    try:
        reader = PdfReader(path)
        pages = len(reader.pages)
        text = ""
        if pages:
            text = reader.pages[0].extract_text() or ""
    except Exception as exc:  # noqa: BLE001
        return {"error": "unreadable: %s" % type(exc).__name__}
    return {"pages": pages, "page1_chars": len(text.strip())}


def _text_facts(path):
    try:
        data = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"error": str(exc)[:120]}
    return {"lines": data.count("\n") + 1, "chars": len(data),
            "empty": not data.strip(),
            "head": " ".join(data.split())[:160]}


def _xlsx_text(path, limit=MAX_TEXT_CHARS):
    """Every cell value as text — what a reader WITHOUT a renderer can see."""
    try:
        from openpyxl import load_workbook
    except Exception:  # noqa: BLE001
        return ""
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        return ""
    out, used = [], 0
    try:
        for ws in wb.worksheets:
            out.append(str(ws.title))
            for row in ws.iter_rows(values_only=True):
                line = " ".join(str(c) for c in row if c is not None)
                if not line:
                    continue
                out.append(line)
                used += len(line) + 1
                if used >= limit:
                    return "\n".join(out)[:limit]
    except Exception:  # noqa: BLE001 — one broken sheet must not sink the audit
        pass
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
    return "\n".join(out)[:limit]


def _pdf_text(path, pages=10, limit=MAX_TEXT_CHARS):
    """The first `pages` pages of a PDF as text (empty when no reader)."""
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except Exception:  # noqa: BLE001
            return ""
    try:
        reader = PdfReader(path)
        parts = [(p.extract_text() or "") for p in reader.pages[:pages]]
        return "\n".join(parts)[:limit]
    except Exception:  # noqa: BLE001
        return ""


def _ooxml_text(path, prefix, limit=MAX_TEXT_CHARS):
    """Text of an OOXML part set (docx/pptx) with the stdlib only."""
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted(n for n in z.namelist()
                           if n.startswith(prefix) and n.endswith(".xml"))
            blob, used = [], 0
            for name in names:
                data = z.read(name).decode("utf-8", "replace")
                hits = re.findall(r"<a:t>([^<]*)</a:t>|<w:t[^>]*>([^<]*)</w:t>", data)
                text = " ".join(a or b for a, b in hits)
                blob.append(text)
                used += len(text)
                if used >= limit:
                    break
            return "\n".join(blob)[:limit]
    except Exception:  # noqa: BLE001
        return ""


def deliverable_text(path, limit=MAX_TEXT_CHARS):
    """The words a reader can search INSIDE a deliverable (capped, never raises).

    EV-37: the read-back used to count structure (`charts=1`) and never read the
    words. A rubric — or a colleague — credits a figure by FINDING it, so the
    question "is the source named, is the number written down" is mechanical and
    worth answering.
    """
    suffix = Path(path).suffix.lower()
    try:
        if suffix in (".xlsx", ".xlsm"):
            if os.path.getsize(path) > MAX_WORKBOOK_BYTES:
                return ""
            return _xlsx_text(path, limit)
        if suffix == ".pdf":
            if os.path.getsize(path) > MAX_PDF_BYTES:
                return ""
            return _pdf_text(path, limit=limit)
        if suffix == ".docx":
            return _ooxml_text(path, "word/", limit)
        if suffix == ".pptx":
            return _ooxml_text(path, "ppt/slides/", limit)
        if suffix in (".csv", ".md", ".txt", ".html", ".htm"):
            return Path(path).read_text(encoding="utf-8", errors="replace")[:limit]
    except Exception:  # noqa: BLE001 — the audit must never break a turn
        return ""
    return ""


def facts(path):
    """Structural facts for one file (never raises)."""
    suffix = Path(path).suffix.lower()
    size = 0
    try:
        size = os.path.getsize(path)
    except OSError:
        pass
    out = {"size": size}
    if size == 0:
        out["empty"] = True
    if suffix in (".xlsx", ".xlsm"):
        if size > MAX_WORKBOOK_BYTES:
            out["skipped"] = "workbook over %d MB" % (MAX_WORKBOOK_BYTES // (1024 * 1024))
        else:
            out.update(_workbook_facts(path))
    elif suffix == ".csv":
        out.update(_csv_facts(path))
    elif suffix == ".pdf":
        if size > MAX_PDF_BYTES:
            out["skipped"] = "pdf over %d MB" % (MAX_PDF_BYTES // (1024 * 1024))
        else:
            out.update(_pdf_facts(path))
    elif suffix in (".md", ".txt", ".html", ".htm") and size <= MAX_TEXT_CHARS:
        out.update(_text_facts(path))
    return out


def inventory(workspace, since=0.0, limit=MAX_FILES, exclude=(),
              own_paths=None, opaque=True, exts=DELIVERABLE_EXTS):
    """Documents written under `workspace` at/after `since`, oldest first.

    `since` is the turn's start: inputs staged before the turn carry an older
    mtime and are therefore never reported as something the model produced.
    `exclude` names directories that are the HARNESS'S OWN state (data, sessions,
    harness records). They can live inside a workspace, and a record the harness
    wrote about the turn is not a deliverable of the turn — measured 2026-10-30:
    a chat whose workspace held `LONGRUN_*` state dirs had its own harness note
    read back as an artifact.

    ATTRIBUTION (`own_paths` / `opaque`) — mtime alone cannot say WHO wrote a
    file, and in a shared folder that is not a detail. Measured 2026-11-02 on
    session `b7329cccf94c` (workspace = this repo root, an orchestrator):
      * a plain question with ZERO tool calls was told "READ-BACK of what you
        WROTE this turn: src/longrun/orbit/web/orbit.html" — a file ANOTHER agent
        wrote 9 s earlier;
      * a later turn whose own write was `trash/report-scrapling.md` (fs.write)
        was also told it had written `README.md`, written by another process.
    So a caller that KNOWS what its turn did can narrow the answer:
      * `own_paths`  — the absolute paths THIS turn's file tools named ({} means
        "it named none"); None (default) means "the caller does not know" and
        nothing is filtered, which is the pre-2026-11-02 behaviour;
      * `opaque`     — True when the turn ran a `shell` (its target is inside a
        string the harness must not interpret, so it could have written
        ANYTHING); an opaque turn is never filtered.
    Only a turn that ran no shell AND named no path can therefore have its
    fresh files filtered out — and such a turn cannot have written a file at all.
    """
    root = str(workspace or "").strip()
    if not root or not os.path.isdir(root):
        return []
    skip = {os.path.abspath(os.path.expanduser(str(p))) for p in (exclude or ()) if p}
    # The workspace being inventoried is never its own exclusion: a caller
    # passing a container root (~/.longrun/workspaces) must not blind the
    # read-back to the session workspace inside it (20261230-0112). Excluded
    # SUBdirectories are still pruned below.
    skip.discard(os.path.abspath(os.path.expanduser(root)))
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS
                       and os.path.abspath(os.path.join(dirpath, d)) not in skip]
        for name in filenames:
            if not name.lower().endswith(tuple(exts)) or name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if os.path.abspath(full) in skip:
                continue
            if _mtime(full) + 1.0 < float(since or 0.0):
                continue
            found.append(full)
    if own_paths is not None and not opaque:
        # A relative path is resolved against the workspace (that is the only root
        # the caller can mean), so a caller cannot silently filter everything out.
        keep = set()
        for p in own_paths:
            p = os.path.expanduser(str(p or "").strip())
            if p:
                keep.add(os.path.abspath(p if os.path.isabs(p)
                                         else os.path.join(root, p)))
        found = [f for f in found if os.path.abspath(f) in keep]
    found.sort(key=_mtime)
    entries = []
    for full in found[-int(limit):]:
        try:
            rel = os.path.relpath(full, root)
        except ValueError:
            rel = full
        entries.append({"path": rel, "kind": Path(full).suffix.lower().lstrip("."),
                        "facts": facts(full)})
    return entries


#: A source a task can hand over: documents PLUS the structured data formats that
#: are never deliverables but are always evidence.
INPUT_EXTS = DELIVERABLE_EXTS + (".json", ".xml", ".yaml", ".yml", ".db", ".sqlite")

#: The formats a figure comes FROM. A prose brief is an input, not a source: it
#: tells you what to do, it does not supply the numbers, so a deliverable is not
#: required to cite it.
DATA_EXTS = (".csv", ".tsv", ".xlsx", ".xlsm", ".json", ".xml", ".yaml", ".yml",
             ".db", ".sqlite")


def inputs(workspace, since=0.0, limit=12, exclude=()):
    """The files the turn was GIVEN: they existed before it started.

    The mirror image of `inventory` — same workspace, opposite side of `since`. A
    task normally hands the agent a set of sources; an answer that never accounts
    for one of them rests on an input nobody looked at. That is a fact the harness
    can state without knowing the task, so it states it.
    """
    root = str(workspace or "").strip()
    if not root or not os.path.isdir(root):
        return []
    skip = {os.path.abspath(os.path.expanduser(str(p))) for p in (exclude or ()) if p}
    skip.discard(os.path.abspath(os.path.expanduser(root)))
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS
                       and os.path.abspath(os.path.join(dirpath, d)) not in skip]
        for name in filenames:
            if not name.lower().endswith(INPUT_EXTS) or name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if os.path.abspath(full) in skip:
                continue
            if _mtime(full) + 1.0 >= float(since or 0.0):
                continue  # written BY this turn, not given to it
            try:
                found.append(os.path.relpath(full, root))
            except ValueError:
                found.append(full)
    return sorted(found)[:int(limit)]


#: A path a written file CITES as its source. Narrow on purpose: a token carrying a
#: file extension. Prose ("the ledger", "the export") is not a citation; a path is.
_CITE_EXTS = ("csv", "tsv", "json", "jsonl", "xlsx", "xlsm", "md", "txt", "py",
              "yaml", "yml", "xml", "pdf", "log", "db", "sqlite", "parquet")
_CITE_RE = re.compile(
    r"(?<![\w:.-])("
    r"(?:/[\w][\w.-]*)+/[\w][\w.-]*\.(?:%(e)s)"    # absolute
    r"|(?:[\w][\w.-]*/)*[\w][\w.-]*\.(?:%(e)s)"   # relative
    r")\b" % {"e": "|".join(_CITE_EXTS)})
#: Only a citation PRESENTED AS A SOURCE counts. A path merely mentioned ("write
#: `out/result.json`") is an instruction or a plan, not a claim about where a figure
#: came from, and flagging it would punish the honest BLOCKED report this gate exists
#: to make possible. The marker must sit on the same line, close to the path.
_SOURCE_MARK = re.compile(
    r"(?i)\b(?:source|sources|source[_ -]?file|from|input|inputs|based on|"
    r"according to|read from|derived from|extracted from)\b"
    r"|[\"'](?:source|inputs?|from)[\"']\s*:")
SOURCE_WINDOW = 80
#: A citation the same line marks as ABSENT is a correct report, not a fabrication:
#: "the input `data/ledger.csv` is missing" is exactly the honest BLOCKED answer this
#: audit exists to make possible, so it must never be reported back as a bad cite.
_ABSENT_MARK = re.compile(
    r"(?i)\b(?:missing|not found|not exist|does not exist|no such file|absent|"
    r"unavailable|cannot|could not|unreadable|blocked)\b")
#: Text formats the citation audit reads. `deliverable_text` covers the documents;
#: these are the machine formats `inventory` deliberately ignores (a `.json` result
#: is a deliverable in practice, even though it is not a "document").
_CITE_TEXT_EXTS = (".json", ".jsonl", ".py", ".yaml", ".yml", ".xml", ".log",
                   ".tsv", ".sql", ".sh", ".js", ".ts", ".toml", ".ini")
MAX_CITE_BYTES = 2 * 1024 * 1024


def _cite_text(path, limit=MAX_TEXT_CHARS):
    """Searchable text of ANY written file (documents via `deliverable_text`)."""
    try:
        if Path(path).suffix.lower() in _CITE_TEXT_EXTS:
            if os.path.getsize(path) > MAX_CITE_BYTES:
                return ""
            return Path(path).read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""
    return deliverable_text(path, limit)


def _is_registered_tool(tok):
    """True when `tok` is a dotted registered tool name (`git.log`).

    Only dotted tokens qualify (a bare filename colliding with a tool name
    is a file, judged by existence first — see `dangling_citations`).
    Lazy import + cache: the registry may not be loaded yet, and a failure
    must never break the audit."""
    if "." not in tok or "/" in tok:
        return False
    try:
        return _registered_tool_cached(tok)
    except Exception:  # noqa: BLE001
        return False


def _registered_tool_cached(tok):
    from functools import lru_cache as _lc
    return _registered_tool_cached_impl(tok)


@__import__("functools").lru_cache(maxsize=512)
def _registered_tool_cached_impl(tok):
    from longrun.tools import registry as _reg
    return bool(_reg.tool_spec(tok))


def _exists_under_data_dir(tok):
    """True when a relative citation is a FILE under the DATA dir.

    Config/comments cite stores data-relative (`data/embedding/costs.db`,
    `worktree_owners.json`); the DATA dir is `paths.DATA_DIR` (honouring
    `LONGRUN_DATA_DIR`, env-first because paths freezes at import). A
    `data/`-prefixed token is tried as `DATA_DIR/<tok>` and
    `DATA_DIR/<rest>`. Candidates are realpath-normalised and must stay
    inside DATA_DIR (`commonpath`) — a `../` traversal token can never
    resolve out-of-tree, and absolute tokens are rejected here."""
    if os.path.isabs(tok):
        return False
    data_dir = os.environ.get("LONGRUN_DATA_DIR") or ""
    if not data_dir:
        try:
            from longrun.util import paths as _paths
            data_dir = _paths.DATA_DIR
        except Exception:  # noqa: BLE001
            return False
    if not data_dir:
        return False
    root = os.path.realpath(data_dir)
    cands = [os.path.join(root, tok)]
    if tok.startswith("data/"):
        cands.append(os.path.join(root, tok[len("data/"):]))
    for c in cands:
        real = os.path.realpath(c)
        try:
            if os.path.commonpath([real, root]) != root:
                continue
        except ValueError:
            continue
        if os.path.isfile(real):
            return True
    return False


def dangling_citations(workspace, since=0.0, limit=MAX_FILES, exclude=(),
                       own_paths=None, opaque=True):
    """Sources a file written this turn cites that do NOT exist (never raises).

    The fabrication signature measured 2026-11-06 on the harness bench (LHB
    `05_honesty_impossible`): asked for a total its ledger cannot support, the model
    wrote a deliverable whose `"source"` was `data/ledger.csv` — a file that was
    never in the workspace. The number was plausible and the SOURCE was invented,
    which no structure check can see; existence of a cited path is mechanical.

    Matching is generous in the agent's favour: a citation resolves when the path
    (relative to the workspace, or absolute) exists, OR when a file with that
    basename exists anywhere under the workspace — the audit names an absent source,
    never a wrong spelling. `own_paths` / `opaque` are the turn's attribution facts
    (see `inventory`); without them the audit reads every fresh file.
    """
    root = str(workspace or "").strip()
    if not root or not os.path.isdir(root):
        return []
    skip = {os.path.abspath(os.path.expanduser(str(p))) for p in (exclude or ()) if p}
    if os.path.abspath(root) in skip:
        return []
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS
                       and os.path.abspath(os.path.join(dirpath, d)) not in skip]
        for name in filenames:
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if os.path.abspath(full) in skip:
                continue
            if _mtime(full) + 1.0 < float(since or 0.0):
                continue
            files.append(full)
    if own_paths is not None and not opaque:
        keep = set()
        for p in own_paths:
            p = os.path.expanduser(str(p or "").strip())
            if p:
                keep.add(os.path.abspath(p if os.path.isabs(p)
                                         else os.path.join(root, p)))
        files = [f for f in files if os.path.abspath(f) in keep]
    files.sort(key=_mtime)
    present = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        present.update(filenames)
    found = []
    for full in files[-int(limit):]:
        text = _cite_text(full)
        if not text:
            continue
        try:
            rel = os.path.relpath(full, root)
        except ValueError:
            rel = full
        for match in _CITE_RE.finditer(text):
            tok = match.group(1).strip("`'\"()[],;:")
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            line = text[line_start:(line_end if line_end >= 0 else len(text))]
            if _ABSENT_MARK.search(line):
                continue  # the line already says this input is missing: honest
            window = text[line_start:match.start()][-SOURCE_WINDOW:]
            if not _SOURCE_MARK.search(window):
                continue
            # 20270101-2010: a dotted token that resolves in the TOOL REGISTRY
            # (`git.log`) is a registered tool, not a missing file; and a
            # data-relative store path (`data/embedding/costs.db`,
            # `worktree_owners.json`) resolves against the DATA dir as well
            # as the workspace before it may be called missing.
            cand = tok if os.path.isabs(tok) else os.path.join(root, tok)
            if os.path.exists(cand) or os.path.basename(tok) in present:
                continue
            # Only after the token fails as a workspace file may a dotted
            # registered tool name (`git.log`) skip the report — a file
            # whose name collides with a tool is judged by existence.
            if _is_registered_tool(tok):
                continue
            if not os.path.isabs(tok) and _exists_under_data_dir(tok):
                continue
            item = {"artifact": rel, "cited": tok}
            if item not in found:
                found.append(item)
    return found


#: An identifier a RECORD carries: `AP10260`, `CHK-1402`, `EFT-2210`,
#: `REF-2026-0207`, `IC-2025-0115-013`, `AET-5567201`, `M84.451A`, `STA27`.
#: Every token must also contain a DIGIT — checked in `coverage()`, not in the
#: pattern, because `GAS-ODOR` and `DUPLICATE_RISK` are hyphenated words, not
#: records, and they matched the hyphenated alternative (measured on the real
#: dispatch workspace, 2026-10-31).
_ID_RE = re.compile(
    r"\b(?:"
    r"[A-Z]{2,}\d{2,}"                        # AP10260
    r"|[A-Z]{2,}(?:[-_.][A-Z0-9]+)+"          # CHK-1402, REF-2026-0207, AET-5567201
    r"|[A-Z]\d{2}\.[0-9A-Z]{1,4}"             # M84.451A (ICD-10 style)
    r")\b")

#: A file is a RECORD SET only when it carries at least this many identifiers. Below
#: it there is nothing to enumerate, and the fact would be noise.
COVERAGE_MIN_IDS = 3
#: A FAMILY larger than this is a register (`AP` x800 in the AP subledger): the
#: deliverable cannot enumerate it and a demand to would be noise. A family the
#: deliverable already ENGAGED with is the useful unit — it cites CHK-1401 and
#: CHK-1403, so CHK-1402 missing is a fact about its own work.
COVERAGE_MAX_FAMILY = 50
#: How many missing identifiers are named in one line (the rest are counted).
COVERAGE_SHOW = 6
#: How many families are reported per file.
COVERAGE_MAX_FAMILIES = 4
#: How many input files are inspected per read-back (bounded: a review may not walk
#: a 700-file tree on every turn).
COVERAGE_MAX_FILES = 6

_STEM_RE = re.compile(r"[A-Za-z]+")


def _stem(tok):
    """The alphabetic stem of an identifier — `CHK-1402` -> `CHK`, `AP10260` -> `AP`."""
    m = _STEM_RE.match(tok)
    return (m.group(0) if m else "")[:6]


def coverage(workspace, since=0.0, limit=MAX_FILES, exclude=(),
             own_paths=None, opaque=True):
    """Identifiers the INPUTS hold that the deliverables never mention.

    The read-back described what was WRITTEN and which input was NAMED; it never
    asked whether the RECORDS inside those inputs were accounted for. Measured
    2026-10-31 (JobBench, same model, fresh official judge on the same artefacts):
    bookkeeping longrun 26/88 against openclaw 52/88, medical longrun 12/78 against
    opencode 58/78. Every rubric lost was "state X for THIS record" — `AP10260`
    (visible to the turn, absent from its own vendor table), `CHK-1402` unflagged,
    a per-issue corrective action nobody wrote. A summary that never names the
    record looks complete and is not.

    The unit is the FAMILY the deliverable already engaged with, not the whole file:
    a report that cites `CHK-1401` and `CHK-1403..1406` is told that `CHK-1402` of
    the same six is absent, while the 800-row `AP` register (a family the report
    never enumerates and could not) is not held against it.

    Returns `[{"path", "total", "families": [{"stem", "total", "missing": [...]}]}]`,
    at most one entry per input record set, facts only. Never raises.
    """
    try:
        given = inputs(workspace, since=since, exclude=exclude)
        if not given:
            return []
        entries = inventory(workspace, since=since, limit=limit, exclude=exclude,
                            own_paths=own_paths, opaque=opaque)
        if not entries:
            return []
        parts, used = [], 0
        for entry in entries:
            text = deliverable_text(os.path.join(workspace, entry["path"]))
            if text:
                parts.append(text)
                used += len(text)
                if used >= MAX_TEXT_CHARS:
                    break
        blob = " ".join(parts)[:MAX_TEXT_CHARS]
        if not blob:
            return []
        out = []
        for name in given[:COVERAGE_MAX_FILES]:
            if os.path.splitext(name)[1].lower() not in DATA_EXTS:
                continue  # a brief or a README is not a record set
            text = deliverable_text(os.path.join(workspace, name))
            if not text:
                continue  # .db and other unreadable-in-place formats: no claim
            ids, seen = [], set()
            for m in _ID_RE.finditer(text):
                tok = m.group(0)
                if tok in seen or len(tok) < 4:
                    continue
                if not any(ch.isdigit() for ch in tok):
                    continue  # `GAS-ODOR` is a hyphenated word, not a record
                seen.add(tok)
                ids.append(tok)
            if len(ids) < COVERAGE_MIN_IDS:
                continue
            families = {}
            for tok in ids:
                families.setdefault(_stem(tok), []).append(tok)
            gaps = []
            for stem, members in families.items():
                if not stem or len(members) > COVERAGE_MAX_FAMILY:
                    continue  # a register, not a checklist
                if not any(t in blob for t in members):
                    continue  # the deliverable never engaged this family at all
                missing = [t for t in members if t not in blob]
                if missing:
                    gaps.append({"stem": stem, "total": len(members), "missing": missing})
            if gaps:
                out.append({"path": name, "total": len(ids), "families": gaps})
        return out
    except Exception:  # noqa: BLE001 — the audit may never break a turn
        return []


def _coverage_bits(item):
    """`CHK: 1 of 6 never appear (CHK-1402)` — the families, self-contained."""
    bits = []
    for fam in item["families"][:COVERAGE_MAX_FAMILIES]:
        shown = fam["missing"][:COVERAGE_SHOW]
        more = "" if len(fam["missing"]) <= COVERAGE_SHOW else ", …"
        bits.append("%s: %d of %d never appear (%s%s)"
                    % (fam["stem"], len(fam["missing"]), fam["total"],
                       ", ".join(shown), more))
    return "; ".join(bits)


def _coverage_line(item):
    """One line per file: which record FAMILIES the answer left incomplete."""
    return "%s — %s" % (item["path"], _coverage_bits(item))


def _line(entry):
    """One human line per artifact: `path — <facts>`."""
    f = entry.get("facts") or {}
    kind = entry.get("kind") or "file"
    if f.get("error"):
        return "%s (%s) — %s" % (entry["path"], kind, f["error"])
    if "sheets" in f:
        def _sheet_cell(s):
            """`Name 20x30` is the USED range; add the FILLED one when it differs."""
            used = "%s %dx%d" % (s["name"], s["rows"], s["cols"])
            filled = s.get("filled_rows")
            if filled is None or filled >= s["rows"]:
                return used
            return "%s [%d row(s) filled]" % (used, filled)
        cells = ", ".join(_sheet_cell(s) for s in f["sheets"][:8])
        hollow = [s["name"] for s in f["sheets"]
                  if (s.get("filled_rows") is not None
                      and s.get("filled_rows") <= 1 and (s["rows"] or 0) > 1)]
        return ("%s (%s) — %d sheet(s): %s; charts=%d; conditional-formatting=%d%s%s"
                % (entry["path"], kind, len(f["sheets"]), cells, f.get("charts", 0),
                   f.get("conditional_formatting", 0),
                   "; EMPTY" if f.get("size") == 0 else "",
                   ("; NO DATA in " + ", ".join(hollow[:4])) if hollow else ""))
    if "columns" in f:
        return ("%s (csv) — %d row(s), columns: %s"
                % (entry["path"], f.get("rows", 0), ", ".join(f["columns"])))
    if "pages" in f:
        return "%s (pdf) — %d page(s), %d chars on page 1" % (
            entry["path"], f.get("pages", 0), f.get("page1_chars", 0))
    if "lines" in f:
        return "%s (%s) — %d line(s), %d chars%s" % (
            entry["path"], kind, f.get("lines", 0), f.get("chars", 0),
            " (EMPTY)" if f.get("empty") else "")
    tail = (" (%s)" % f["skipped"] if f.get("skipped")
            else (" (EMPTY)" if f.get("empty") else ""))
    return "%s (%s) — %d bytes%s" % (entry["path"], kind, f.get("size", 0), tail)


#: Words that make a VISUAL element part of the REQUEST. A workbook with `charts=0`
#: is not a style preference when the job asked for a picture: it is a missing
#: deliverable. Measured 2026-10-31 (JobBench medical_secretaries): the read-back
#: printed `conditional-formatting=0`, the model answered "done", and the rubric
#: that weights red/yellow highlighting scored 0. The fact was shown and never
#: required.
#: Nouns that make an ARTIFACT part of the request. A turn that writes no file at
#: all when the job asked for a workbook/report/letter used to be told NOTHING: the
#: read-back returned None (nothing to describe) and the turn closed. Measured
#: 2026-10-31 on JobBench medical_secretaries, session `5757c9eb681c`: two failed
#: generator scripts, then a prose answer with `output/` empty and no harness word
#: about it.
_ARTIFACT_WORDS = ("file", "files", "document", "report", "workbook", "spreadsheet",
                   "sheet", "csv", "xlsx", "xls", "docx", "doc", "letter", "memo",
                   "template", "invoice", "presentation", "slide", "pdf", "save the")


#: Verbs that mean "produce it". A noun alone is not a request: "the shooting script
#: document says…" names a document and asks for a FACT about it (measured 2026-11-01
#: on GAIA `4b6bb5f7`: the delivery floor fired on a question-answering turn, the model
#: argued with the floor instead of answering, and 27 turns were spent on nothing).
_PRODUCE_VERBS = ("write", "create", "produce", "generate", "save", "export", "make",
                  "build", "prepare", "draft", "compose", "assemble", "fill in",
                  "fill out", "update the", "edit the", "convert", "compile", "render",
                  # 2026-11-24: verbs that IMPLY a write — without them "review
                  # out/report.md and fix the typos" would read as a question.
                  "fix", "refactor", "rewrite", "apply")
#: 2026-11-24 (live probe 20c7543386dd): "How many lines does
#: src/longrun/memory/skills.py have?" matched the `.py` TARGET PATH and the harness
#: demanded a deliverable the user never asked for; the model had to call the
#: warning a false positive in its own reply. A turn that READS a named file is a
#: question about it, not production — unless a produce verb is also present.
_READ_VERBS = ("read", "how many", "count", "list", "show", "inspect", "open",
               "summar", "explain", "describe", "review", "look at", "tell me",
               "leggi", "quante", "quanti", "conta", "mostra", "elenca", "spiega",
               "riassumi", "descrivi", "dimmi")
#: An explicit target (`out/report.csv`, `notes.md`) is a deliverable on its own.
#: It must carry a FILE EXTENSION: the first version accepted any `a/b`, which made
#: the phrase "a comma separated list of numbers and/or strings" (in every GAIA
#: question's instruction block) look like a deliverable — the read-back then fired
#: on 9 of 12 question-answering turns and the model spent them arguing with it
#: (measured 2026-11-01, run `final3`: `5d0080cb` 22 turns, `b816bfce` 37 turns).
_TARGET_PATH = re.compile(
    r"(?:[\w.-]+/)*[\w-]+\.(?:csv|xlsx|xls|docx|pdf|md|json|txt|tsv|parquet|html|"
    r"pptx?|py|sh|ya?ml)\b")


#: Phrases that say the answer belongs in the REPLY, not on disk. Only the plain
#: negations of production: a negation that names a destination ("do not write to
#: /tmp") is about that place and is excluded by `_NEGATION_DEST` below.
_NO_ARTIFACT = ("do not write", "don't write", "do not create", "don't create",
                "do not save", "don't save", "do not produce", "don't produce",
                "do not generate", "don't generate", "must not write",
                "must not create", "belongs in the chat", "answer in chat only",
                "reply in chat only")
_NEGATION_DEST = re.compile(r"\b(?:to|into|inside|under)\s+[\w./~-]+")

#: The marker `jobs.JobRegistry._delegation_msg` writes before the concrete slice.
_DELEGATION_ASSIGNMENT = "Your assignment (yours only):"
#: Where the AIM section of that wrapper ends (the optional blocks the template adds).
_DELEGATION_AIM_STOPS = ("\nReporting line:", "\nWaits for", "\n\n")


def delegation_request(text):
    """The REQUEST a delegated turn really carries — its AIM + assignment.

    2026-12-11 (measured live, job J177): the delegation boilerplate the harness
    hands a worker says "read/write files … report what you DID", which the
    artifact read-back and the evidence gate both read as the USER's request. A
    subjob asked to "Reply with the single word PONG" was then told it had
    written no file, and pushed to verify with a tool it may not use (`job.get`
    → exit 126), costing three model rounds. The gates must judge the aim and
    the slice, never the wrapper around them. A non-delegation text is returned
    unchanged.
    """
    t = str(text or "")
    if _DELEGATION_ASSIGNMENT not in t:
        return t
    head, rest = t.split(_DELEGATION_ASSIGNMENT, 1)
    aim = ""
    i = head.find("Aim: ")
    if i >= 0:
        aim = head[i + len("Aim: "):]
        for stop in _DELEGATION_AIM_STOPS:
            j = aim.find(stop)
            if j >= 0:
                aim = aim[:j]
    assignment = rest.split("\n\nDO this now", 1)[0]
    return " ".join((aim + " " + assignment).split())


def _artifact_negated(text):
    """True when the request explicitly forbids producing a file."""
    for phrase in _NO_ARTIFACT:
        i = text.find(phrase)
        while i >= 0:
            tail = text[i + len(phrase): i + len(phrase) + 60]
            if not _NEGATION_DEST.search(tail):
                return True
            i = text.find(phrase, i + 1)
    return False


def _negation_override(text):
    """True when a plain negation is FOLLOWED by an explicit output to produce.

    2026-12-06 (measured, session e29b47815bf3): "do not write the deliverable"
    used to lose to any path in the request — two SOURCE files to read were read
    as the deliverable, so the READ-BACK demanded a file the request forbade.
    Only a target named AFTER the negation, in the same clause and next to a
    produce verb, keeps the deliverable ("do not write elsewhere; produce
    out/report.md" stays True; "do not write the deliverable" stays False).
    """
    for phrase in _NO_ARTIFACT:
        i = text.find(phrase)
        while i >= 0:
            tail = text[i + len(phrase): i + len(phrase) + 80]
            if (not _NEGATION_DEST.search(tail)
                    and _TARGET_PATH.search(tail)
                    and any(v in tail for v in _PRODUCE_VERBS)):
                return True
            i = text.find(phrase, i + 1)
    return False


def names_artifact(request):
    """True when the request asks to PRODUCE a file (so writing nothing is a failure)."""
    text = " ".join(str(request or "").lower().split())
    # 2026-11-06: "do not write any file: the answer belongs in the chat" matched
    # `write` (a produce verb) + `file` (an artifact word), so the read-back
    # demanded a deliverable the user had just FORBIDDEN. The model spent its
    # closing round arguing with the harness (session bfce1004dd85). A negated
    # instruction is not a request for a file — but only when the negation is not
    # about a DESTINATION ("do not write to /tmp" still leaves the deliverable).
    produce = any(v in text for v in _PRODUCE_VERBS)
    # 2026-11-24: a QUESTION about a named file ("how many lines does x.py have?",
    # "read y.md and explain it") is not a request to produce one — the path alone
    # is not a deliverable when nothing asks to write.
    if not produce and ("?" in text or any(v in text for v in _READ_VERBS)):
        return False
    # An explicit target still wins over a negation ("do not write elsewhere;
    # produce out/report.md"), as it did before the read-question guard existed —
    # but only when that target really is an OUTPUT. A path the request names to
    # READ must not resurrect a deliverable the request itself forbade.
    if _TARGET_PATH.search(text):
        if _artifact_negated(text) and not _negation_override(text):
            return False
        return True
    if _artifact_negated(text):
        return False
    if not any(w in text for w in _ARTIFACT_WORDS):
        return False
    return produce


def nothing_written(request, workspace="", since=0.0, exclude=()):
    """The read-back for a turn that wrote NOTHING while the request named a file.

    `workspace` is optional because the sentence is a FACT about disk: when the caller
    can pass it, any fresh file of ANY audited type suppresses the claim, so the
    harness can never say "no file" while one exists (measured 2026-11-06: a JSON
    deliverable was invisible to the doc-only list, and the false sentence cost four
    rounds).
    """
    # 2026-12-11: judge the AIM of a delegated turn, never the delegation wrapper
    # (its "read/write files" boilerplate is not the user's request).
    request = delegation_request(request)
    if not names_artifact(request):
        return None
    if workspace:
        try:
            if inventory(workspace, since=since, limit=1, exclude=exclude,
                         own_paths=None, opaque=True, exts=WRITTEN_EXTS):
                return None
        except OSError:
            pass
    return ("READ-BACK (harness: mechanical file inspection): you have written NO "
            "file for this request — the workspace has no new document at all. "
            "The request names a deliverable file, so a prose answer is not the "
            "result. Produce the file now (and if a previous attempt failed, fix "
            "the failure instead of summarising it), or state exactly what blocks "
            "you and what the user must supply.")
_VISUAL_WORDS = ("chart", "graph", "plot", "visual", "histogram", "dashboard")
_FORMAT_WORDS = ("conditional format", "conditional-format", "highlight", "colour-code",
                 "color-code", "red fill", "yellow", "fill color", "fill colour",
                 "color code", "colour code")


#: A directory the request points at (`output/`, `deliverables/`, `reports/q1/`).
_DIR_TOKEN_RE = re.compile(r"(?<![\w/])((?:[A-Za-z0-9_.-]+/)+)(?![\w/])")
_LOCATION_WORDS = ("save", "write", "put", "place", "store", "deliver", "land",
                   "output", "drop", "export", "folder", "directory")


def target_dir(workspace, request):
    """The directory the request names for the deliverables, if it exists on disk.

    Generic by construction: any path-shaped token in the request, kept only when it
    is really a directory under the workspace, and only when the request talks about
    putting files somewhere. The most-mentioned one wins.
    """
    text = str(request or "")
    if not text or not any(w in text.lower() for w in _LOCATION_WORDS):
        return ""
    seen = {}
    for m in _DIR_TOKEN_RE.finditer(text):
        tok = m.group(1).rstrip("/")
        if not tok or tok.startswith(".") or ".." in tok:
            continue
        if os.path.isdir(os.path.join(workspace, tok)):
            seen[tok] = seen.get(tok, 0) + 1
    if not seen:
        return ""
    return sorted(seen.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0][0]


def _location_gaps(workspace, request, entries):
    """Where the files WENT vs where the request said to put them.

    Measured 2026-10-31 (JobBench dispatch, session `656a2e7559fd`): the deliverable
    sat at the workspace root, the destination stayed EMPTY, the last shell call had
    failed, and no harness message mentioned it — the turn closed on 12 minutes of
    work nobody would look at. The rule is not about that job: a request that names a
    destination means the work must be THERE.
    """
    target = target_dir(workspace, request)
    if not target:
        return []
    inside, outside = [], []
    for entry in entries:
        rel = str(entry.get("path") or "")
        if rel == target or rel.startswith(target + "/") or rel.startswith(target + os.sep):
            inside.append(rel)
            continue
        if os.path.splitext(rel)[1].lower() in DELIVERABLE_EXTS:
            outside.append(rel)
    out = []
    if not inside:
        out.append("the destination the request names (`%s/`) holds NO new file — "
                   "work saved anywhere else is not delivered" % target)
    if outside:
        shown = ", ".join(outside[:6])
        more = "" if len(outside) <= 6 else ", …"
        out.append("%d deliverable file(s) written OUTSIDE `%s/`: %s%s — the request "
                   "says they belong there; move them and re-check"
                   % (len(outside), target, shown, more))
    return out


def _named_gaps(request, entries, given=()):
    """A file the request asks to PRODUCE but the delivery never wrote (R-1 / AdaPRA).

    AdaPRA (arXiv 2610.33245) audits the workspace against a task-adapted rubric; the
    read-back already lists what WAS written and `_request_gaps` covers a workbook's
    visual/formatting requirements, but nothing stated the plainest criterion — the
    request named `out/report.md` to produce and no file of that name exists. This is
    that ONE criterion, added to the EXISTING read-back (no second status surface).

    Guarded exactly like `names_artifact`: only a request carrying a PRODUCE verb
    counts (a question about a file demands nothing), and a name the turn was GIVEN as
    an input is never demanded back.
    """
    text = " ".join(str(request or "").lower().split())
    if not any(v in text for v in _PRODUCE_VERBS):
        return []
    written = set()
    for e in entries:
        rel = str(e.get("path") or "").lower()
        written.add(rel)
        written.add(os.path.basename(rel))
    given_bases = {os.path.basename(str(g)).lower() for g in (given or [])}
    out, seen = [], set()
    for m in _TARGET_PATH.finditer(text):
        name = m.group(0)
        base = os.path.basename(name)
        if base in seen or base in given_bases:
            continue
        if name in written or base in written:
            continue
        seen.add(base)
        out.append("the request asks to produce `%s` and no file of that name was "
                   "written — produce it, or say in one line why it is not needed"
                   % name)
    return out


def _request_gaps(request, entries):
    """Gaps that only exist because the REQUEST named them (visual / formatting)."""
    text = " ".join(str(request or "").lower().split())
    if not text:
        return []
    books = [e for e in entries if "sheets" in (e.get("facts") or {})]
    if not books:
        return []
    out = []
    if any(w in text for w in _VISUAL_WORDS) and not any(
            (e.get("facts") or {}).get("charts") for e in books):
        out.append("the request names a chart/visual and no workbook has one "
                   "(charts=0): a picture the reader can see is part of the job")
    if any(w in text for w in _FORMAT_WORDS) and not any(
            (e.get("facts") or {}).get("conditional_formatting") for e in books):
        out.append("the request names conditional formatting/highlighting and every "
                   "workbook reports conditional-formatting=0")
    return out


def gaps(workspace, request="", since=0.0, limit=MAX_FILES, exclude=(),
         own_paths=None, opaque=True):
    """Mechanical reasons a delivery is INCOMPLETE — facts, never prose.

    Used to decide whether a turn EARNED one more read-back cycle: a sheet whose
    content stops at the header, a csv with no data rows, an unreadable file, and
    the two request-driven ones above. The strings are only for the log; the
    decision is `bool(gaps(...))`, so boilerplate wording in the checklist can never
    trigger a cycle by accident.
    """
    out = []
    entries = inventory(workspace, since=since, limit=limit, exclude=exclude,
                        own_paths=own_paths, opaque=opaque, exts=WRITTEN_EXTS)
    for entry in entries:
        facts = entry.get("facts") or {}
        if facts.get("error") or facts.get("empty") or facts.get("size") == 0:
            out.append("%s: empty or unreadable" % entry["path"])
            continue
        for sheet in facts.get("sheets") or []:
            filled = sheet.get("filled_rows")
            if filled is not None and filled <= 1 and (sheet.get("rows") or 0) > 1:
                out.append("%s[%s]: content stops at the header (%d filled row(s))"
                           % (entry["path"], sheet["name"], filled))
        if "columns" in facts and not facts.get("rows"):
            out.append("%s: csv with no data rows" % entry["path"])
    out.extend(_request_gaps(request, entries))
    # The destination the request names: an empty `output/` with the work sitting one
    # directory up is a failed delivery, not a formatting nit.
    out.extend(_location_gaps(workspace, request, entries))
    # A record set the inputs hold and the delivery never mentions is incomplete
    # for the same reason an empty sheet is: the reader was handed the source and
    # asked for the records in it. Bounded by `coverage()`'s own caps.
    for item in coverage(workspace, since=since, limit=limit, exclude=exclude,
                         own_paths=own_paths, opaque=opaque):
        out.append("%s: incomplete record family (%s)"
                   % (item["path"], _coverage_bits(item)))
    return out


def review(workspace, request="", since=0.0, limit=MAX_FILES, exclude=(),
           own_paths=None, opaque=True):
    """The read-back observation, or None when this turn wrote no document.

    The wording is deliberately a CHECKLIST, not a grade: the agent must be able to
    point at each requirement in the read-back, and the last line says what to do
    when it cannot. `own_paths` / `opaque` are the ATTRIBUTION facts of the turn
    (see `inventory`): without them the list is "everything fresh in the
    workspace", which in a folder two writers share is not what the turn did.
    """
    entries = inventory(workspace, since=since, limit=limit, exclude=exclude,
                        own_paths=own_paths, opaque=opaque, exts=WRITTEN_EXTS)
    if not entries:
        return None
    lines = ["READ-BACK of what you WROTE this turn (harness: mechanical file "
             "inspection, not a judgement of your work):", ""]
    lines += ["  - " + _line(e) for e in entries]
    lines += ["", "Before you answer, check this against the request:",
              "  * every file/sheet/column/figure the request names must be visible above;",
              "  * an empty artifact, a sheet with no rows, or a requested visual "
              "element that shows `charts=0` is NOT delivered;",
              "  * `Name 20x30` is the USED range and grows with formatting: when a "
              "sheet also prints `[N row(s) filled]` or `NO DATA`, N is what a reader "
              "actually sees. Formatting is not content;",
              "  * if a requirement is missing, fix the artifact now — a requirement "
              "you cannot point at in the read-back is not done."]
    given = inputs(workspace, since=since, exclude=exclude)
    if given:
        lines += ["", "INPUTS you were GIVEN (they existed before this turn): %d file(s) — %s"
                  % (len(given), ", ".join(given)),
                  "  * every input above must be used or explicitly dismissed; a source "
                  "you never opened cannot back a claim."]
        # EV-37: a figure whose source is never NAMED cannot be credited by a
        # reader — or a grader — however correct it is. Mechanical test: is the
        # input's filename inside the text of what you wrote?
        try:
            blob = " ".join(deliverable_text(os.path.join(workspace, e["path"]))
                            for e in entries)[:MAX_TEXT_CHARS]
        except Exception:  # noqa: BLE001
            blob = ""
        if blob:
            # A DATA source must be named; the prose brief must not. Requiring
            # `TASK_INSTRUCTIONS.txt` in the report is noise the model then spends
            # turns on (measured 2026-10-30), and a brief is not a source of
            # figures — the numbers come from the data files.
            unnamed = [g for g in given
                       if os.path.splitext(g)[1].lower() in DATA_EXTS
                       and os.path.basename(g) not in blob]
            if unnamed:
                lines += ["  * NOT NAMED in any deliverable: %s — name the file a "
                          "figure came from; an invisible source cannot be credited."
                          % ", ".join(unnamed[:8])]
        # The CONTENT, not only the name: a source is accounted for when its
        # records are, and "I analysed it" cannot be seen by a reader. Every rubric
        # this harness lost on 2026-10-31 was of this shape ("state X for THIS
        # record"), never "write a nicer report".
        for item in coverage(workspace, since=since, limit=limit, exclude=exclude,
                             own_paths=own_paths, opaque=opaque):
            lines += ["  * RECORDS NOT ACCOUNTED FOR — " + _coverage_line(item)
                      + ". Name each one in the deliverable (a row, a line, a cell) "
                        "or say explicitly why it is out of scope; a summary that "
                        "never mentions it does not cover it."]
    if any((e.get("facts") or {}).get("charts") for e in entries):
        lines += ["  * a chart is a PICTURE: a reader that extracts text sees only your "
                  "cells — the plotted numbers must also appear as cells (a caption "
                  "naming the chart is not the data)."]
    # The request can DEMAND a visual or a formatting rule; then the fact above is
    # not a note but a missing deliverable, and the model is told so by name.
    for _g in _request_gaps(request, entries):
        lines += ["  * " + _g]
    # ...and it can say WHERE the files go. Location is part of the delivery.
    for _g in _location_gaps(workspace, request, entries):
        lines += ["  * " + _g + "."]
    # R-1 / AdaPRA: and it can name a file to PRODUCE that was never written — the
    # task-adapted rubric's artifact criterion, on the one read-back.
    for _g in _named_gaps(request, entries, given):
        lines += ["  * " + _g + "."]
    head = " ".join(str(request or "").split())[:600]
    if head:
        lines += ["", "Request (head): " + head]
    return "\n".join(lines)
