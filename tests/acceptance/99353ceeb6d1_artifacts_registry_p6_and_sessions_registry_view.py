#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (artifacts registry p6 and sessions registry view) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""99353ceeb6d1 — artifacts registry p6 and sessions registry view

WHY: P6 adds a page for finished documents (reports/proposals) that live
OUTSIDE session workspaces — under DATA_DIR/artifacts and the repo docs —
plus the G5 read-only session registry in the same view. Before this, no
endpoint listed those roots and no id-based, traversal-proof file route
served them: a client path would have been the only way, which is exactly
the hole the registry closes (ids are hashes of scanned paths only).

Locked here:
  1 register+list round-trip on a temp data dir (copy, index, row shape,
     plus the repo-docs root contributing first-level *.md rows);
  2 traversal refused: a traversal-shaped id AND the would-be id of a file
     outside the roots both resolve to None, and the file handler answers
     404 for them;
  3 the file handler serves a known artifact with a logical 200, the exact
     bytes and the right content type; the list handler answers the
     registry scope; the dispatch and the WebUI wiring exist in source.

Deterministic: temp dirs only, no server, no network.
Run: python3 tests/acceptance/99353ceeb6d1_artifacts_registry_p6_and_sessions_registry_view.py
"""
import hashlib
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="p6-registry-")
for _d in ("config", "sessions", "edits", "runs", "graphs"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import artifacts as ART  # noqa: E402
from longrun.core import api_v02 as A      # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ---- 1) register + list round-trip on a temp data dir ----------------------
SRC = os.path.join(TMP, "incoming")
os.makedirs(SRC, exist_ok=True)
src_file = os.path.join(SRC, "proposal.html")
with open(src_file, "w", encoding="utf-8") as f:
    f.write("<h1>Proposal</h1>\n")
row = ART.register_artifact(src_file, title="Research Proposal", kind="html")
check("1a register returns a row with the given title/kind",
      row and row["title"] == "Research Proposal" and row["kind"] == "html", row)
check("1b the file was COPIED into DATA_DIR/artifacts",
      os.path.isfile(os.path.join(TMP, "artifacts", "proposal.html")))
check("1c the index was written beside it",
      os.path.isfile(os.path.join(TMP, "artifacts", "index.json")))

rows = ART.list_artifacts()
mine = [r for r in rows if r["id"] == row["id"]]
check("1d list finds the registered artifact (round-trip)",
      len(mine) == 1, [r["path_rel"] for r in rows])
if mine:
    m = mine[0]
    check("1e the row carries id/title/kind/path_rel/size/mtime/url",
          all(k in m for k in ("id", "title", "kind", "path_rel", "size",
                               "mtime", "url"))
          and m["path_rel"] == "artifacts/proposal.html"
          and m["size"] > 0 and m["mtime"] > 0
          and m["url"] == "/api/artifacts/file?id=" + m["id"], m)
check("1f the repo docs root contributes first-level *.md rows",
      any(r["path_rel"].startswith("docs/") and r["path_rel"].endswith(".md")
          for r in rows), [r["path_rel"] for r in rows][:5])
lst = A.artifacts_list({"scope": "registry"})
check("1g the list handler answers scope=registry with the same row",
      lst.get("ok") and lst.get("count") == len(lst.get("artifacts") or [])
      and any(r["id"] == row["id"] for r in lst.get("artifacts") or []),
      lst.get("count"))

# ---- 2) traversal refused ----------------------------------------------------
check("2a a traversal-shaped id resolves to nothing",
      ART.resolve_artifact("../../etc/passwd") is None
      and ART.resolve_artifact("..%2f..%2fetc%2fpasswd") is None)
outside = os.path.join(TMP, "outside-secret.html")
with open(outside, "w", encoding="utf-8") as f:
    f.write("secret\n")
outside_id = hashlib.sha256(
    os.path.normpath(outside).encode("utf-8")).hexdigest()[:24]
check("2b the would-be id of a file OUTSIDE the roots resolves to nothing",
      ART.resolve_artifact(outside_id) is None)
def _symlink_refused(target):
    link = os.path.join(TMP, "artifacts", "planted.html")
    try:
        os.symlink(target, link)
    except OSError:
        return True  # platform without symlinks: nothing to plant
    try:
        lid = hashlib.sha256(os.path.normpath(
            os.path.join(TMP, "artifacts", "planted.html")).encode()).hexdigest()[:24]
        return ART.resolve_artifact(lid) is None
    finally:
        os.unlink(link)


check("2c a symlink inside the root pointing outside is refused",
      _symlink_refused(outside))

# ---- 3) the file handler serves a known artifact -----------------------------
class _FakeHandler:
    def __init__(self):
        self.calls = []

    def _send(self, code, obj, ctype="application/json", **kw):
        self.calls.append((code, obj, ctype))


h = _FakeHandler()
ok = A.artifact_file_response(h, {"id": row["id"]})
check("3a the file handler answers a logical 200 for a known id",
      ok is True and len(h.calls) == 1 and h.calls[0][0] == 200, h.calls)
if h.calls:
    check("3b the served bytes are the artifact's exact bytes",
          h.calls[0][1] == b"<h1>Proposal</h1>\n", h.calls[0][1])
    check("3c the content type is the HTML one",
          "text/html" in h.calls[0][2], h.calls[0][2])
h2 = _FakeHandler()
A.artifact_file_response(h2, {"id": "../../etc/passwd"})
check("3d the file handler 404s a traversal id",
      len(h2.calls) == 1 and h2.calls[0][0] == 404, h2.calls)
h3 = _FakeHandler()
A.artifact_file_response(h3, {"id": outside_id})
check("3e the file handler 404s an outside-root id",
      len(h3.calls) == 1 and h3.calls[0][0] == 404, h3.calls)

# ---- 4) dispatch + WebUI wiring (source) --------------------------------------
api_src = _read("src", "longrun", "core", "api_v02.py")
check("4a the GET dispatch owns /api/artifacts/file",
      'if path == "/api/artifacts/file":' in api_src
      and "artifact_file_response(handler, qs)" in api_src)
html = _read("webui", "index.html")
js = _read("webui", "assets", "app", "25-artifacts.js")
check("4b index.html loads 25-artifacts.js and carries the panel ids",
      "/assets/app/25-artifacts.js" in html
      and 'id="regArtList"' in html and 'id="regSessBody"' in html
      and 'id="regReload"' in html)
check("4c the view lists the registry, opens files in a new tab, and shows "
      "the G5 session registry read-only",
      "/api/artifacts?scope=registry" in js and 'window.open' in js
      and '"/api/sessions"' in js and "loadSessionsRegistry" in js)
check("4d the G5 table has no destructive or sending action",
      all(w not in js for w in ("method: \"DELETE\"", '"DELETE"', "apiSend",
                                "deleteSession", "sendMessage")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
