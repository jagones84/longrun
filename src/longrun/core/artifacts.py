"""P6 — the artifact REGISTRY: generated documents under declared roots.

The journal-backed ``GET /api/artifacts`` (``tools/edits.py``) answers "what
did sessions write in their workspaces". This module answers the narrower
question the Artefatti page also asks: "which finished documents/reports/
proposals exist, and where can the browser open them".

Roots are DECLARED, never searched:

  * ``<DATA_DIR>/artifacts/`` — the registry drop box (created on demand).
    ``register_artifact()`` copies a finished file in and records its
    title/kind in ``index.json`` beside it.
  * ``<REPO>/docs/`` — first-level ``*.md`` / ``*.html`` only (the shipped
    documents and research proposals), never a recursive walk.

Read-only over both roots: listing and serving never write except the
registry directory creation and ``register_artifact``'s own copy/index.

Serving is by ID, never by client path: ``id`` is a hash of the absolute
path, ``resolve_artifact`` only returns a path that a fresh scan produced
AND whose realpath still sits inside one declared root — so a traversal
string (``../``, an encoded separator, a hash of an outside file) resolves
to nothing and the endpoint answers 404.
"""
import hashlib
import json
import os
import shutil
import time

from longrun.util import paths as _paths

INDEX_NAME = "index.json"

# Extensions the registry will list/serve. An allow-list on purpose: the
# artifacts root is agent-writable, and types outside it (svg, executables,
# archives) are neither documents the page can open nor inert in a browser.
ALLOWED_EXTS = {".html", ".htm", ".md", ".txt", ".pdf", ".json", ".csv",
                ".png", ".jpg", ".jpeg", ".gif", ".webp",
                ".mp4", ".webm", ".mp3", ".wav"}
DOCS_EXTS = {".md", ".html", ".htm"}

_KIND_BY_EXT = {".html": "html", ".htm": "html", ".md": "markdown",
                ".txt": "text", ".pdf": "pdf", ".json": "json",
                ".csv": "csv", ".png": "image", ".jpg": "image",
                ".jpeg": "image", ".gif": "image", ".webp": "image",
                ".mp4": "video", ".webm": "video", ".mp3": "audio",
                ".wav": "audio"}

_CONTENT_TYPES = {".html": "text/html; charset=utf-8",
                  ".htm": "text/html; charset=utf-8",
                  ".md": "text/markdown; charset=utf-8",
                  ".txt": "text/plain; charset=utf-8",
                  ".json": "application/json",
                  ".csv": "text/csv; charset=utf-8",
                  ".pdf": "application/pdf",
                  ".png": "image/png", ".jpg": "image/jpeg",
                  ".jpeg": "image/jpeg", ".gif": "image/gif",
                  ".webp": "image/webp", ".mp4": "video/mp4",
                  ".webm": "video/webm", ".mp3": "audio/mpeg",
                  ".wav": "audio/wav"}


def artifacts_dir(data_dir=None):
    """The registry drop box under the data dir (NOT created here)."""
    return os.path.join(data_dir or _paths.DATA_DIR, "artifacts")


def declared_roots(data_dir=None, repo_root=None):
    """[(label, absolute dir)] — the ONLY places artifacts may live."""
    return [("artifacts", artifacts_dir(data_dir)),
            ("docs", os.path.join(repo_root or _paths.REPO_ROOT, "docs"))]


def _artifact_id(abspath):
    return hashlib.sha256(
        os.path.normpath(abspath).encode("utf-8")).hexdigest()[:24]


def content_type(path):
    ext = os.path.splitext(path or "")[1].lower()
    return _CONTENT_TYPES.get(ext, "application/octet-stream")


def kind_of(path, override=None):
    if override:
        return str(override)
    ext = os.path.splitext(path or "")[1].lower()
    return _KIND_BY_EXT.get(ext, "file")


def _index_path(data_dir=None):
    return os.path.join(artifacts_dir(data_dir), INDEX_NAME)


def _read_index(data_dir=None):
    try:
        with open(_index_path(data_dir), "r", encoding="utf-8") as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001 — a bad index lists files untitled
        return []


def _write_index(rows, data_dir=None):
    with open(_index_path(data_dir), "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)


def _row(label, root, path, registered=None):
    try:
        st = os.stat(path)
    except OSError:
        return None
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    aid = _artifact_id(path)
    return {
        "id": aid,
        "title": (registered or {}).get("title")
                 or os.path.splitext(os.path.basename(path))[0],
        "kind": kind_of(path, (registered or {}).get("kind")),
        "path_rel": "%s/%s" % (label, rel),
        "size": st.st_size,
        "mtime": st.st_mtime,
        "url": "/api/artifacts/file?id=" + aid,
        "registered": bool(registered),
    }


def list_artifacts(data_dir=None, repo_root=None):
    """Scan the declared roots -> [row] newest first. Never raises."""
    rows = []
    reg = {r.get("file"): r for r in _read_index(data_dir)
           if isinstance(r, dict) and r.get("file")}
    for label, root in declared_roots(data_dir, repo_root):
        if label == "artifacts":
            try:
                os.makedirs(root, exist_ok=True)
            except OSError:
                continue
        if not os.path.isdir(root):
            continue
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if name == INDEX_NAME:
                continue
            ext = os.path.splitext(name)[1].lower()
            if label == "docs" and ext not in DOCS_EXTS:
                continue
            if ext not in ALLOWED_EXTS:
                continue
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            row = _row(label, root, path,
                       reg.get(name) if label == "artifacts" else None)
            if row:
                rows.append(row)
    rows.sort(key=lambda r: r["mtime"], reverse=True)
    return rows


def register_artifact(path, title=None, kind=None, data_dir=None):
    """Copy `path` into the registry (or register it in place) + index it.

    Returns the artifact row. Raises ValueError for a missing source or a
    type the registry does not serve — registration is a server-side act
    (no HTTP route calls it with a client-supplied path).
    """
    src = os.path.abspath(os.path.expanduser(str(path or "")))
    if not os.path.isfile(src):
        raise ValueError("artifact source not found: %s" % src)
    if os.path.splitext(src)[1].lower() not in ALLOWED_EXTS:
        raise ValueError("artifact type not registrable: %s" % src)
    root = artifacts_dir(data_dir)
    os.makedirs(root, exist_ok=True)
    if os.path.realpath(os.path.dirname(src)) == os.path.realpath(root):
        dest = src
    else:
        dest = os.path.join(root, os.path.basename(src))
        if os.path.exists(dest) and os.path.realpath(dest) != os.path.realpath(src):
            with open(src, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()[:8]
            stem, ext = os.path.splitext(os.path.basename(src))
            dest = os.path.join(root, "%s-%s%s" % (stem, digest, ext))
        if os.path.realpath(dest) != os.path.realpath(src):
            shutil.copy2(src, dest)
    name = os.path.basename(dest)
    rows = [r for r in _read_index(data_dir)
            if not (isinstance(r, dict) and r.get("file") == name)]
    rows.append({"file": name, "title": title or "", "kind": kind or "",
                 "registered": time.time()})
    _write_index(rows, data_dir)
    return _row("artifacts", root, dest,
                {"title": title, "kind": kind} if (title or kind) else
                {"file": name})


def resolve_artifact(artifact_id, data_dir=None, repo_root=None):
    """id -> absolute path inside a declared root, or None.

    The id is matched against a FRESH scan (never decoded into a path), and
    the winner's realpath is re-checked against the roots — a stale index,
    a symlink planted after the scan, or a traversal-shaped id all fail.
    """
    wanted = str(artifact_id or "").strip()
    if not wanted:
        return None
    for row in list_artifacts(data_dir, repo_root):
        if row["id"] != wanted:
            continue
        label = row["path_rel"].split("/", 1)[0]
        root = dict(declared_roots(data_dir, repo_root)).get(label)
        if not root:
            return None
        path = os.path.join(root, row["path_rel"].split("/", 1)[1])
        real, rroot = os.path.realpath(path), os.path.realpath(root)
        if real == rroot or not real.startswith(rroot + os.sep):
            return None
        return real if os.path.isfile(real) else None
    return None
