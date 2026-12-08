"""The camera's clock can jump when someone sets it (the Tendryl often starts with the
wrong time). The counter must keep running through a jump in either direction."""

import threading
import time

from sim import Walker, frames

from people_counter import app as app_module
from people_counter.app import App
from people_counter.config import parse_config
from people_counter.engine import Engine


class IdleSource:
    """A camera that delivers no frames (enough to drive the main loop)."""

    def get(self, timeout: float):
        time.sleep(min(timeout, 0.02))
        return None

    def check(self) -> None:
        pass

    def stop(self) -> None:
        pass


def test_live_state_keeps_updating_after_the_clock_is_set_back(monkeypatch, tmp_path):
    config = parse_config(
        f"history: {{database: '{tmp_path / 'history.db'}'}}\ntracker: {{id_reset_hour: -1}}\n",
        check_files=False,
    )
    counter = App(config)
    counter.source = IdleSource()

    offset = {"s": 0.0}
    real_time = time.time
    monkeypatch.setattr(app_module.time, "time", lambda: real_time() + offset["s"])

    loop = threading.Thread(target=counter._loop, daemon=True)
    loop.start()
    try:
        time.sleep(0.5)
        before = counter.state()["timestamp"]
        offset["s"] = -3600.0  # someone sets the clock back an hour
        time.sleep(0.8)
        after = counter.state()["timestamp"]
    finally:
        counter.stop()
        loop.join(timeout=5)
    # Still refreshed a few times a second, with the new (earlier) time.
    assert after < before - 3000
    assert counter.state()["uptime_s"] < 60


def test_daily_id_reset_is_replanned_when_the_clock_moves_back():
    engine = Engine(parse_config("tracker: {id_reset_hour: 3}\n", check_files=False))
    planned_from_now = engine._next_id_reset
    # Frames stamped long before "now" (as after setting the clock back).
    for f in frames([Walker([(0, 950, 300), (4, 950, 900)])], 10):
        engine.process(f)
    assert f.timestamp < planned_from_now - 86400
    # The next reset is now within a day of the frames' own time.
    assert f.timestamp < engine._next_id_reset <= f.timestamp + 86400
