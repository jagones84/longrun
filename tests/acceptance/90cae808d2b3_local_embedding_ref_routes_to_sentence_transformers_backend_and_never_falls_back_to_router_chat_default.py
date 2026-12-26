#!/usr/bin/env python3
"""90cae808d2b3 — local: embedding ref routes to sentence_transformers, never router chat default.

WHY (A1, 2026-12-26): config/embedding.yaml lists local:BAAI/bge-m3 etc., but
embed_texts() resolved providers.resolve(ref) and on miss fell back to the
llama.cpp router /v1/embeddings with model="default" (a CHAT alias) — so a
local: ref silently embedded with the wrong model or failed opaquely.

Contract:
 A local:BAAI/bge-m3 loads SentenceTransformer("BAAI/bge-m3"), encodes texts,
   returns aligned vecs + usage {tokens>0 estimate, cost_usd 0.0}, last_error ""
 B loader failure -> (None, {error}) + last_error() exact cause, NO router call
 C encode failure -> same, no router call
 D offline killswitch still first for local: refs
 E non-local provider path unchanged (source: local branch only for local:)
 F model caching: second call same ref does not reload (loader call count 1)
 G empty texts -> ([], usage) without loading

Deterministic: stub sentence_transformers in sys.modules, no network/download.
Run: python3 tests/acceptance/90cae808d2b3_*.py
"""
import os, sys, types
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ.pop("LONGRUN_OFFLINE", None)
RESULTS=[]
def check(name, ok, detail=""):
    RESULTS.append(bool(ok)); print(("PASS " if ok else "FAIL ")+name+((" :: "+str(detail)[:300]) if detail and not ok else ""))

# --- stub sentence_transformers BEFORE importing embed backend loader ---
load_calls=[]
class FakeModel:
    def __init__(self, mid): self.mid=mid; load_calls.append(mid)
    def encode(self, texts, **kw):
        return [[float(len(t)), 1.0, 0.5] for t in texts]
fake_mod = types.ModuleType("sentence_transformers")
fake_mod.SentenceTransformer = FakeModel
sys.modules["sentence_transformers"] = fake_mod

# also stub router fallback to detect accidental use
from longrun.model import embed as E
router_calls=[]
orig_post = E._post
def fake_post(url, headers, model, texts, timeout):
    router_calls.append((url, model)); return orig_post(url, headers, model, texts, timeout)
E._post = fake_post

# A: happy path
vecs, usage = E.embed_texts(["hello world", "x"], model="local:BAAI/bge-m3")
check("A1 local ref loads exact model id", load_calls==["BAAI/bge-m3"], load_calls)
check("A2 aligned vecs returned", vecs is not None and len(vecs)==2 and len(vecs[0])==3, vecs)
check("A3 usage tokens estimated >0 and cost 0.0", usage.get("tokens",0)>0 and usage.get("cost_usd")==0.0, usage)
check("A4 last_error cleared on success", E.last_error()=="", E.last_error())
check("A5 router never called on success", router_calls==[], router_calls)

# F: cache
vecs2, _ = E.embed_texts(["again"], model="local:BAAI/bge-m3")
check("F1 second call does not reload model", load_calls==["BAAI/bge-m3"] and vecs2 and len(vecs2)==1, load_calls)

# G: empty
v0,u0 = E.embed_texts([], model="local:BAAI/bge-m3")
check("G1 empty texts -> ([], usage) no reload", v0==[] and load_calls==["BAAI/bge-m3"], (v0,load_calls))

# B: loader failure, no router fallback
class BoomModel:
    def __init__(self, mid): raise RuntimeError("no such model on disk")
fake_mod.SentenceTransformer = BoomModel
E._LOCAL_MODELS.clear() if hasattr(E,"_LOCAL_MODELS") else None
router_calls.clear()
vecs, usage = E.embed_texts(["hello"], model="local:BAAI/bge-m3")
check("B1 loader failure returns None vecs", vecs is None, vecs)
check("B2 loader failure surfaces exact cause in usage+last_error", "no such model" in str(usage.get("error") or "") and "no such model" in E.last_error(), (usage, E.last_error()))
check("B3 loader failure NEVER falls back to router", router_calls==[], router_calls)

# C: encode failure
class BadEncode:
    def __init__(self, mid): pass
    def encode(self, texts, **kw): raise ValueError("encode exploded")
fake_mod.SentenceTransformer = BadEncode
if hasattr(E,"_LOCAL_MODELS"): E._LOCAL_MODELS.clear()
router_calls.clear()
vecs, usage = E.embed_texts(["hello"], model="local:BAAI/bge-m3")
check("C1 encode failure returns None + cause, no router", vecs is None and "encode exploded" in str(usage.get("error") or "") and router_calls==[], (vecs,usage,router_calls))

# D: offline first
fake_mod.SentenceTransformer = FakeModel
if hasattr(E,"_LOCAL_MODELS"): E._LOCAL_MODELS.clear()
load_calls.clear(); router_calls.clear()
os.environ["LONGRUN_OFFLINE"]="1"
vecs, usage = E.embed_texts(["hello"], model="local:BAAI/bge-m3")
check("D1 offline killswitch precedes local load", vecs is None and "offline" in str(usage.get("error") or "") and load_calls==[] and router_calls==[], (vecs,usage,load_calls,router_calls))
os.environ.pop("LONGRUN_OFFLINE", None)

# E: source shape — local branch exists, provider path preserved
src = open(os.path.join(REPO,"src/longrun/model/embed.py"),encoding="utf-8").read()
check("E1 local: branch present before provider resolve", "_embed_local" in src and "local:" in src)
check("E2 provider HTTP path preserved", "providers.resolve(ref)" in src and "_post(base" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
