"""End-to-end checks of the three reference scenarios from the requirements.

Synthetic detections go through the real tracker, analytics modules and history
aggregation, exactly as on the camera, minus the camera and the Hailo.
"""

from sim import T0, Walker, frames, standing

from people_counter.config import parse_config
from people_counter.core.recording import Recorder, ReplaySource, read_recording
from people_counter.engine import Engine
from people_counter.history import HistoryStore


def engine_for(yaml_text: str) -> tuple[Engine, HistoryStore]:
    config = parse_config(yaml_text, check_files=False)
    store = HistoryStore(":memory:")
    return Engine(config, store), store


def counts_at(engine: Engine, stream, times: list[float]) -> dict[float, dict[str, int]]:
    """Run the stream; record the engine's series at the given offsets (seconds)."""
    want = sorted(times)
    seen = {}
    for f in stream:
        engine.process(f)
        while want and f.timestamp - T0 >= want[0]:
            seen[want.pop(0)] = engine.series()
    return seen


def test_lobby_peak_and_average_over_the_day():
    engine, store = engine_for("tracker:\n  id_reset_hour: -1\n")
    walkers = [
        standing(300, 800, 0, 120),  # someone waiting for 2 minutes
        Walker([(10, 100, 900), (50, 1800, 900)]),  # crosses the lobby
        Walker([(20, 1800, 600), (60, 100, 600)]),
        standing(1000, 700, 65, 110),
    ]
    snap = counts_at(engine, frames(walkers, 125, jitter_px=3, drop_rate=0.03), [5, 30, 70, 122])
    engine.close()
    assert snap[5]["total"] == 1
    assert snap[30]["total"] == 3
    assert snap[70]["total"] == 2
    assert snap[122]["total"] == 0

    rows = [r for r in store.query(0) if r.series == "total"]
    assert max(r.peak for r in rows) == 3
    assert len(rows) >= 2  # spans multiple 60 s intervals


CHECKOUT = """\
tracker: {id_reset_hour: -1}
regions:
  - name: Checkout 1
    polygon: [[100, 400], [500, 400], [500, 1060], [100, 1060]]
    min_dwell_s: 5
  - name: Checkout 2
    polygon: [[900, 400], [1300, 400], [1300, 1060], [900, 1060]]
    min_dwell_s: 5
"""


def test_checkout_queues_count_waiting_people_not_passers_by():
    engine, store = engine_for(CHECKOUT)
    walkers = [
        # Queue 1: three people waiting; the third joins at t=20.
        standing(300, 600, 0, 60),
        standing(300, 800, 0, 60),
        standing(300, 1000, 20, 60),
        # Queue 2: one person waiting.
        standing(1100, 700, 0, 60),
        # A passer-by walks across both queue areas in 12 s.
        Walker([(5, 50, 900), (17, 1850, 900)]),
    ]
    snap = counts_at(engine, frames(walkers, 60, jitter_px=3, drop_rate=0.02), [3, 12, 22, 30])
    assert snap[3]["region:Checkout 1"] == 0  # nobody has waited 5 s yet
    # At t=12 the passer-by is mid-walk, inside or between the queue areas, but not counted.
    assert snap[12]["total"] == 4  # 3 waiting + the passer-by (the 3rd queuer arrives at t=20)
    assert snap[12]["region:Checkout 1"] == 2
    assert snap[12]["region:Checkout 2"] == 1
    assert snap[22]["region:Checkout 1"] == 2  # third person not yet 5 s in the queue
    assert snap[30]["region:Checkout 1"] == 3
    assert snap[30]["region:Checkout 2"] == 1
    # The passer-by never reached 5 s in either region.
    engine.close()
    peaks = {r.series: r.peak for r in store.query(0) if r.ts_start == int(T0 // 60) * 60}
    assert peaks["region:Checkout 2"] == 1


def test_entrance_counts_everyone_inside_immediately():
    engine, _ = engine_for(
        "tracker: {id_reset_hour: -1}\n"
        "regions:\n"
        "  - name: Door\n"
        "    polygon: [[800, 600], [1100, 600], [1100, 1000], [800, 1000]]\n"
    )
    # Two people walk through the doorway area one after the other.
    walkers = [
        Walker([(0, 950, 1075), (4, 950, 500)]),
        Walker([(6, 950, 1075), (10, 950, 500)]),
    ]
    snap = counts_at(engine, frames(walkers, 12), [0.3, 2, 5, 8, 11])
    assert snap[0.3]["total"] == 1
    assert snap[0.3]["region:Door"] == 0  # feet still below the region
    assert snap[2]["region:Door"] == 1
    assert snap[5]["region:Door"] == 0
    assert snap[8]["region:Door"] == 1
    assert snap[11]["total"] == 0


def test_recording_round_trip_gives_identical_counts(tmp_path):
    walkers = [Walker([(0, 100, 900), (8, 1800, 700)]), standing(600, 800, 1, 7)]
    original = list(frames(walkers, 8, jitter_px=2))

    path = tmp_path / "rec.jsonl"
    rec = Recorder(path)
    for f in original:
        rec.write(f)
    rec.close()
    assert len(list(read_recording(path))) == len(original)

    a, _ = engine_for("tracker: {id_reset_hour: -1}\n")
    b, _ = engine_for("tracker: {id_reset_hour: -1}\n")
    series_a = [a.process(f) and a.series() for f in original]
    src = ReplaySource(str(path), loop=False, realtime=False)
    src.start()
    series_b = []
    while (f := src.get(0)) is not None:
        b.process(f)
        series_b.append(b.series())
    assert series_a == series_b
