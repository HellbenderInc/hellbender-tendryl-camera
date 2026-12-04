"""Analytics modules. Each subpackage registers itself on import; see base.py."""

from __future__ import annotations

import importlib
import pkgutil

from people_counter.analytics.base import AnalyticsModule, register, registry

_loaded = False


def available_modules() -> dict[str, type[AnalyticsModule]]:
    """Import every subpackage once so its module registers itself, then list them."""
    global _loaded
    if not _loaded:
        for info in pkgutil.iter_modules(__path__):
            if info.ispkg:
                importlib.import_module(f"{__name__}.{info.name}")
        _loaded = True
    return registry()


__all__ = ["AnalyticsModule", "available_modules", "register"]
