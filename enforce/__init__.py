"""aodl-enforce: the `kanban_pre_claim` half of hermes-aodl, for the home the kanban dispatcher runs in.

It loads this checkout's aodl_flow under a private package name (so a profile's `aodl` plugin from another checkout,
loaded in the same gateway process, can never shadow it), registers nothing but the dispatcher hook, and is inert
for any card without an AODL contract (see aodl_flow/enforce.py).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

PKG = "aodl_flow_enforce_plugin"
SRC = Path(__file__).resolve().parent.parent / "aodl_flow"


def _load():
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]  # a plugin reload must pick up new code, not the cached copy
    spec = importlib.util.spec_from_file_location(PKG, SRC / "__init__.py", submodule_search_locations=[str(SRC)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module(f"{PKG}.enforce")


def register(ctx) -> None:
    ctx.register_hook("kanban_pre_claim", _load().pre_claim)
