"""Tripwires: crossings in each direction, hysteresis, ends, totals, config."""

import time

import pytest
import sim
from sim import Walker, frames, standing

from people_counter.config import parse_config
from people_counter.config.edit import replace_shapes
from people_counter.config.loader import ConfigError
from people_counter.engine import Engine, local_midnight
from people_counter.history import HistoryStore
from people_counter.outputs.mqtt import counts_payload

# A doorway line across the middle of the frame, drawn left to right: walking down the
# picture (towards the camera) is "in".
DOOR = """\
tracker: {id_reset_hour: -1}
tripwires:
  - name: Door
    points: [[600, 600], [1300, 600]]
"""


def run(yaml_text: str, walkers, duration: float, store=None, **kw) -> Engine:
    engine = Engine(parse_config(yaml_text, check_files=False), store)
    for f in frames(walkers, duration, **kw):
        engine.process(f)
    return engine


def totals(engine: Engine) -> tuple[int, int]:
    s = engine.series()
    return s["tripwire:Door:in"], s["tripwire:Door:out"]


def test_counts_each_direction():
    walkers = [
        Walker([(0, 950, 300), (4, 950, 900)]),  # down the picture: in
        Walker([(5, 800, 300), (9, 800, 900)]),  # in
        Walker([(10, 1100, 900), (14, 1100, 300)]),  # up: out
    ]
    assert totals(run(DOOR, walkers, 16, jitter_px=3, drop_rate=0.03)) == (2, 1)


def test_line_drawn_the_other_way_swaps_directions():
    flipped = DOOR.replace("[[600, 600], [1300, 600]]", "[[1300, 600], [600, 600]]")
    walkers = [Walker([(0, 950, 300), (4, 950, 900)])]
    assert totals(run(flipped, walkers, 6)) == (0, 1)


def test_someone_standing_on_the_line_is_not_counted_repeatedly():
    # Feet jitter by ±12 px around the line for a minute.
    engine = run(DOOR, [standing(950, 600, 0, 60)], 60, jitter_px=12)
    assert totals(engine) == (0, 0)


def test_walking_around_the_end_is_not_a_crossing():
    # Passes the line's right-hand end at x=1500, 200 px beyond it.
    assert totals(run(DOOR, [Walker([(0, 1500, 300), (4, 1500, 900)])], 6)) == (0, 0)


def test_turning_back_before_the_line_is_not_a_crossing():
    walker = Walker([(0, 950, 300), (3, 950, 590), (6, 950, 300)])
    assert totals(run(DOOR, [walker], 8)) == (0, 0)


def test_there_and_back_counts_once_each_way():
    walker = Walker([(0, 950, 300), (3, 950, 900), (6, 950, 300)])
    assert totals(run(DOOR, [walker], 8)) == (1, 1)


def test_history_records_one_row_per_interval_with_the_crossings():
    store = HistoryStore(":memory:")
    walkers = [Walker([(t, 950, 300), (t + 4, 950, 900)]) for t in (0, 10, 70)]
    run(DOOR, walkers, 80, store=store).close()
    rows = [r for r in store.query(0) if r.series == "tripwire:Door:in"]
    assert [r.unique for r in rows] == [2, 1]  # 2 in the first minute, 1 in the second


@pytest.fixture
def recent(monkeypatch):
    """Make the simulated scene happen in the last few minutes, so it counts as today."""
    now = time.time()
    if now - local_midnight(now) < 600:
        pytest.skip("too close to midnight")
    monkeypatch.setattr(sim, "T0", now - 200)


def test_totals_survive_a_config_reload_and_a_restart(recent):
    store = HistoryStore(":memory:")
    walkers = [Walker([(t, 950, 300), (t + 4, 950, 900)]) for t in (0, 10, 70)]
    engine = run(DOOR, walkers, 100, store=store)
    assert totals(engine) == (3, 0)
    # A config edit rebuilds the modules, mid-interval.
    engine.reconfigure(parse_config(DOOR + "analytics: {tripwires: {margin_px: 25}}\n",
                                    check_files=False))  # fmt: skip
    assert totals(engine) == (3, 0)
    engine.close()
    # A restart starts from today's history.
    assert totals(Engine(parse_config(DOOR, check_files=False), store)) == (3, 0)


def test_tripwires_module_runs_even_if_analytics_omits_it():
    cfg = parse_config(DOOR + "analytics: {counter: {}, regions: {}}\n", check_files=False)
    assert "tripwires" in cfg.analytics


@pytest.mark.parametrize(
    "snippet, message",
    [
        ("tripwires:\n  - name: A\n    points: [[0, 0], [10, 10], [20, 20]]\n", "exactly 2 points"),
        ("tripwires:\n  - name: A\n    points: [[0, 0], [3, 3]]\n", "too close"),
        ("tripwires:\n  - name: A\n    points: [[0, 0], [3000, 10]]\n", "outside the 1920x1080"),
        ("tripwires:\n  - points: [[0, 0], [300, 10]]\n", "is required"),
        (
            "regions:\n  - name: A\n    polygon: [[0,0],[9,0],[9,9]]\n"
            "tripwires:\n  - name: A\n    points: [[0, 0], [300, 10]]\n",
            "also a region",
        ),
        ("tripwires:\n  - name: A\n    point: [[0, 0], [300, 10]]\n", "did you mean 'points'"),
        ("analytics: {tripwires: {margin_px: -1}}\n", "margin_px"),
    ],
)
def test_validation(snippet, message):
    with pytest.raises(ConfigError) as exc:
        parse_config(snippet, check_files=False)
    assert message in exc.value.format()


def test_editor_adds_tripwires_after_regions_and_keeps_the_rest():
    text = (
        "camera:\n  source: camera\n\n# Regions\nregions:\n  - name: Q\n"
        "    polygon: [[0, 0], [9, 0], [9, 9]]\n\n# Analytics\nanalytics:\n  counter: {}\n"
    )
    out = replace_shapes(
        text, tripwires=[{"name": "Door", "points": [[600.4, 600], [1300, 600]]}], is_json=False
    )
    assert out == (
        "camera:\n  source: camera\n\n# Regions\nregions:\n  - name: Q\n"
        "    polygon: [[0, 0], [9, 0], [9, 9]]\n\ntripwires:\n  - name: Door\n"
        "    points: [[600, 600], [1300, 600]]\n\n# Analytics\nanalytics:\n  counter: {}\n"
    )
    cfg = parse_config(out, check_files=False)
    assert cfg.tripwires[0].points == ((600, 600), (1300, 600))
    # Removing the last tripwire leaves an empty list; a file without any stays without.
    assert "tripwires: []" in replace_shapes(out, tripwires=[], is_json=False)
    assert "lines" not in replace_shapes(text, tripwires=[], is_json=False)


def test_mqtt_payload_groups_line_totals():
    p = counts_payload(
        0, "cam", {"total": 1, "tripwire:Front: door:in": 4, "tripwire:Front: door:out": 2}
    )
    assert p["tripwires"] == {"Front: door": {"in": 4, "out": 2}}
    assert p["other"] == {}


# -- the old name, "lines" ---------------------------------------------------------

OLD = DOOR.replace("tripwires:", "lines:")


def test_old_lines_key_still_works():
    cfg = parse_config(
        OLD + "analytics: {counter: {}, lines: {margin_px: 25}}\n", check_files=False
    )
    assert cfg.tripwires[0].name == "Door"
    assert cfg.analytics["tripwires"] == {"margin_px": 25}
    walkers = [Walker([(0, 950, 300), (4, 950, 900)])]
    assert totals(run(OLD, walkers, 6)) == (1, 0)


def test_both_names_at_once_is_an_error():
    with pytest.raises(ConfigError) as exc:
        parse_config(DOOR + "lines: []\n", check_files=False)
    assert "not both" in exc.value.format()


def test_editor_renames_an_old_lines_block():
    text = OLD + "\n# Analytics\nanalytics:\n  counter: {}\n"
    out = replace_shapes(
        text, tripwires=[{"name": "Door", "points": [[600, 600], [1300, 600]]}], is_json=False
    )
    assert "lines:" not in out
    assert "tripwires:\n  - name: Door\n" in out
    assert out.endswith("# Analytics\nanalytics:\n  counter: {}\n")
    assert parse_config(out, check_files=False).tripwires[0].name == "Door"


def test_old_line_series_in_history_are_renamed(tmp_path):
    import sqlite3

    path = tmp_path / "h.db"
    HistoryStore(path).close()
    db = sqlite3.connect(path)
    db.execute(
        "INSERT INTO history (ts_start, interval_s, series, average, peak, samples)"
        " VALUES (0, 60, 'line:Door:in', 1, 1, 1)"
    )
    db.commit()
    db.close()
    assert [r.series for r in HistoryStore(path).query(0)] == ["tripwire:Door:in"]
