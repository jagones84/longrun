#!/usr/bin/env python3
"""e27abe503086 — embed and rerank honour the LONGRUN_OFFLINE killswitch.

WHY: measured 2026-12-15 on the real checkout — `tests/battery.sh` exports
LONGRUN_OFFLINE=1 for every test under the operator rule (2026-12-08) that an
offline process opens NO socket at all, and `model.providers` honours it in
reachable()/probe()/probe_model(). But `model.embed.embed_texts` never checked
it: under OFFLINE=1 it POSTed to https://openrouter.ai/api/v1/embeddings (and
could wake the local router), so battery test 03e8275521af_pdf_kb embedded its
fixture chunks with the REAL model and its global-scope assertion went red
(global_hits=3) only on a checkout whose .env carries real keys. Same leak in
`model.rerank.rerank` on the real-network path (transport=None): under
OFFLINE=1 a knowledge search called https://openrouter.ai/api/v1/rerank.

What this pins:
  A  embed_texts under OFFLINE returns no vectors, names offline as the error,
     and makes ZERO network calls (provider AND local-router fallback);
  B  embed.probe under OFFLINE fails closed with zero network calls;
  C  rerank() under OFFLINE with the real transport (None) refuses before any
     network call, while an INJECTED transport still works (the deterministic
     test seam pinned by 4cd2946873c6 is not a network path);
  D  with OFFLINE unset, embed_texts behaves exactly as before (the gate is
     the killswitch, not a behaviour change).

Run: python3 tests/acceptance/e27abe503086_embed_and_rerank_honour_longrun_offline_killswitch_no_socket.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-offline-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
for _d in ("data", "cfg", "sessions"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import embed, rerank  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- network tripwires -------------------------------------------------------
_post_calls = []
_orig_post = embed._post


def _fake_post(url, headers, model, texts, timeout):
    _post_calls.append(url)
    vecs = [[0.1, 0.2, 0.3] for _ in texts]
    return vecs, {"tokens": 3, "cost_usd": None}


embed._post = _fake_post

_transport_calls = []
_orig_transport = rerank._default_transport


def _fake_transport(url, headers, payload, timeout):
    _transport_calls.append(url)
    return 200, {"results": [{"index": 0, "relevance_score": 0.9},
                             {"index": 1, "relevance_score": 0.8}]}


rerank._default_transport = _fake_transport

EMBED_REF = "openrouter:openai/text-embedding-3-small"
RERANK_REF = "openrouter:voyageai/rerank-2.5-lite"

# --- A: embed under OFFLINE --------------------------------------------------
vecs, usage = embed.embed_texts(["hello world"], model=EMBED_REF)
check("A1 embed_texts under OFFLINE returns no vectors",
      vecs is None, (vecs, usage))
check("A2 the error names offline (last_error and usage)",
      "offline" in (embed.last_error() or "").lower()
      and "offline" in str(usage.get("error") or "").lower(),
      (embed.last_error(), usage))
check("A3 embed_texts under OFFLINE made zero network calls",
      _post_calls == [], _post_calls)

# --- B: probe under OFFLINE --------------------------------------------------
pr = embed.probe(model=EMBED_REF)
check("B1 embed.probe under OFFLINE fails closed, zero network calls",
      pr.get("ok") is False and _post_calls == [], (pr, _post_calls))

# --- C: rerank real path gated, injected transport untouched -----------------
res = rerank.rerank("query", ["doc a", "doc b"], model=RERANK_REF)
check("C1 rerank with real transport under OFFLINE refuses, naming offline",
      res.get("ok") is False and "offline" in str(res.get("error") or "").lower(),
      res)
check("C2 rerank under OFFLINE made zero real-transport calls",
      _transport_calls == [], _transport_calls)
res2 = rerank.rerank("query", ["doc a", "doc b"], model=RERANK_REF,
                     transport=_fake_transport)
check("C3 rerank with an INJECTED transport still works under OFFLINE",
      res2.get("ok") is True and len(res2.get("results") or []) == 2, res2)

# --- D: gate is the killswitch only ------------------------------------------
del os.environ["LONGRUN_OFFLINE"]
vecs2, _u2 = embed.embed_texts(["hello world"], model=EMBED_REF)
check("D1 with OFFLINE unset, embed_texts embeds as before",
      bool(vecs2) and len(_post_calls) >= 1, (vecs2, _post_calls))
os.environ["LONGRUN_OFFLINE"] = "1"

embed._post = _orig_post
rerank._default_transport = _orig_transport

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
