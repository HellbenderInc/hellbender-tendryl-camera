# Adding an analytics module

An analytics module turns the tracked people in each frame into numbers. The two
built-in modules, `counter` (people in view) and `regions` (people in each region),
are written exactly the way your own would be. A new module is **one folder and one
config entry**, with no changes to the pipeline.

## What a module gets and gives

Every frame (30 times a second on a Tendryl), each module's `update()` receives a
`TrackedFrame`:

| Field | Meaning |
|---|---|
| `frame.timestamp` | Unix time of the frame |
| `frame.frame_size` | `(width, height)` in pixels |
| `frame.people` | the people currently counted, each a `TrackedPerson` |
| `person.track_id` | an ID that stays the same while the tracker follows them (IDs restart daily) |
| `person.bbox` | `x1, y1, x2, y2` in frame pixels |
| `person.ground_point` | `(x, y)` of their feet: the bottom-centre of the box |
| `person.confidence` | the detector's score |

A module reports **series**: named whole numbers such as `{"lingering": 2}`. For
every series, with no extra code, the app:

- stores the average, peak and number of different people per minute in the history
  database (charts, `/api/chart?series=<name>`, CSV export)
- publishes it over MQTT, under `other` in the `counts` payload
- includes it in `/api/state` and `people_counter status`

## Example: people who linger

This module counts people who have been in view for at least a minute. Create
`people_counter/analytics/lingering/__init__.py`:

```python
"""Lingering: people who have been in view for at least ``min_s`` seconds."""

from __future__ import annotations

from typing import Any

from people_counter.analytics.base import AnalyticsModule, register
from people_counter.core.types import TrackedFrame


@register
class Lingering(AnalyticsModule):
    name = "lingering"  # the key under `analytics:` in the config file

    def __init__(self, config, options) -> None:
        super().__init__(config, options)
        self.min_s = float(options.get("min_s", 60))
        self._first_seen: dict[int, float] = {}  # track ID -> when we first saw them
        self._lingering: set[int] = set()

    @classmethod
    def validate_options(cls, options: dict[str, Any]) -> list[str]:
        problems = [f"unknown option '{k}' (available: min_s)" for k in options if k != "min_s"]
        min_s = options.get("min_s", 60)
        if not isinstance(min_s, int | float) or isinstance(min_s, bool) or min_s <= 0:
            problems.append("min_s must be a number of seconds > 0")
        return problems

    def update(self, frame: TrackedFrame) -> None:
        in_view = {p.track_id for p in frame.people}
        # Forget people who have left, so the dict doesn't grow all day.
        self._first_seen = {tid: t for tid, t in self._first_seen.items() if tid in in_view}
        for tid in in_view:
            self._first_seen.setdefault(tid, frame.timestamp)
        self._lingering = {
            tid for tid, t in self._first_seen.items() if frame.timestamp - t >= self.min_s
        }

    def series(self) -> dict[str, int]:
        return {"lingering": len(self._lingering)}

    def members(self) -> dict[str, set[int]]:
        return {"lingering": self._lingering}  # optional: enables unique-people history
```

Turn it on in `config.yaml`. List every module you want; the ones you leave out don't
run:

```yaml
analytics:
  counter: {}
  regions: {}
  lingering: {min_s: 60}
```

The running service reloads the config and starts the module. A typo in its options
is reported like any other config mistake, with the line number:

```
config.yaml line 82 (analytics.lingering): min_s must be a number of seconds > 0
```

## Try it without a camera

Replay a sample recording through it:

```bash
.venv/bin/python -m people_counter run --config samples/lobby.yaml --print
```

after adding `lingering: {min_s: 60}` under `analytics:` in a copy of
`samples/lobby.yaml`. In the lobby sample it peaks at 3 (the person waiting by the wall
and the two people who meet).

Write a test next to the others in `tests/`: feed the module frames from
`tests/sim.py` (scripted walkers) or a recording, and assert on `series()`. See
`tests/test_regions.py` for the pattern.

## The interface

`people_counter/analytics/base.py` defines it. A module must implement:

- `update(frame)`: called for every frame, in time order. Keep it fast: it runs 30
  times a second on the camera's CPU, alongside every other module.
- `series()`: the current value of each series it reports.

and may implement:

- `validate_options(options)`: return a list of problems with its config options.
- `members()`: the track IDs counted in each series. With it, history records how many
  different people each series saw per interval, not only the average and peak.
- `state()`: extra JSON for `/api/state`, for anything that isn't a single number
  (the regions module uses it to send polygons and the IDs inside each).

## Good to know

- **Track IDs are temporary.** They restart daily, and a person who is lost by the
  tracker (hidden behind someone, say) comes back with a new ID. Don't treat an ID as
  a person's identity, and drop state for IDs that are no longer in view.
- **Use `ground_point` for "where".** It is where the person is standing, which is what
  floor areas, lines and heat maps need. The box centre moves with height and pose.
- **Use `frame.timestamp`, not the wall clock**, so recordings replay correctly.
- **No images.** Modules only ever see boxes, by design: no pixels of people reach the
  analytics layer.
- **The dashboard** shows the total and regions. Series from new modules appear in the
  API, history and MQTT straight away; to show one on a page, add it in
  `people_counter/web/app.js`.
- **Rebuilds on config change.** When the analytics or regions settings change, every
  module is recreated, so in-memory state (timers, first-seen times) starts again.
