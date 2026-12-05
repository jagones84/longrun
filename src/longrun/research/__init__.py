"""JAG-403b: research agent (discover + iterative summarisation + import).

The submodules are exposed as ``research.cfg`` / ``research.plan`` /
``research.run`` on FIRST ACCESS (PEP 562) instead of being imported eagerly. An
eager ``__init__`` imported ``research``, and ``research`` imports its own package
back, so the pair formed an eager import cycle (design decoupling). A lazy facade
keeps the aliases working for every caller while removing the eager edge.
"""
from __future__ import annotations

import importlib

_ALIASES = {"cfg": "researchcfg", "plan": "research", "run": "executor"}

__all__ = ["cfg", "plan", "run"]


def __getattr__(name):
    """Resolve the ``cfg`` / ``plan`` / ``run`` aliases lazily (PEP 562)."""
    sub = _ALIASES.get(name)
    if sub is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(f"{__name__}.{sub}")
    globals()[name] = mod
    return mod
