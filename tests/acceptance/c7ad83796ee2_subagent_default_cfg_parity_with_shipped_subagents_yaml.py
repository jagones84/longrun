#!/usr/bin/env python3
"""c7ad83796ee2 — `subagent.DEFAULT_CFG` must stay in step with the shipped file.

`config/subagents.yaml` is the source of truth; `DEFAULT_CFG` in
`src/longrun/agent/subagent.py` is the fallback a broken or absent file leaves
behind (`load_cfg()` merges DEFAULT_CFG <- shipped file <- operator overlay).
The two drifted in three measured ways before this test existed:

  (a) `editor` was shipped but missing from the fallback — a machine without
      the file had no prose role at all.
  (b) every fallback role was a bare STRING while the file ships dicts, so
      `role_trigger(name)` returned "" for every role and the `subagents`
      prompt router showed callers no WHEN-TO-CALL line.
  (c) the `researcher` brief text differed (the shipped one also asks for
      inline [title](url) citations plus a link-only Sources section).

Contract pinned here:
  A) every scalar key present in both is EQUAL (version, max_parallel,
     max_per_run, max_steps)
  B) the SET of role names is identical
  C) every role entry is a dict whose `brief` and `trigger` match the shipped
     text after whitespace normalisation
  D) the fallback adds no `tools` key the file does not have (a `tools` key is
     an ACL: adding one silently NARROWS the role)

The comparison reads the FILE and `SA.DEFAULT_CFG` directly — never
`load_cfg()` — so the operator's overlay cannot mask a drift.

Deterministic: no model, no server, no network, no writes outside a temp dir.
Run: python3 tests/acceptance/c7ad83796ee2_subagent_default_cfg_parity_with_shipped_subagents_yaml.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-c7ad-")
# Isolate import-time state: this test must never read or write the operator's
# real data dir, and it must not let a LOCAL overlay leak into the comparison.
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_SUBAGENT_DIR"] = os.path.join(TMP, "subagents")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)

sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import subagent as SA  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def norm(text):
    """Whitespace-normalised text: layout of the YAML block scalar is not text."""
    return " ".join(str(text or "").split())


def shipped_file():
    """The shipped mapping, read straight from the file (never through load_cfg)."""
    import yaml
    with open(os.path.join(REPO, "config", "subagents.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


SHIPPED = shipped_file()
FALLBACK = dict(SA.DEFAULT_CFG)

# ---- A) the scalars moved together -----------------------------------------
_SCALARS = [k for k, v in FALLBACK.items() if not isinstance(v, dict) and k in SHIPPED]
check("A0 both sides expose the scalar keys",
      set(_SCALARS) >= {"version", "max_parallel", "max_per_run", "max_steps"},
      sorted(_SCALARS))
for _key in _SCALARS:
    check("A1 DEFAULT_CFG[%r] matches the shipped file" % _key,
          FALLBACK[_key] == SHIPPED[_key],
          (FALLBACK.get(_key), SHIPPED.get(_key)))

# ---- B) the same role NAMES ------------------------------------------------
_fb_roles = FALLBACK.get("roles") or {}
_sh_roles = SHIPPED.get("roles") or {}
check("B1 the fallback ships exactly the roles the file ships",
      set(_fb_roles) == set(_sh_roles),
      ("fallback:%s" % sorted(_fb_roles), "shipped:%s" % sorted(_sh_roles)))
check("B2 the fallback carries the editor role", "editor" in _fb_roles, sorted(_fb_roles))

# ---- C) the same role SHAPE and TEXT ---------------------------------------
for _name in sorted(set(_fb_roles) & set(_sh_roles)):
    _fb = _fb_roles[_name]
    _sh = _sh_roles[_name]
    check("C1 %r is a dict in the fallback, not a legacy bare string" % _name,
          isinstance(_fb, dict), type(_fb).__name__)
    if not isinstance(_fb, dict):
        continue
    check("C2 %r brief matches the shipped text" % _name,
          norm(_fb.get("brief")) == norm(_sh.get("brief")),
          repr((norm(_fb.get("brief"))[:80], norm(_sh.get("brief"))[:80])))
    check("C3 %r trigger matches the shipped text (the router needs it)" % _name,
          norm(_fb.get("trigger")) == norm(_sh.get("trigger")),
          repr((norm(_fb.get("trigger"))[:80], norm(_sh.get("trigger"))[:80])))

# ---- D) no invented ACL ----------------------------------------------------
for _name in sorted(set(_fb_roles) & set(_sh_roles)):
    _fb = _fb_roles[_name]
    if not isinstance(_fb, dict):
        continue
    check("D1 %r adds no `tools` key the shipped file does not have" % _name,
          ("tools" not in _fb) or ("tools" in _sh_roles[_name]),
          "a tools key is an ACL — it would silently narrow the role")

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
