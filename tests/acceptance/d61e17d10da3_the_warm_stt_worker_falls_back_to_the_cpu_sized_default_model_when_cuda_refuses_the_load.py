#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a CUDA load failure must fall back to the CPU-SIZED model, not to) — pins wording/structure/call-shape in util; drift reddens it with the behaviour intact
"""d61e17d10da3 — a CUDA load failure must fall back to the CPU-SIZED model, not to
the same big model on CPU.

THE CASE (operator, 2026-12-18: "Adesso non sta funzionando piu la trascrizione almeno
prima funzionava"). MEASURED on this box: `stt_worker.py` resolved `device=auto` to
cuda, `whisper.load_model("/…/large-v3-turbo.pt", device="cuda")` RAISED (the GB10 was
busy with another process holding 23.6 GB), and the fallback retried THE SAME model
on CPU:

    large-v3-turbo on CPU -> load 31.9 s, first utterance 118.6 s
    small          on CPU -> load 18.3 s, first utterance    0.0 s

So the mic went from "works" to "hangs two minutes". The module ALREADY says
`voice.default_model_name(cuda=False) == "small"` — the CPU default exists and the
fallback simply ignored it: it kept the CUDA model name it had just been given.

THE FIX: on a CUDA load failure the child retries with the CPU default from
`voice.default_model_name(cuda=False)`, and the `ready` reply carries the device AND
model it really ended up with (so the parent and `/api/voice/status` can tell the
operator what is actually running, instead of assuming the request was honoured).

Run: python3 tests/acceptance/d61e17d10da3_the_warm_stt_worker_falls_back_to_the_cpu_sized_default_model_when_cuda_refuses_the_load.py
"""
import io
import os
import sys
import types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(os.path.join(REPO, "src", "longrun", "util", "stt_worker.py"),
           encoding="utf-8").read()

# ---- A) the source says so: the CPU retry asks for the CPU default -------------
check("A1 the CUDA failure path exists",
      'whisper.load_model(model, device=device)' in src and 'device="cpu"' in src)
check("A2 the CPU retry asks voice.default_model_name(cuda=False)",
      "default_model_name(cuda=False)" in src)
check("A3 a broken voice import still lands on a small model, never the CUDA one",
      'used = "small"' in src)

# ---- B) drive the REAL stt_worker_main with a fake whisper/torch --------------
calls = []


class FakeModel:
    def transcribe(self, wav, **opts):
        return {"text": "ok"}


def load_model(name, device="cpu"):
    calls.append((name, device))
    if device == "cuda":
        raise RuntimeError("CUDA out of memory")
    return FakeModel()


fake_whisper = types.ModuleType("whisper")
fake_whisper.load_model = load_model

fake_torch = types.ModuleType("torch")
fake_torch.cuda = types.SimpleNamespace(is_available=lambda: True)

real_modules = {k: sys.modules.get(k) for k in ("whisper", "torch")}
sys.modules["whisper"] = fake_whisper
sys.modules["torch"] = fake_torch

from longrun.util import stt_worker  # noqa: E402

replies = []
old_stdout = sys.stdout
old_stdin = sys.stdin


class _Cap(io.StringIO):
    def write(self, s):
        replies.append(s)
        return len(s)


try:
    sys.stdout = _Cap()
    sys.stdin = io.StringIO("")          # EOF right away: the child just reports ready
    stt_worker.stt_worker_main(["--child", "--model", "/fake/large-v3-turbo.pt",
                                "--device", "auto"])
finally:
    sys.stdout = old_stdout
    sys.stdin = old_stdin
    for k, v in real_modules.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v

import json  # noqa: E402

ready = None
for chunk in replies:
    for line in chunk.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("ready"):
                ready = msg

check("B1 the child reported ready", ready is not None, replies[:200])
check("B2 it first tried CUDA with the requested model",
      bool(calls) and calls[0][1] == "cuda" and calls[0][0].endswith("large-v3-turbo.pt"),
      calls)
check("B3 after the CUDA failure it retried on CPU", len(calls) >= 2 and calls[1][1] == "cpu",
      calls)
check("B4 the CPU retry used the CPU-SIZED default, not the CUDA model",
      len(calls) >= 2 and os.path.basename(calls[1][0]).replace(".pt", "") == "small",
      calls)
check("B5 the ready reply names the device it really used", ready and ready.get("device") == "cpu",
      ready)
check("B6 the ready reply names the model it really used",
      len(calls) >= 2 and bool(ready) and ready.get("model") == calls[1][0], ready)
check("B7 the downgrade is VISIBLE, not silent (fallback flag + requested model)",
      bool(ready) and ready.get("fallback") is True
      and ready.get("requested_model") == "/fake/large-v3-turbo.pt", ready)

print()
print("d61e17d10da3: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
