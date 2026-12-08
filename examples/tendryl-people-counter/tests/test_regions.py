from sim import FRAME, T0

from people_counter.analytics.regions import RegionCounter
from people_counter.analytics.regions.geometry import point_in_polygon
from people_counter.config.schema import Config, RegionConfig
from people_counter.core.types import BBox, TrackedFrame, TrackedPerson

SQUARE = ((100, 100), (500, 100), (500, 500), (100, 500))


def person(tid: int, foot_x: float, foot_y: float, height: float = 250) -> TrackedPerson:
    return TrackedPerson(tid, BBox(foot_x - 40, foot_y - height, foot_x + 40, foot_y), 0.9, True)


def frame(t: float, *people: TrackedPerson) -> TrackedFrame:
    return TrackedFrame(T0 + t, FRAME, list(people))


def module(*regions: RegionConfig, exit_grace_s: float = 1.0) -> RegionCounter:
    return RegionCounter(Config(regions=regions), {"exit_grace_s": exit_grace_s})


def test_point_in_polygon_square():
    assert point_in_polygon((300, 300), SQUARE)
    assert not point_in_polygon((50, 300), SQUARE)
    assert not point_in_polygon((300, 600), SQUARE)


def test_point_in_concave_polygon():
    # An L shape: the notch at top-right is outside.
    l_shape = ((0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200))
    assert point_in_polygon((50, 150), l_shape)
    assert point_in_polygon((150, 50), l_shape)
    assert not point_in_polygon((150, 150), l_shape)


def test_membership_uses_ground_point_not_box_centre():
    m = module(RegionConfig("Floor", SQUARE))
    # Feet below the region, box centre inside it: not inside.
    m.update(frame(0, person(1, 300, 600, height=400)))
    assert m.series()["region:Floor"] == 0
    # Feet inside.
    m.update(frame(0.1, person(1, 300, 450)))
    assert m.series()["region:Floor"] == 1


def test_overlapping_regions_count_the_same_person_in_both():
    a = RegionConfig("A", SQUARE)
    b = RegionConfig("B", ((300, 300), (900, 300), (900, 900), (300, 900)))
    m = module(a, b)
    m.update(frame(0, person(1, 400, 400)))
    assert m.series() == {"region:A": 1, "region:B": 1, "outside": 0}


def test_outside_count():
    m = module(RegionConfig("A", SQUARE))
    m.update(frame(0, person(1, 300, 300), person(2, 1000, 900), person(3, 1500, 900)))
    assert m.series() == {"region:A": 1, "outside": 2}


def test_no_regions_reports_nothing():
    m = module()
    m.update(frame(0, person(1, 300, 300)))
    assert m.series() == {}


def test_min_dwell_counts_only_after_staying():
    m = module(RegionConfig("Queue", SQUARE, min_dwell_s=5))
    for t in [0, 1, 2, 3, 4, 4.9]:
        m.update(frame(t, person(1, 300, 300)))
        assert m.series()["region:Queue"] == 0
    m.update(frame(5.0, person(1, 300, 300)))
    assert m.series()["region:Queue"] == 1


def test_passer_by_never_counts_in_dwell_region():
    m = module(RegionConfig("Queue", SQUARE, min_dwell_s=5))
    for i in range(40):  # walks through in 4 s
        m.update(frame(i / 10, person(1, 100 + i * 10, 300)))
        assert m.series()["region:Queue"] == 0


def test_brief_exit_within_grace_keeps_dwell_timer():
    m = module(RegionConfig("Queue", SQUARE, min_dwell_s=5), exit_grace_s=1.0)
    m.update(frame(0, person(1, 300, 300)))
    m.update(frame(2, person(1, 300, 300)))
    m.update(frame(2.5, person(1, 600, 300)))  # steps out for 0.5 s
    m.update(frame(3, person(1, 300, 300)))
    m.update(frame(5, person(1, 300, 300)))
    assert m.series()["region:Queue"] == 1


def test_exit_beyond_grace_restarts_dwell_timer():
    m = module(RegionConfig("Queue", SQUARE, min_dwell_s=5), exit_grace_s=1.0)
    m.update(frame(0, person(1, 300, 300)))
    m.update(frame(2, person(1, 300, 300)))
    m.update(frame(2.5, person(1, 600, 300)))
    m.update(frame(4, person(1, 600, 300)))  # out for 2 s: timer dropped
    m.update(frame(4.5, person(1, 300, 300)))
    m.update(frame(6, person(1, 300, 300)))
    assert m.series()["region:Queue"] == 0
    m.update(frame(9.5, person(1, 300, 300)))
    assert m.series()["region:Queue"] == 1


def test_not_counted_while_outside_even_during_grace():
    m = module(RegionConfig("Queue", SQUARE, min_dwell_s=1))
    m.update(frame(0, person(1, 300, 300)))
    m.update(frame(2, person(1, 300, 300)))
    assert m.series()["region:Queue"] == 1
    m.update(frame(2.2, person(1, 700, 300)))
    assert m.series()["region:Queue"] == 0


def test_validate_options():
    assert RegionCounter.validate_options({"exit_grace_s": 2}) == []
    assert RegionCounter.validate_options({"exit_grace_s": -1})
    assert RegionCounter.validate_options({"exit_grace": 1})
