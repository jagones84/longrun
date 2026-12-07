#!/usr/bin/env python3
"""9f5596ac9596 — README quickstarts give accurate, ordered setup steps.

Guards the first-run path users follow: one PowerShell launcher command, automatic
required-dependency bootstrap, browser launch, provider examples, no private
machine addresses, and optional MCP/skill setup instructions.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


README = read("README.md")
LAUNCHER = read("run.ps1")
PROVIDERS = read("config", "providers.yaml")
ROUTING = read("config", "routing.yaml")
COMPACTION = read("config", "compaction.yaml")
KEYS = read("src", "longrun", "model", "keys.py")
SERVICE = read("deploy", "longrun.service")
SKILLS = read("src", "longrun", "memory", "skills.py")
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ.pop("LONGRUN_SKILLS_LOCAL_DIR", None)
from longrun.memory import skills as skill_store  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


start = README.split("## Quick start: Windows", 1)[1].split("## What Longrun does", 1)[0]
linux = README.split("## Quick start: Linux", 1)[1].split("## Model setup", 1)[0]
install = README.split("## Model setup", 1)[1].split("## Secrets and local settings", 1)[0]
guide = start + linux + install + README
check("A1 Windows quick start uses the policy-bypass launcher and one URL",
      "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\\run.ps1" in start
      and "http://127.0.0.1:8790/" in start
      and "run.sh" not in start)
check("A2 Windows launcher installs the required dependency and opens the UI",
      "pip install --user PyYAML" in LAUNCHER
      and "-m pip show PyYAML" in LAUNCHER
      and "--version" in LAUNCHER
      and " -c " not in LAUNCHER
      and "Start-Process" in LAUNCHER)
check("A3 DGX quick start confirms ARM64 and installs distro PyYAML",
      "uname -m" in linux and "aarch64" in linux and "python3-yaml" in linux)
common_setup_links = (
    "[Model setup](#model-setup)",
    "[Secrets and local settings](#secrets-and-local-settings)",
    "[MCP servers and skills](#optional-mcp-servers-and-skills)",
    "[remote access](#remote-access)",
    "[document extraction](#optional-document-extraction)",
    "[sandbox](#sandbox)",
)
linux_setup_links = common_setup_links + ("[Linux service](#optional-linux-service)",)
setup_headings = (
    "## Model setup",
    "### Secrets and local settings",
    "### Optional: MCP servers and skills",
    "### Remote access",
    "### Optional Linux service",
    "### Optional document extraction",
    "### Sandbox",
)
check("A4 Windows quick start links to full setup and optional instructions",
      all(link in start for link in common_setup_links)
      and all(heading in README for heading in setup_headings))
check("A5 Linux quick start links to full setup and optional instructions",
      all(link in linux for link in linux_setup_links)
      and all(heading in README for heading in setup_headings))

check("B1 OpenRouter account and API-key destination are linked",
      "https://openrouter.ai/" in README
      and "https://openrouter.ai/settings/keys" in README
      and "OPENROUTER_API_KEY" in README
      and "Settings" in README and "Keys" in README)
check("B2 README distinguishes server token from provider API key",
      "first-run panel" in guide.lower()
      and "OPENROUTER_API_KEY" in guide
      and "LONGRUN_TOKEN" in guide
      and "protects Longrun" in guide
      and "provider keys authorize" in guide)
check("B3 README names the physical ignored key file",
      'os.path.join(REPO, ".env")' in KEYS and ".env" in read(".gitignore")
      and "<repository>/.env" in guide)

# 2026-11-18 (round 102c): 420fdd24 removed `openrouter/auto` (and the gpt-4o-mini
# line made the README name a model the shipped provider LIST does not offer). The
# subject is "the model the README names is selectable from the shipped list, and no
# default is claimed" — so the id is DERIVED from providers.yaml, never hardcoded.
import re as _re
_or_ids = _re.findall(r'\{id: "?([A-Za-z0-9_.\-/:~]+)"?', PROVIDERS.split("id: openrouter", 1)[1])
_named = [i for i in _or_ids if ("openrouter:" + i) in guide]
check("C1 README names a model the shipped OpenRouter LIST offers, no default claimed",
      bool(_named)
      and "openrouter:openrouter/auto" not in README
      # The shipped routing names EXPLICIT cloud refs and no local alias pattern
      # (JAG-455: a `pattern: qwen` default put every role on the local GPU, which
      # then 400s when the router has no qwen loaded). The README must not
      # advertise a default either.
      and "pattern:" not in ROUTING
      and "model: openrouter:" in ROUTING
      and "pattern: qwen" not in README)
check("C2 README omits machine-specific role and compaction defaults",
      # cf924a25168d: the shipped routing names the two AUTHORIZED refs (the cost lock) and
      # no machine-specific alias; the README must not advertise a default either.
      "deepseek:deepseek-flash" in ROUTING
      and "openrouter:z-ai/glm-5.3-flash" in ROUTING
      and "allowed_models" in ROUTING
      and "trigger_pct: 70" in COMPACTION
      and all(ref not in README for ref in (
          "deepseek:deepseek-flash",
          "openrouter:z-ai/glm-5.3-flash",
          "70% context, target 30%")))

check("D1 MCP is optional and has a UI catalog setup path",
      "Settings" in guide and "MCP" in guide and "npx" in guide
      and "GITHUB_TOKEN" in guide and "mcp_clients.local.json" in guide
      and "MCP JSON" in guide and "Streamable HTTP" in guide
      and "absolute allowed directory" in guide and "`${VARIABLE_NAME}`" in guide
      and "Click **reload**" in guide)
check("D2 skills are optional, installed from ZIP, and stored in skills/local",
      "Settings" in guide and "Skills" in guide and ".zip" in guide
      and "skills/local" in guide
      and os.path.normcase(skill_store.local_dir())
      == os.path.normcase(os.path.join(REPO, "skills", "local")))
check("E1 systemd and interactive setup use the same repo .env token source",
      "EnvironmentFile=-@REPO@/.env" in SERVICE
      and "EnvironmentFile=-%h/.config/longrun/env" not in SERVICE)
# 2026-12-07: the unit is a TEMPLATE. A concrete checkout path in the tracked file
# breaks every clone that is not in that folder, so the installer must derive the
# repo from its OWN location and substitute it.
INSTALLER = read("deploy", "install-service.sh")
check("E1b the service installer derives the checkout from its own location",
      'REPO="$(cd "$DEPLOY_DIR/.." && pwd)"' in INSTALLER
      and 'sed "s|@REPO@|$REPO|g"' in INSTALLER)
# E2 (2026-12-02): the service must read the bearer from the EnvironmentFile, never as
# `--token <value>` on the ExecStart line — an argv token is exposed to every local
# `ps`/`/proc/<pid>/cmdline` (the diagnostics check `auth.token_on_cmdline` reports it).
_exec_start = next((ln for ln in SERVICE.splitlines() if ln.startswith("ExecStart=")), "")
check("E2 the service ExecStart keeps the bearer OFF the command line",
      "--token" not in _exec_start, _exec_start)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
