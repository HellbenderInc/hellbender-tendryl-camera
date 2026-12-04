#!/usr/bin/env python3
"""Generate the sample recordings in samples/ and their expected counts.

Each reference scenario from the requirements (lobby, checkout, entrance) is a
script of people walking or standing. From the script we know the true count at
every moment, so we write:

* ``samples/<name>.jsonl``  detections as the camera would record them (boxes only)
* ``samples/<name>.yaml``   a config that replays the recording, for the dashboard
* ``samples/expected.json`` true counts at checkpoints, and how many different
                            people each series should see in total

``tests/test_samples.py`` replays every sample and compares. Regenerate with:

    .venv/bin/python scripts/make_samples.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from sim import T0, Walker, frames, standing  # noqa: E402

from people_counter.analytics.regions.geometry import point_in_polygon  # noqa: E402
from people_counter.core.recording import frame_to_json  # noqa: E402

FPS = 15  # half the camera's rate keeps the files small; the tracker is time-based
STEP = 0.1  # ground-truth resolution, seconds
STABLE_S = 1.5  # a checkpoint is used only if the truth is unchanged this long either side

SCENARIOS: dict[str, dict] = {
    "lobby": {
        "about": "Lobby or open space: people cross, wait and meet over 4 minutes. "
        "The operator wants the count through the day and its peak.",
        "duration": 240,
        "regions": [],
        "walkers": [
            standing(300, 820, 0, 150),  # waits by the wall
            Walker([(10, 80, 900), (45, 1840, 880)]),  # crosses left to right
            Walker([(20, 1840, 620), (60, 80, 640)]),  # crosses right to left
            Walker([(30, 900, 1070), (50, 950, 520), (70, 950, 520), (95, 1500, 1070)]),
            standing(1000, 700, 65, 180),  # meets someone
            standing(1120, 720, 70, 175),
            Walker([(100, 80, 1000), (150, 1840, 980)]),
            Walker([(130, 1700, 400), (190, 300, 450)]),
            Walker([(160, 600, 1070), (200, 1400, 500), (230, 1840, 520)]),
        ],
    },
    "checkout": {
        "about": "Checkout or food stall: two queue areas with a 5 s minimum dwell. "
        "People join and leave the queues; passers-by cross both without counting.",
        "duration": 180,
        "regions": [
            {
                "name": "Checkout 1",
                "polygon": [[100, 400], [500, 400], [500, 1060], [100, 1060]],
                "min_dwell_s": 5,
            },
            {
                "name": "Checkout 2",
                "polygon": [[900, 400], [1300, 400], [1300, 1060], [900, 1060]],
                "min_dwell_s": 5,
            },
        ],
        "walkers": [
            standing(300, 600, 0, 70),
            standing(300, 800, 0, 110),
            standing(300, 1000, 20, 150),
            standing(1100, 700, 0, 90),
            standing(1100, 950, 40, 170),
            # Joins queue 2 after walking up, then leaves the frame.
            Walker([(95, 1800, 1000), (105, 1100, 800), (140, 1100, 800), (150, 1800, 600)]),
            # Passers-by cross both queue areas in about 12 s.
            Walker([(5, 40, 900), (17, 1880, 900)]),
            Walker([(60, 1880, 450), (72, 40, 450)]),
            Walker([(120, 40, 1050), (133, 1880, 1050)]),
        ],
    },
    "entrance": {
        "about": "Entrance: one region over a doorway with no minimum dwell, counting "
        "everyone inside it. Ten people walk through over 2 minutes, two side by side.",
        "duration": 120,
        "regions": [
            {"name": "Door", "polygon": [[800, 600], [1100, 600], [1100, 1000], [800, 1000]]},
        ],
        "walkers": [
            *[Walker([(t, 950, 1075), (t + 4, 950, 500)]) for t in (2, 14, 26, 38, 50, 62, 74)],
            Walker([(86, 880, 1075), (90, 880, 500)]),  # a pair, side by side
            Walker([(86, 1020, 1075), (90, 1020, 500)]),
            Walker([(100, 950, 500), (104, 950, 1075)]),  # someone walks out
        ],
    },
}


def truth_series(scn: dict, t: float) -> dict[str, int]:
    """The true value of every series at time t (seconds from the start)."""
    present = [w for w in scn["walkers"] if w.foot_at(t) is not None]
    values = {"total": len(present)}
    if scn["regions"]:
        in_any = set()
        for r in scn["regions"]:
            n = 0
            for i, w in enumerate(present):
                if not point_in_polygon(w.foot_at(t), r["polygon"]):
                    continue
                in_any.add(i)
                # Dwell: how long this person has been inside without a break.
                since = t
                while since - STEP >= 0:
                    foot = w.foot_at(since - STEP)
                    if foot is None or not point_in_polygon(foot, r["polygon"]):
                        break
                    since -= STEP
                if t - since >= r.get("min_dwell_s", 0) - 1e-9:
                    n += 1
            values[f"region:{r['name']}"] = n
        values["outside"] = len(present) - len(in_any)
    return values


def checkpoints(scn: dict) -> list[dict]:
    out = []
    t = 3.0
    while t <= scn["duration"] - STABLE_S:
        now = truth_series(scn, t)
        k = round(STABLE_S / STEP)
        if all(truth_series(scn, t + d * STEP) == now for d in range(-k, k + 1)):
            out.append({"t": t, "counts": now})
        t += 5.0
    return out


def unique_people(scn: dict) -> dict[str, int]:
    """How many different people each series counts at some point."""
    seen: dict[str, set[int]] = {}
    t = 0.0
    while t <= scn["duration"]:
        present = {i: w for i, w in enumerate(scn["walkers"]) if w.foot_at(t) is not None}
        values = truth_series(scn, t)
        seen.setdefault("total", set()).update(present)
        for r in scn["regions"]:
            name = f"region:{r['name']}"
            if values[name]:
                # Attribute the count to whoever has been inside long enough.
                for i, w in present.items():
                    single = {**scn, "walkers": [w]}
                    if truth_series(single, t)[name]:
                        seen.setdefault(name, set()).add(i)
        t += STEP
    return {s: len(ids) for s, ids in sorted(seen.items())}


def config_yaml(name: str, scn: dict) -> str:
    lines = [
        f"# Sample: {name}. {scn['about']}",
        "#",
        f"#   .venv/bin/python -m people_counter run --config samples/{name}.yaml",
        "#",
        "# then open http://localhost:8080. Replays detections recorded in the same",
        "# format the camera uses, with no camera or Hailo needed.",
        "camera:",
        "  source: replay",
        f"  uri: {name}.jsonl",
        "  loop: true",
        "tracker:",
        "  id_reset_hour: -1",
        "history:",
        f"  database: data/{name}.db",
        "web:",
        f"  name: Sample · {name}",
    ]
    if scn["regions"]:
        lines.append("regions:")
        for r in scn["regions"]:
            pts = ", ".join(f"[{x}, {y}]" for x, y in r["polygon"])
            lines.append(f"  - name: {r['name']}")
            lines.append(f"    polygon: [{pts}]")
            if r.get("min_dwell_s"):
                lines.append(f"    min_dwell_s: {r['min_dwell_s']}")
    else:
        lines.append("regions: []")
    return "\n".join(lines) + "\n"


def main() -> None:
    out = ROOT / "samples"
    out.mkdir(exist_ok=True)
    expected = {}
    for name, scn in SCENARIOS.items():
        stream = frames(
            scn["walkers"], scn["duration"], fps=FPS, jitter_px=4, drop_rate=0.04, seed=7
        )
        with open(out / f"{name}.jsonl", "w", encoding="utf-8") as fh:
            for f in stream:
                fh.write(frame_to_json(f) + "\n")
        (out / f"{name}.yaml").write_text(config_yaml(name, scn))
        cps = checkpoints(scn)
        expected[name] = {
            "about": scn["about"],
            "start": T0,
            "duration_s": scn["duration"],
            "unique_people": unique_people(scn),
            "checkpoints": cps,
        }
        print(f"{name}: {len(cps)} checkpoints, unique {expected[name]['unique_people']}")
    (out / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")


if __name__ == "__main__":
    main()
