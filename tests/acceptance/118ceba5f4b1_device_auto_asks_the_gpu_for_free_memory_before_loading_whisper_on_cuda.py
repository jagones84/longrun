#!/usr/bin/env python3
"""118ceba5f4b1 — `device=auto` must ask the GPU for FREE memory before committing
to CUDA, because a busy GPU makes the whisper load take MINUTES.

THE CASE (operator, 2026-12-18: "Adesso non sta funzionando piu la trascrizione").
MEASURED on this box: with another process holding 23.6 GB of the GB10,
`whisper.load_model(large-v3-turbo, device="cuda")` did NOT fail fast — the same 1 s
clip took 258.3 s end to end, while on a free GPU the child is ready in 4.9 s and
answers in 0.0 s. `torch.cuda.is_available()` answers "a CUDA device exists", never
"it has room", so `device=auto` walked into the busy GPU every time.

THE FIX: `_cuda_has_headroom(torch, model)` compares the FREE bytes to the weights size
× a headroom factor and answers False when the model does not fit, so `device=auto`
resolves to CPU (and then to the CPU-sized model) WITHOUT ever calling the big load.

Run: python3 tests/acceptance/118ceba5f4b1_device_auto_asks_the_gpu_for_free_memory_before_loading_whisper_on_cuda.py
"""
import io
import json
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


from longrun.util import stt_worker  # noqa: E402

_has = hasattr(stt_worker, "_cuda_has_headroom")
check("A1 the headroom probe exists", _has)
if not _has:
    print("\n118ceba5f4b1: %d/%d PASS" % (sum(RESULTS), len(RESULTS) + 10))
    sys.exit(1)          # a MISSING probe is the failure: report it, never crash

# ---- B) the probe itself: free memory vs the weights ---------------------------
class FakeCuda:
    def __init__(self, free):
        self.free = free

    def is_available(self):
        return True

    def mem_get_info(self):
        if self.free is None:
            raise RuntimeError("mem_get_info unsupported")
        return (self.free, self.free)


class FakeTorch:
    def __init__(self, free):
        self.cuda = FakeCuda(free)


# a real file stands in for the weights: 1 MB, so the need is 1 MB * overhead
tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_weights_probe.bin")
with open(tmp, "wb") as f:
    f.write(b"\0" * (1024 * 1024))

try:
    check("B1 a GPU with plenty of free memory keeps CUDA",
          stt_worker._cuda_has_headroom(FakeTorch(64 * 1024 ** 3), tmp) is True)
    check("B2 a GPU too full for the weights answers False (go to CPU)",
          stt_worker._cuda_has_headroom(FakeTorch(1024), tmp) is False)
    check("B3 the check uses a HEADROOM factor over the weights size",
          stt_worker._cuda_has_headroom(FakeTorch(int(1024 * 1024 * 1.1)), tmp) is False
          and stt_worker._cuda_has_headroom(FakeTorch(int(1024 * 1024 * 2.0)), tmp) is True)
    check("B4 an unjudgeable probe (no mem_get_info) still allows CUDA",
          stt_worker._cuda_has_headroom(FakeTorch(None), tmp) is True)
    check("B5 an unknown weights path still allows CUDA",
          stt_worker._cuda_has_headroom(FakeTorch(1024), "/nonexistent/weights.pt") is True)
finally:
    try:
        os.unlink(tmp)
    except OSError:
        pass

# ---- C) drive the REAL stt_worker_main: a BUSY gpu must not be loaded on --------
loads = []


class FakeModel:
    def transcribe(self, wav, **opts):
        return {"text": "ok"}


def load_model(name, device="cpu"):
    loads.append((name, device))
    return FakeModel()


fake_whisper = types.ModuleType("whisper")
fake_whisper.load_model = load_model

fake_torch_mod = types.ModuleType("torch")


class _BusyCuda:
    @staticmethod
    def is_available():
        return True

    @staticmethod
    def mem_get_info():
        # 1 MB free vs a 1 MB weights file x the headroom factor: does not fit
        return (1024 ** 2, 130 * 1024 ** 3)


fake_torch_mod.cuda = _BusyCuda

real = {k: sys.modules.get(k) for k in ("whisper", "torch")}
sys.modules["whisper"] = fake_whisper
sys.modules["torch"] = fake_torch_mod

# the child is given a REAL weights file: the headroom probe judges a real size, so a
# fake path would (correctly) be unjudgeable and CUDA would be allowed.
real_weights = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_weights_busy.bin")
with open(real_weights, "wb") as _f:
    _f.write(b"\0" * (1024 * 1024))

replies = []
old_stdout, old_stdin = sys.stdout, sys.stdin


class _Cap(io.StringIO):
    def write(self, s):
        replies.append(s)
        return len(s)


try:
    sys.stdout = _Cap()
    sys.stdin = io.StringIO("")
    stt_worker.stt_worker_main(["--child", "--model", real_weights,
                                "--device", "auto"])
finally:
    sys.stdout, sys.stdin = old_stdout, old_stdin
    try:
        os.unlink(real_weights)
    except OSError:
        pass
    for k, v in real.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v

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

check("C1 the child reported ready on a BUSY gpu", ready is not None, replies[:200])
check("C2 it never called load_model with device='cuda' on a busy gpu",
      all(d != "cuda" for _n, d in loads), loads)
check("C3 it loaded on cpu directly", bool(loads) and loads[0][1] == "cpu", loads)
check("C4 with no CUDA headroom the requested BIG model is not loaded on cpu either",
      bool(loads) and os.path.basename(loads[0][0]).replace(".pt", "") == "small", loads)
check("C5 the ready reply says device=cpu", ready and ready.get("device") == "cpu", ready)

print()
print("118ceba5f4b1: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if RESULTS and all(RESULTS) else 1)
