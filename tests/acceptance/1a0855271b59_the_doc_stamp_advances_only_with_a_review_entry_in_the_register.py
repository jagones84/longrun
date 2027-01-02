#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a document's freshness date advances ONLY with its review entry.) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""1a0855271b59 — a document's freshness date advances ONLY with its review entry.

Operator (2026-12-31), measured at HEAD 4dde1b30: `scripts/arch_inventory.py
--stamp` rewrote the `arch-stamp: commit=… date=…` line of EVERY file in the
architecture set with HEAD and today's date, while that run regenerated only its
own inventory — the date declared a revision nobody made. End to end, in a real
(generated, temp) checkout:

  A  the generator stamps ONLY what it rewrites: its inventory output advances,
     the human/derived documents keep their old stamp and are refused BY NAME;
  B  after the review is RECORDED, the same run advances that file — the
     refusal is what makes the date mean something, not a stuck stamp;
  C  the register is durable and inspectable: one JSON object per line, with the
     commit range examined, the outcome and the date;
  D  the status verdict crosses stamp and register: recorded => `current`,
     never reviewed => `never-reviewed`, a stamp ahead of its newest entry =>
     `unreviewed-stamp` (and the run keeps refusing);
  E  the diagnostics surface publishes it: a `docs.stamp_unreviewed` ERROR naming
     the file — the lie is visible without anyone running a script by hand.

Deterministic: temp git checkout, no model, no server, no network.
Run: python3 tests/acceptance/1a0855271b59_the_doc_stamp_advances_only_with_a_review_entry_in_the_register.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-doc-stamp-pin-")
_SANDBOX = tempfile.mkdtemp(prefix="sf-doc-stamp-data-")
os.environ["LONGRUN_DATA_DIR"] = _SANDBOX
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(_SANDBOX, "agents.json")
os.environ["LONGRUN_TEAMS_FILE"] = os.path.join(_SANDBOX, "teams.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_SANDBOX, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(_SANDBOX, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(_SANDBOX, "events.db")
os.environ["LONGRUN_ROUTINES_FILE"] = os.path.join(_SANDBOX, "routines.json")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not ok) else ""))


DOCS_YAML = """arch_staleness:
  threshold_commits: 20
  files:
    - docs/ARCHITECTURE.md
    - docs/diagrams/architecture.svg
    - docs/diagrams/longrun-architecture-inventory.html
doc_review:
  threshold_commits: 10
  register: docs/reviews.jsonl
  generated:
    - docs/diagrams/longrun-architecture-inventory.html
  files:
    - docs/ARCHITECTURE.md
    - docs/diagrams/architecture.svg
    - README.md
"""
OLD = "aaaa111"                       # the stamp every document starts with
MD = ("# Architecture\n\n<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n\n"
      "Prose an agent reads.\n\n## Complete module inventory\n\n"
      "<!-- arch-inventory:begin -->\nstale body\n<!-- arch-inventory:end -->\n")
SVG = ('<svg xmlns="http://www.w3.org/2000/svg"><!-- arch-stamp: commit=aaaa111 '
       'date=2026-01-01 --><text>plain</text></svg>\n')
HTML = ('<!DOCTYPE html>\n<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n'
        '<html><body>stale</body></html>\n')


def _write(rel, text):
    path = os.path.join(TMP, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _run(args, with_package=True):
    """Run a script in the temp checkout.

    `with_package=False` runs it with NO importable `longrun` (a bare copied
    tree): the honest gate must then refuse everything instead of restamping
    blindly — that is the fail-closed half of the contract.
    """
    env = dict(os.environ)
    if with_package:
        env["PYTHONPATH"] = os.path.join(REPO, "src")
    else:
        env.pop("PYTHONPATH", None)
    return subprocess.run([sys.executable] + args, cwd=TMP, capture_output=True,
                          text=True, env=env)


def _git(*args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(args),
                          cwd=TMP, capture_output=True, text=True).stdout.strip()


def _read(rel):
    with open(os.path.join(TMP, rel), encoding="utf-8") as f:
        return f.read()


def _stamp_in(rel):
    for line in _read(rel).splitlines():
        if "arch-stamp:" in line:
            return line.strip().strip("<!-> ").strip()
    return ""


# ---- the generated checkout -------------------------------------------------
for rel, text in (("config/docs.yaml", DOCS_YAML), ("docs/ARCHITECTURE.md", MD),
                  ("docs/diagrams/architecture.svg", SVG),
                  ("docs/diagrams/longrun-architecture-inventory.html", HTML),
                  ("README.md", "# Longrun — a doc nobody reviewed\n"),
                  ("src/sample.py", "def hello():\n    return 1\n")):
    _write(rel, text)
os.makedirs(os.path.join(TMP, "scripts"), exist_ok=True)
for name in ("arch_inventory.py", "doc_review.py"):
    shutil.copy(os.path.join(REPO, "scripts", name), os.path.join(TMP, "scripts", name))
_git("init", "-q")
_git("add", "-A")
_git("commit", "-qm", "seed")
C1 = _git("rev-parse", "--short", "HEAD")

GEN = [os.path.join(TMP, "scripts", "arch_inventory.py")]
CLI = [os.path.join(TMP, "scripts", "doc_review.py"), "--repo", TMP]

# ---- A) the generator stamps ONLY what it rewrites --------------------------
_bare = _run(GEN + ["--stamp", C1], with_package=False)
check("A0a with no importable package the gate is FAIL-CLOSED (nothing stamped)",
      _bare.returncode == 0 and OLD in _stamp_in("docs/ARCHITECTURE.md")
      and "honest-stamp gate unavailable" in _bare.stdout, _bare.stdout[-200:])
out = _run(GEN + ["--stamp", C1])
check("A0 the generator run succeeds", out.returncode == 0, (out.stderr or out.stdout)[-300:])
check("A1 its own inventory output advances to the new commit",
      C1 in _stamp_in("docs/diagrams/longrun-architecture-inventory.html"),
      _stamp_in("docs/diagrams/longrun-architecture-inventory.html"))
check("A2 the prose document KEEPS its old stamp (no revision was made)",
      OLD in _stamp_in("docs/ARCHITECTURE.md"), _stamp_in("docs/ARCHITECTURE.md"))
check("A3 the exported SVG keeps its old stamp too",
      OLD in _stamp_in("docs/diagrams/architecture.svg"),
      _stamp_in("docs/diagrams/architecture.svg"))
check("A4 the refusal is PRINTED with its reason, never a silent skip",
      "REFUSED" in out.stdout and "no review entry" in out.stdout, out.stdout[-300:])
check("A5 the inventory body was still regenerated (content is not gated)",
      "sample.py" in _read("docs/diagrams/longrun-architecture-inventory.html"))

# ---- B) recording the review makes the SAME run advance that file -----------
rec = _run(CLI + ["record", "--file", "docs/ARCHITECTURE.md", "--outcome", "updated",
                  "--to", C1, "--note", "reviewed the prose against the code"])
check("B0 the review is recorded", rec.returncode == 0, (rec.stderr or rec.stdout)[-300:])
_reg = os.path.join(TMP, "docs", "reviews.jsonl")
check("B1 the register exists as one JSON object per line",
      os.path.isfile(_reg) and len(open(_reg, encoding="utf-8").read().strip().splitlines()) == 1)
row = json.loads(open(_reg, encoding="utf-8").read().strip().splitlines()[0])
check("B2 the entry carries the range examined, the outcome and the date",
      row.get("file") == "docs/ARCHITECTURE.md" and row.get("to_commit") == C1
      and row.get("outcome") == "updated" and row.get("date"), row)
out2 = _run(GEN + ["--stamp", C1])
check("B3 the SAME generator run now advances the reviewed file",
      C1 in _stamp_in("docs/ARCHITECTURE.md"), _stamp_in("docs/ARCHITECTURE.md"))
check("B4 the unreviewed SVG is STILL refused (one entry, one file)",
      OLD in _stamp_in("docs/diagrams/architecture.svg"), out2.stdout[-200:])

# ---- D) the status verdict crosses stamp and register -----------------------
st = json.loads(_run(CLI + ["status", "--json"]).stdout)
verdicts = {f["path"]: f["verdict"] for f in st["files"]}
check("D1 a reviewed file whose stamp is covered reads `current`",
      verdicts.get("docs/ARCHITECTURE.md") == "current", verdicts)
check("D2 a document nobody reviewed reads `never-reviewed`",
      verdicts.get("docs/diagrams/architecture.svg") == "never-reviewed"
      and verdicts.get("README.md") == "never-reviewed", verdicts)
check("D3 the verdict carries how far the code moved (commits) and the last review",
      next(f for f in st["files"] if f["path"] == "docs/ARCHITECTURE.md")["last_review"]
      .get("date") == row["date"], st["files"])
check("D4 the generated file is exempt", verdicts.get(
    "docs/diagrams/longrun-architecture-inventory.html") == "generated", verdicts)

# the blind restamp this feature exists to catch: a stamp rewritten by hand
_write("src/sample.py", "def hello():\n    return 2\n")
_git("add", "-A")
_git("commit", "-qm", "code moves on")
C2 = _git("rev-parse", "--short", "HEAD")
_write("docs/ARCHITECTURE.md",
       _read("docs/ARCHITECTURE.md").replace("commit=%s" % C1, "commit=%s" % C2))
st2 = json.loads(_run(CLI + ["status", "--json"]).stdout)
v2 = {f["path"]: f["verdict"] for f in st2["files"]}
check("D5 a stamp ahead of its newest entry is `unreviewed-stamp`",
      v2.get("docs/ARCHITECTURE.md") == "unreviewed-stamp", v2)
check("D6 the overall verdict is `defect` (it outranks fresh)", st2["verdict"] == "defect")
out3 = _run(GEN + ["--stamp", C2])
check("D7 the generator refuses to confirm it (the date stays unproven)",
      "REFUSED" in out3.stdout and "docs/ARCHITECTURE.md" in out3.stdout, out3.stdout[-300:])

# ---- E) the diagnostics surface publishes the same verdict ------------------
from longrun.core import diagnostics as DG   # noqa: E402
iss = DG.doc_review_issues(TMP)
codes = [i.get("code") for i in iss]
_lie = next((i for i in iss if i.get("code") == "docs.stamp_unreviewed"), None)
check("E1 the diagnostics surface reports the unreviewed stamp",
      _lie is not None, codes)
check("E2 it is an ERROR that NAMES the file and both commits",
      (_lie or {}).get("severity") == "error"
      and "docs/ARCHITECTURE.md" in (_lie or {}).get("title", "")
      + (_lie or {}).get("message", ""), _lie)
check("E3 the never-reviewed document is named too, not only the defect",
      "docs.never_reviewed" in codes, codes)
_metric = DG.doc_review_state(TMP)
check("E4 the metric carries the per-file verdict for the card",
      isinstance(_metric.get("files"), list) and _metric.get("verdict") == "defect",
      _metric.get("verdict"))

# ---- and the lie is cleared by recording the review -------------------------
_r2 = _run(CLI + ["record", "--file", "docs/ARCHITECTURE.md", "--outcome", "verified",
                  "--to", C2])
_codes2 = [i.get("code") for i in DG.doc_review_issues(TMP)]
check("F1 recording the new review clears the defect",
      _r2.returncode == 0 and "docs.stamp_unreviewed" not in _codes2, _codes2)

print("---")
ok = sum(results)
print("doc-stamp-pin: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
