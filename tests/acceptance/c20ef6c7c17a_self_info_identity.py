#!/usr/bin/env python3
"""c20ef6c7c17a — `self.info` states WHO is asking and WHICH namespaces are enabled.

Found by the A53 drill: a model asked "which agent am I, which namespaces do I
have?" and `self.info` answered with paths, config and service state only. The
dispatch contract is `fn(args, run_id)`, so nothing else reaches a handler; the
identity is decided at the GATE (`api_v02.session_scope`) and was never exposed.

  A  an unrestricted session reports its id, no role, trust and every namespace
  B  an ORG agent reports its id/role and the scope actually admits fewer tools
     than the namespace exposes
  C  a disabled namespace is named as disabled instead of looking identical
  D  identity never breaks the report (no session, no registry answers)

Deterministic: no live model, no network, no server.
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v718-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k.lower())
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
# The providers overlay is REPO-relative (config/providers.local.yaml), NOT under
# LONGRUN_CONFIG_DIR — without this redirect the E4 seed below would write the
# operator's local overlay (and break the glm-5 window pin that reads it).
os.environ["LONGRUN_PROVIDERS_LOCAL"] = os.path.join(TMP, "providers.local.yaml")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T  # noqa: E402
from longrun.tools import diag  # noqa: E402
from longrun.tools import registry  # noqa: E402
from longrun.agent import agents  # noqa: E402
from longrun.agent import subagent  # noqa: E402
from longrun.core import server  # noqa: E402
from longrun.model import prompt as prompt_mod  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ------------------------------------- A: plain session --------------------
r = T.self_tool({"action": "info"}, "sess-plain")
ident = r.get("identity") or {}
check("A1 the report carries identity", ident.get("session_id") == "sess-plain", ident)
check("A2 a plain session has no role", ident.get("role") is None, ident)
check("A3 its scope is unrestricted", ident.get("scope") == "unrestricted", ident)
check("A4 the trust profile is reported", ident.get("trust") == "standard", ident)

ns = r.get("namespaces") or {}
check("A5 the report carries namespaces", bool(ns.get("ok")) and ns.get("count", 0) > 3, ns)
check("A6 an enabled namespace exists (fs)", "fs" in (ns.get("enabled") or []),
      ns.get("enabled"))
check("A7 unrestricted admits every enabled namespace",
      ns.get("admitted") == ns.get("enabled"), ns.get("admitted"))
check("A8 a namespace reports its tool count",
      (ns.get("namespaces") or {}).get("fs", {}).get("tools", 0) >= 2,
      (ns.get("namespaces") or {}).get("fs"))

# ------------------------------------- B: org agent with a scoped role ------
sid = "sess-agent-1"
with open(os.environ["LONGRUN_AGENTS_FILE"], "w", encoding="utf-8") as f:
    json.dump({"agents": {sid: {"id": "AX1", "name": "Tester", "role": "tester",
                                "n": 1}}, "seq": 1}, f)
subagent.load_cfg._cache = {"roles": {"tester": {"brief": "test it",
                                                 "tools": ["fs.read"]}}}
# 2026-12-13: a bare `_cache` without `_cache_mtime` is a state production can
# never be in (load_cfg/save_cfg stamp both together) — the next load evicts it
# by mtime and the scope reads as unrestricted. Stamp the mtime + clear the
# load error so the injected probe survives. Restored after section B.
_sv_cache = getattr(subagent.load_cfg, "_cache_mtime", None)
_sv_err = getattr(subagent.load_cfg, "_load_error", None)
subagent.load_cfg._cache_mtime = (
    subagent._mtime(os.environ.get("LONGRUN_SUBAGENTS_CFG") or subagent.CFG_PATH),
    subagent._mtime(subagent._overlay_path()))
subagent.load_cfg._load_error = None
r2 = T.self_tool({"action": "info"}, sid)
i2 = r2.get("identity") or {}
check("B1 an org agent reports its agent id", i2.get("agent_id") == "AX1", i2)
check("B2 it reports its role", i2.get("role") == "tester", i2)
check("B3 the role scope is listed verbatim", i2.get("scope") == ["fs.read"], i2)
n2 = r2.get("namespaces") or {}
fs2 = (n2.get("namespaces") or {}).get("fs") or {}
check("B4 the namespace exposes more tools than the scope admits",
      fs2.get("tools", 0) > fs2.get("admitted", 0) == 1, fs2)
check("B5 a fully denied namespace is not admitted",
      "shell" not in (n2.get("admitted") or []), n2.get("admitted"))
check("B6 admitted is a SUBSET of enabled",
      set(n2.get("admitted") or []) <= set(n2.get("enabled") or []), n2.get("admitted"))
if _sv_cache is None:
    del subagent.load_cfg._cache_mtime
else:
    subagent.load_cfg._cache_mtime = _sv_cache
subagent.load_cfg._load_error = _sv_err

# ------------------------------------- C: a disabled namespace -------------
cfg = registry.load_config()
cfg.setdefault("tools", {})["memory"] = {"enabled": False}
registry.save_config(cfg)
registry.load_config(reload=True)
n3 = diag.namespaces()
check("C1 a disabled namespace is named", "memory" in (n3.get("disabled") or []),
      n3.get("disabled"))
check("C2 it exposes zero enabled tools",
      (n3.get("namespaces") or {}).get("memory", {}).get("enabled") == 0,
      (n3.get("namespaces") or {}).get("memory"))

# ------------------------------------- D: never breaks ---------------------
r4 = T.self_tool({"action": "info"}, None)
check("D1 no session still answers", bool(r4.get("ok")) and "identity" in r4, r4)
check("D2 the A53 fields are the documented ones",
      set(("identity", "namespaces")) <= set(T.self_tool({}, "x").keys()))

# -------------------------------- E: which MODEL am I ----------------------
# 2026-11-15 (live A61, "ok am i speaking now with local?"): the agent could only
# describe the router URL — no surface carried the session's own model, and the
# prompt asserted a local llama.cpp router even for a cloud session.
REF = "openrouter:z-ai/glm-5.3-flash"
# E4 needs a resolvable harness default in THIS isolated config: the battery
# runs every pin with throwaway LONGRUN_* dirs + LONGRUN_OFFLINE=1, so the
# operator's providers config (and its default) is invisible and default_ref()
# returns None — a blank, not a default. Seed a local provider + default here
# (local = no key needed, offline-safe) so E4 exercises the real resolution.
from longrun.model import providers as _providers  # noqa: E402
_providers.upsert_provider({
    "id": "offline", "name": "Offline", "kind": "openai", "local": True,
    "base_url": "http://127.0.0.1:9",
    "models": [{"id": "offline-model"}],
})
_providers.set_default("offline:offline-model")
server.save_session({"id": "sess-model-1", "title": "model", "created": 0.0,
                     "messages": [], "model": REF})
r5 = T.self_tool({"action": "info"}, "sess-model-1")
llm = r5.get("llm") or {}
check("E1 self.info names the session's own model", llm.get("model") == REF, llm)
check("E2 it names the provider and says local or remote",
      llm.get("provider") == "openrouter" and llm.get("local") is False, llm)
sec = (prompt_mod.section_texts({"id": "sess-model-1", "model": REF})
       .get("runtime-model") or "")
check("E3 the system prompt carries a runtime-model section with that ref",
      REF in sec and "Runtime (model and provider)" in sec, sec)
r6 = T.self_tool({"action": "info"}, None)
check("E4 no session answers with the resolved harness default, not a blank",
      bool((r6.get("llm") or {}).get("model")), r6.get("llm"))
# The model that ANSWERED can differ from the pin (per-call fallback): the run
# ledger already records it, so expose it instead of leaving the agent to guess.
from longrun.model import runmetrics  # noqa: E402
runmetrics.start("sess-model-1", "openrouter:z-ai/glm-5.3-flash")
runmetrics.finish("sess-model-1", outcome="done", model="deepseek:fallback-model")
llm2 = (T.self_tool({"action": "info"}, "sess-model-1").get("llm") or {})
check("E5 self.info reports the model that actually answered the last run",
      llm2.get("last_run_model") == "deepseek:fallback-model", llm2)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
