#!/usr/bin/env python3
"""72dccdeabb9c — a fresh clone can be ONBOARDED: launcher guides, README points, template exists.

Operator: *"verifica che uno che clona da zero … riesce a farla funzionare … fixa
readme … template dei config files user … chiavi endpoints settings"*. Measured on
a clone booted in a venv with ONLY PyYAML: the core runs (`GET /` = 200, 219 tools
registered), so `requirements.txt`'s extras are genuinely optional. The gaps:

* `run.sh` (Linux) checked neither the interpreter nor the ONE required dependency —
  a machine without PyYAML got an ImportError traceback. It now mirrors `run.ps1`:
  a Python >= 3.10 check and a PyYAML preflight that prints the exact install
  commands, then `exec python3 server.py "$@"` (the pinned launch line).
* the README did not say plainly that the CORE is Python+PyYAML, nor where a user
  sets keys / endpoints; it now names the three things a first chat needs and
  points at `.env.template` and the provider-overlay template.
* there was no annotated template for the USER provider overlay.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/72dccdeabb9c_onboard_launcher_templates.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


RUN_SH = read("run.sh")
README = read("README.md")
TPL = os.path.join(REPO, "config", "examples", "providers.local.example.yaml")

# ---- A: the Linux launcher guides a bare machine -----------------------------
check("A1 run.sh still launches the app the pinned way",
      "exec python3 server.py" in RUN_SH)
check("A2 run.sh preflights the ONE required dependency (PyYAML)",
      "import yaml" in RUN_SH)
check("A3 run.sh checks the Python floor (3.10)",
      "version_info >= (3, 10)" in RUN_SH)
check("A4 run.sh prints an actionable install command, not a traceback",
      "apt install -y python3-yaml" in RUN_SH and "pip install --user PyYAML" in RUN_SH)

# ---- B: the user provider overlay has an annotated template ------------------
import yaml  # noqa: E402 — PyYAML is the core's one required dependency

check("B1 the provider-overlay template exists", os.path.isfile(TPL), TPL)
_parsed = None
_txt = ""
if os.path.isfile(TPL):
    with open(TPL, encoding="utf-8") as f:
        _txt = f.read()
    try:
        _parsed = yaml.safe_load(_txt)
    except Exception as exc:  # noqa: BLE001
        _parsed = "ERR:%s" % exc
check("B2 the template is valid YAML",
      isinstance(_parsed, dict), type(_parsed).__name__)
check("B3 the template carries the `providers` key (the overlay shape)",
      isinstance(_parsed, dict) and "providers" in _parsed, type(_parsed).__name__)
check("B4 the template says where it is copied to",
      "config/providers.local.yaml" in _txt)

# ---- C: the README tells a cloner what to do ---------------------------------
check("C1 README points at the overlay template",
      "config/examples/providers.local.example.yaml" in README)
check("C2 README names the secret template",
      ".env.template" in README)
check("C3 README states the core dependency plainly",
      "only Python 3.10+ and PyYAML" in README)
check("C4 README keeps the pinned Linux bootstrap (6d284df36c14)",
      "sudo apt install -y git python3 python3-yaml" in README
      and "Python 3.10+" in README and "./run.sh" in README)
check("C5 README still refuses a repo virtualenv (6d284df36c14 3c)",
      "python3 -m venv .venv" not in README and ".venv/bin/python" not in README)

print("\n---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
