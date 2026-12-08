"""Replay every sample in samples/ and compare with its expected counts.

The samples are the reference scenarios from the requirements, recorded in the
camera's detection format (see samples/README.md). If you change the tracker or an
analytics module, this is the test that tells you whether counting got better or
worse. To see a sample in the dashboard instead:

    .venv/bin/python -m people_counter run --config samples/checkout.yaml
"""

import json
from pathlib import Path

import pytest

from people_counter.config import load_config
from people_counter.core.recording import read_recording
from people_counter.engine import Engine
from people_counter.history import HistoryStore, bucket_rows

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
EXPECTED = json.loads((SAMPLES / "expected.json").read_text())


def replay(name: str):
    config = load_config(SAMPLES / f"{name}.yaml", check_files=False)
    store = HistoryStore(":memory:")
    engine = Engine(config, store)
    exp = EXPECTED[name]
    want = list(exp["checkpoints"])
    got = []
    for frame in read_recording(SAMPLES / f"{name}.jsonl"):
        engine.process(frame)
        while want and frame.timestamp - exp["start"] >= want[0]["t"]:
            got.append((want.pop(0), engine.series()))
    engine.close()
    return got, store


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_counts_match_at_every_checkpoint(name):
    got, _ = replay(name)
    assert got, "no checkpoints reached"
    wrong = [(cp["t"], cp["counts"], series) for cp, series in got
             if any(series.get(k) != v for k, v in cp["counts"].items())]  # fmt: skip
    assert not wrong, f"{len(wrong)}/{len(got)} checkpoints wrong, first: {wrong[0]}"


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_unique_people_per_series(name):
    exp = EXPECTED[name]
    _, store = replay(name)
    start = exp["start"]
    for series, people in exp["unique_people"].items():
        rows = store.query(start, start + exp["duration_s"] + 60, [series])
        (bucket,) = bucket_rows(rows, start, start + 3600, 3600)
        assert bucket["unique"] == people, series


def test_real_office_walk_does_not_regress():
    """A real Tendryl recording has no exact ground truth, so this is a baseline:
    at most two people were in view, and the tracker gave out 9 IDs when this was
    recorded. A tracker change that raises either number made counting worse."""
    config = load_config(SAMPLES / "office-walk.yaml", check_files=False)
    store = HistoryStore(":memory:")
    engine = Engine(config, store)
    frames = list(read_recording(SAMPLES / "office-walk.jsonl"))
    peak = 0
    for frame in frames:
        engine.process(frame)
        peak = max(peak, engine.series()["total"])
    engine.close()
    start = int(frames[0].timestamp // 3600) * 3600
    buckets = bucket_rows(store.query(0), start, frames[-1].timestamp, 3600)
    assert peak <= 2
    assert sum(b["unique"] or 0 for b in buckets) <= 9
