# Try it without a camera

The recordings here let you run the whole app, dashboard included, on any computer with
Python 3.11 or newer:

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m people_counter run --config samples/checkout.yaml
```

Then open http://localhost:8080. Any sample below works the same way. Recordings loop,
have no video (the dashboard draws the boxes on a blank frame), and keep their history
in `samples/data/`, which git ignores.

## The samples

Recorded detections for testing without a camera. A recording holds the boxes and
confidences the Hailo-8 produced for each frame, never pixels, so these files are
safe to share. Everything after inference (tracking, regions, history, MQTT, the
dashboard) runs on them exactly as it does on a Tendryl.

| Sample | What it is | Expected counts |
|---|---|---|
| `lobby` | Lobby or open space, 4 min. People cross, wait and meet. | Peak 5 in view, 9 different people |
| `checkout` | Two queue areas with a 5 s minimum dwell, 3 min. Passers-by cross both. | 3 people queue at each checkout; the 3 passers-by never count |
| `entrance` | A doorway region with no dwell, 2 min. Ten people walk through, two side by side. | 10 people through the door |
| `office-walk` | **Real** Hailo-8 output from a Tendryl at desk height, 2 min, one or two people. | At most 2 in view (a baseline, not exact truth) |

The synthetic samples come from scripted paths, so their true counts are known
exactly: [`expected.json`](expected.json) has the count of every series at
checkpoints every 5 seconds, and how many different people each series should
see.

## Check the counts

```bash
.venv/bin/pytest tests/test_samples.py
```

This replays every sample and fails if any checkpoint or unique-people total is
off. Run it after changing the tracker or an analytics module.

## Record your own

On a camera, record a scene while it counts, then replay it anywhere:

```bash
.venv/bin/python -m people_counter run --record my-scene.jsonl
.venv/bin/python -m people_counter run --source replay --uri my-scene.jsonl --print
```

Attach a recording to a bug report to show exactly what the counter saw.

## Regenerate the synthetic samples

The scenarios are scripted in [`scripts/make_samples.py`](../scripts/make_samples.py).
After editing them:

```bash
.venv/bin/python scripts/make_samples.py
```
