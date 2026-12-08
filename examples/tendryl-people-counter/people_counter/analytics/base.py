"""The analytics plugin interface.

An analytics module is one folder under ``people_counter/analytics/`` that defines a
subclass of :class:`AnalyticsModule` decorated with :func:`register`. It is turned
on by adding its name under ``analytics:`` in the config file::

    analytics:
      counter: {}
      regions: {}
      my_module: {some_option: 3}

Every frame, each module receives the people currently in view (with stable track
IDs and ground-contact points) and updates its own state. Modules report
**series**: named numbers such as ``total`` or ``region:Queue A``. The app takes
care of the rest for every series, with no extra code in the module:

* history: average, peak and unique people per interval, stored in SQLite (FR-5, FR-6)
* outputs: published over MQTT (FR-23)
* the live status API and dashboard

A module that needs a different kind of output (a V2 heat map, say) can also
return extra JSON from :meth:`AnalyticsModule.state`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, ClassVar

from people_counter.config.schema import Config
from people_counter.core.types import TrackedFrame

_REGISTRY: dict[str, type[AnalyticsModule]] = {}


def register(cls: type[AnalyticsModule]) -> type[AnalyticsModule]:
    """Class decorator: make a module available under its ``name``."""
    if not getattr(cls, "name", ""):
        raise TypeError(f"{cls.__name__} must set a 'name'")
    _REGISTRY[cls.name] = cls
    return cls


def registry() -> dict[str, type[AnalyticsModule]]:
    return dict(_REGISTRY)


class AnalyticsModule(ABC):
    #: Name used in the config file and as the registry key.
    name: ClassVar[str] = ""

    def __init__(self, config: Config, options: dict[str, Any]) -> None:
        """``config`` is the whole app config (e.g. for regions); ``options`` is this
        module's own entry under ``analytics:``."""
        self.config = config
        self.options = options

    @classmethod
    def validate_options(cls, options: dict[str, Any]) -> list[str]:
        """Return a list of problems with this module's options (empty if fine)."""
        return []

    @abstractmethod
    def update(self, frame: TrackedFrame) -> None:
        """Called for every processed frame, in time order."""

    @abstractmethod
    def series(self) -> dict[str, int]:
        """Current value of each series this module reports, e.g. ``{"total": 4}``."""

    def members(self) -> dict[str, set[int]]:
        """Track IDs counted in each series right now, e.g. ``{"total": {3, 7}}``.

        Optional: history uses it to record how many different people each series
        saw per interval. Series left out get no unique count.
        """
        return {}

    def restore(self, today_total: Callable[[str], int]) -> None:  # noqa: B027 - optional hook
        """Optional: called after the module is created (at start-up and after a config
        reload) with a function giving a series' total for today from history, i.e. the
        sum over today's intervals of its ``members()`` that were new in each interval.
        Modules that keep running totals use it to carry on where they left off."""

    def state(self) -> dict[str, Any]:
        """Optional extra live state for the API/dashboard (JSON-serialisable)."""
        return {}
