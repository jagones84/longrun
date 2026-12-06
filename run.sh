#!/usr/bin/env bash
# Longrun launcher (Linux/macOS) — WebUI + API (+ mobile if --host 0.0.0.0).
# Mirrors run.ps1: check the interpreter, check the ONE required dependency, run.
cd "$(dirname "$0")" || exit 1

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "Longrun: Python 3 not found on PATH. Install Python 3.10+ first." >&2
  echo "  https://www.python.org/downloads/  (or your distro's python3 package)" >&2
  exit 127
fi

# Python >= 3.10 is the runtime floor. Without this check an older python3 died
# with a SyntaxError deep in the import instead of a message the user can act on.
if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
  echo "Longrun requires Python 3.10 or newer; '$PY' reports $("$PY" --version 2>&1)." >&2
  exit 2
fi

# The CORE needs ONLY PyYAML. `requirements.txt` lists OPTIONAL extras (docling,
# markitdown, sentence-transformers) that unlock document ingestion and semantic
# search; the app runs without them. Fail with the exact install command instead
# of an ImportError traceback.
if ! "$PY" -c 'import yaml' 2>/dev/null; then
  echo "Longrun: PyYAML is not installed for '$PY' (the only required dependency)." >&2
  echo "  Debian/Ubuntu : sudo apt install -y python3-yaml" >&2
  echo "  Fedora/RHEL   : sudo dnf install -y python3-pyyaml" >&2
  echo "  any (pip)     : $PY -m pip install --user PyYAML" >&2
  echo "  Optional extras (docling, markitdown, sentence-transformers) are NOT required:" >&2
  echo "                  $PY -m pip install -r requirements.txt" >&2
  exit 3
fi

exec python3 server.py "$@"
