#!/usr/bin/env python3
"""ba9ace6992b5 — `/git` on Telegram: the Source Control panel's data, as a phone card.

Operator (2026-11-29): *"su telegram la parte git source control come la visualizzo?
uno slash command git?"*. The answer is a Telegram-only verb that calls the panel's OWN
backend (`api_v02.git_repos/status/log/diff` → `repogit`) for the bound session's
workspace — no turn, no token round trip, no second git reader.

Deterministic: the backend functions are stubbed; no network, no model, no Bot API.
Run: python3 tests/acceptance/ba9ace6992b5_telegram_git.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1330_")
for k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + k] = os.path.join(TMP, k.lower())
os.makedirs(os.path.join(TMP, "data_dir"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02 as A               # noqa: E402
from longrun.core.telegram import channel           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


SENT = []
channel._reply = lambda chat_id, text, parse_mode=None: SENT.append((text, parse_mode))


def call(arg):
    SENT.clear()
    channel._tg_git("chat", arg)
    return (SENT[-1][0] if SENT else ""), (SENT[-1][1] if SENT else None)


REPOS = {"ok": True, "workspace": "/w", "repos": [
    {"path": "/w", "name": "w", "nested": False, "branch": "main", "ahead": 2,
     "behind": 0, "counts": {"unstaged": 1}},
    {"path": "/w/lib", "name": "lib", "nested": True, "branch": "dev",
     "counts": {}},
]}
STATUS = {"ok": True, "branch": "main", "upstream": "origin/main", "ahead": 2,
          "behind": 0, "root": "/w",
          "counts": {"staged": 0, "unstaged": 1, "untracked": 0, "conflicted": 0},
          "staged": [], "untracked": [], "conflicted": [],
          "unstaged": [{"path": "a.py", "status": "M", "add": 3, "del": 1}]}
LOG = {"ok": True, "commits": [{"short": "abc1234", "subject": "fix x", "author": "me",
                                "date": "2026-11-28T20:00:00+01:00"}]}
DIFF = {"ok": True, "add": 1, "del": 1, "rows": [
    {"t": "del", "l": "old", "r": ""},
    {"t": "add", "l": "", "r": "hello"},
    {"t": "skip", "n": 830, "l": "", "r": ""},
]}

A.git_repos = lambda qs=None: REPOS
A.git_status = lambda qs=None: STATUS
A.git_log = lambda qs=None: LOG
A.git_diff = lambda qs=None: DIFF

# ---- the command is Telegram-only and documented -----------------------------
check("1 /git is a Telegram-only verb (never reaches a model turn)",
      "git" in channel.TG_ONLY and "if token in TG_ONLY" in
      open(os.path.join(REPO, "src", "longrun", "core", "telegram", "channel.py"),
           encoding="utf-8").read())
check("2 the native menu advertises it", ("git", "source control") in channel._tg_only_docs()
      or any(c[0] == "git" for c in channel._tg_only_docs()))
help_text = channel._help_text()
check("3 /help lists it", "/git" in help_text and "Source Control" in help_text, help_text[:200])

# ---- status (default) ---------------------------------------------------------
text, mode = call("")
check("4 status names the checkout and the branch", "<b>w</b>" in text and "main" in text, text)
check("5 status shows upstream and what is waiting to push",
      "origin/main" in text and "to push" in text, text)
check("6 status lists the changed file with its counters",
      "a.py" in text and "+3" in text and "−1" in text, text)
check("7 status mentions the other repositories", "/git repos" in text, text)
check("8 the reply is Telegram HTML", mode == "HTML", mode)

# ---- repos -------------------------------------------------------------------
text, _ = call("repos")
check("9 repos lists every checkout and marks the workspace one",
      "lib" in text and "(workspace)" in text and "dev" in text, text)

# ---- log ---------------------------------------------------------------------
text, _ = call("log")
check("10 log shows short sha, subject and a relative age",
      "abc1234" in text and "fix x" in text and "ago" in text, text)

# ---- diff --------------------------------------------------------------------
text, _ = call("diff")
check("11 diff with NO path lists the changed files", "a.py" in text, text)
text, _ = call("diff a.py")
check("12 diff <path> renders the rows (+ / − / folded run)",
      "+ hello" in text and "− old" in text and "830 unchanged" in text, text)

# ---- empty workspace ---------------------------------------------------------
A.git_repos = lambda qs=None: {"ok": True, "workspace": "/empty", "repos": []}
text, _ = call("")
check("13 an empty workspace says so, with the path",
      "no git repository" in text and "/empty" in text, text)

print("---")
okc = sum(results)
print("\nv1330: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
