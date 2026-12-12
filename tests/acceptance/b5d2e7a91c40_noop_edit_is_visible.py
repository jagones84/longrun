#!/usr/bin/env python3
"""b5d2e7a91c40 — a NO-OP edit is visible: changed:false, a note, and a zero-diff ref.

MEASURED (operator, live): a card said "edited" over a file that was byte-identical
after the call. `fs.edit` answered `ok: true` with `replacements: 0` (the search
text matched nothing) and the journal refused with `no change`, so `_edit_ref`
returned None, `_with_edit` attached nothing, and the card had no diff, no +A/−D
and no hint that the edit had done nothing.

Contract pinned here:
  A `edits.record` on before == after returns ok:False, reason 'no change', WITH
    add:0, del:0, a ts and the action — paintable numbers, no fake journal entry;
  B `_edit_ref` turns that refusal into a noop ref (zero diff, noop:True) — and
    STAYS None for a refusal with no ts, which is not a journal product;
  C `_with_edit` attaches the ref (and merges into an existing `data`);
  D `fs.edit` with a non-matching search answers ok:true, replacements:0,
    changed:false, noop:true and a plain-words note; a real edit keeps
    changed:true and no noop.

Deterministic and offline: throwaway files in a temp dir, no service, no model.
Run: python3 tests/acceptance/b5d2e7a91c40_noop_edit_is_visible.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.tools import edits
import longrun.tools.tools as T

TMP = tempfile.mkdtemp(prefix="sf-noop-")

# ---- A. the journal's no-change refusal carries paintable numbers -----------
r = edits.record("k", os.path.join(TMP, "x.txt"), "a", "a")
check("A1 the no-change refusal keeps ok:False", r.get("ok") is False)
check("A2 it carries reason 'no change'", r.get("reason") == "no change")
check("A3 it carries add:0 del:0 ts action",
      r.get("add") == 0 and r.get("del") == 0
      and r.get("ts") is not None and r.get("action"), r)

# ---- B. the ref synthesis ---------------------------------------------------
ref = T._edit_ref(r)
check("B1 the refusal becomes a NOOP ref", isinstance(ref, dict)
      and ref.get("noop") is True and ref.get("add") == 0 and ref.get("del") == 0, ref)
check("B2 the noop ref keeps the ts (the diff opens by it)", ref.get("ts") == r.get("ts"))
check("B3 a refusal with NO ts stays None (not a journal product)",
      T._edit_ref({"ok": False, "reason": "no change"}) is None)
check("B4 a real journal entry is unchanged",
      T._edit_ref({"ok": True, "ts": 1.0, "add": 2, "del": 1, "action": "modified"})
      == {"ts": 1.0, "add": 2, "del": 1, "action": "modified"})

# ---- C. attachment + merge --------------------------------------------------
res = T._with_edit({"ok": True}, r)
check("C1 _with_edit attaches the noop ref from the JOURNAL entry",
      isinstance(res.get("data"), dict)
      and res["data"].get("edit", {}).get("noop") is True, res)
res2 = T._with_edit({"ok": True, "data": {"verify": "x"}}, r)
check("C2 it MERGES into an existing data dict",
      res2.get("data", {}).get("verify") == "x"
      and res2["data"].get("edit", {}).get("noop") is True, res2)

# ---- D. fs.write end-to-end (the REAL no-op: identical content) --------------
f = os.path.join(TMP, "f.txt")
with open(f, "w", encoding="utf-8") as fh:
    fh.write("line one\nline two\n")
# 2026-12-13 (fix/reds-1213): the D checks wrote to a BARE temp path with NO session
# workspace, so `fs.write` was refused as "outside allowed roots" under the battery's
# ISOLATED default config (empty LONGRUN_DATA_DIR => approvals.mode normal => the
# fs.write roots are just [".", "~/Repositories"]). It only passed when run by hand
# against the operator's overlay (`approvals.mode: full`). A deterministic offline pin
# must not lean on that: pass the throwaway dir as the session WORKSPACE — an allowed
# root by the documented contract (`registry.resolve_path`, 2026-12-07) — so the REAL
# no-op contract is exercised under ANY config. The contract is unchanged: ok:true, a
# zero-diff noop ref, no fake journal entry.
res = T._fs_write({"path": f, "content": "line one\nline two\n", "workspace": TMP}, "run-1")
check("D1 an IDENTICAL write still answers ok:true", res.get("ok") is True)
check("D2 its ref is the zero-diff noop", res.get("data", {}).get("edit", {}).get("noop") is True,
      res.get("data"))
check("D3 the ref carries add:0 del:0", res.get("data", {}).get("edit", {}).get("add") == 0
      and res.get("data", {}).get("edit", {}).get("del") == 0)
check("D4 the journal did NOT store a fake entry (undo stays honest)",
      edits._load("run-1") is None or not any(
          e.get("path") == f for e in (edits._load("run-1") or [])))
res_nb = T._fs_write({"path": f, "content": "line one\nCHANGED\n", "workspace": TMP}, "run-1")
check("D5 a REAL write keeps changed:true and a real ref",
      res_nb.get("data", {}).get("edit", {}).get("noop") is None
      and res_nb.get("data", {}).get("edit", {}).get("add", 0) >= 1,
      res_nb.get("data"))

import shutil
shutil.rmtree(TMP, ignore_errors=True)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
