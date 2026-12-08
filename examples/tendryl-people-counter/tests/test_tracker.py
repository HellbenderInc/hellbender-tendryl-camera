from sim import FRAME, T0, Walker, frames, standing

from people_counter.config.schema import TrackerConfig
from people_counter.core.tracker import Tracker
from people_counter.core.types import BBox, Detection, DetectionFrame


def run(frames_iter, config: TrackerConfig | None = None):
    tracker = Tracker(config or TrackerConfig())
    return [tracker.update(f) for f in frames_iter]


def test_walking_person_keeps_one_id():
    walker = Walker([(0, 100, 900), (10, 1800, 700)])
    out = run(frames([walker], 10, jitter_px=4))
    ids = {p.track_id for f in out for p in f.people}
    assert ids == {1}


def test_new_person_is_counted_after_min_hits():
    out = run(frames([standing(500, 800, 0, 2)], 2))
    counts = [len(f.people) for f in out]
    assert counts[:2] == [0, 0]  # seen in 1 and 2 frames: not yet confirmed
    assert counts[2] == 1


def test_brief_miss_keeps_id_and_count():
    walker = Walker([(0, 300, 900), (6, 1500, 900)])
    fs = list(frames([walker], 6))
    # Remove detections for 0.3 s (9 frames) in the middle.
    for i in range(90, 99):
        fs[i] = DetectionFrame(fs[i].timestamp, [], FRAME)
    out = run(fs)
    ids = {p.track_id for f in out for p in f.people}
    assert ids == {1}
    # Still counted during a miss shorter than count_grace_s.
    assert all(len(f.people) == 1 for f in out[3:])


def test_long_absence_stops_counting():
    fs = list(frames([standing(500, 800, 0, 1)], 3))
    out = run(fs)
    assert len(out[-1].people) == 0


def test_single_frame_false_positives_are_not_counted():
    out = run(frames([], 20, false_positive_rate=0.2, seed=3))
    assert max(len(f.people) for f in out) == 0


def test_low_confidence_detection_continues_existing_track():
    tracker = Tracker(TrackerConfig())
    box = BBox(500, 500, 600, 800)
    for i in range(5):
        tracker.update(DetectionFrame(T0 + i / 30, [Detection(box, 0.9)], FRAME))
    # Partial occlusion: confidence drops below high_confidence for 2 s.
    for i in range(5, 65):
        f = tracker.update(DetectionFrame(T0 + i / 30, [Detection(box, 0.2)], FRAME))
        assert [p.track_id for p in f.people] == [1]


def test_low_confidence_detection_does_not_start_track():
    tracker = Tracker(TrackerConfig())
    box = BBox(500, 500, 600, 800)
    for i in range(30):
        f = tracker.update(DetectionFrame(T0 + i / 30, [Detection(box, 0.2)], FRAME))
    assert f.people == []


def test_two_people_crossing_keep_distinct_ids():
    a = Walker([(0, 200, 900), (8, 1700, 900)])
    b = Walker([(0, 1700, 700), (8, 200, 700)])
    out = run(frames([a, b], 8, jitter_px=3))
    assert {p.track_id for f in out for p in f.people} == {1, 2}
    assert all(len(f.people) == 2 for f in out[5:])


def test_reset_ids_renumbers_from_one():
    tracker = Tracker(TrackerConfig())
    walkers = [standing(300, 800, 0, 5), standing(900, 800, 0, 5)]
    for f in frames(walkers, 1):
        tracker.update(f)
    tracker._next_id = 50
    tracker.reset_ids()
    out = None
    for f in frames(walkers, 1):
        out = tracker.update(f)
    assert sorted(p.track_id for p in out.people) == [1, 2]


def test_coasting_track_stays_inside_the_frame():
    """A fast-moving person who vanishes must not be extrapolated off the frame."""
    tracker = Tracker(TrackerConfig(max_lost_s=1.5, count_grace_s=1.0))
    for i in range(10):  # moving right fast: 3000 px/s
        x = 1500 + i * 100
        box = BBox(min(x, 1900), 300, min(x + 200, 1920), 900)
        tracker.update(DetectionFrame(T0 + i / 30, [Detection(box, 0.9)], FRAME))
    w, h = FRAME
    for i in range(10, 40):  # no detections for 1 s
        f = tracker.update(DetectionFrame(T0 + i / 30, [], FRAME))
        for p in f.people:
            gx, gy = p.ground_point
            assert 0 <= gx <= w and 0 <= gy <= h
