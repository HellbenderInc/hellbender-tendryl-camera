"""The running service: source → engine → history/outputs, with config reload and recovery.

Single-threaded by design: the GStreamer callback only queues detections, and this
loop does all the counting, so analytics modules never need locks. The HTTP API
runs in its own threads and only reads copies of state that this loop publishes.
"""

from __future__ import annotations

import dataclasses
import logging
import signal
import socket
import threading
import time
from typing import Any

from people_counter.config import Config, ConfigWatcher
from people_counter.core.pipeline import HailoPipeline, PipelineError
from people_counter.core.recording import Recorder, ReplaySource
from people_counter.engine import Engine
from people_counter.history import HistoryStore
from people_counter.system import CpuMeter

log = logging.getLogger(__name__)

STALL_TIMEOUT_S = 10.0  # restart the pipeline if no frame arrives for this long
MAX_BACKOFF_S = 30.0
RETENTION_EVERY_S = 3600.0


def make_source(config: Config):
    if config.camera.source == "replay":
        return ReplaySource(config.camera.uri, loop=config.camera.loop)
    return HailoPipeline(config.camera, config.model)


class FpsMeter:
    def __init__(self, window_s: float = 5.0) -> None:
        self.window_s = window_s
        self._times: list[float] = []

    def tick(self, now: float) -> None:
        self._times.append(now)
        cutoff = now - self.window_s
        while self._times and self._times[0] < cutoff:
            self._times.pop(0)

    def fps(self, now: float) -> float:
        times = [t for t in self._times if t >= now - self.window_s]
        if len(times) < 2:
            return 0.0
        return (len(times) - 1) / max(times[-1] - times[0], 1e-6)


class App:
    def __init__(
        self,
        config: Config,
        *,
        print_counts: bool = False,
        record_path: str | None = None,
        exit_at_end: bool = False,
    ) -> None:
        self.config = config
        self.watcher = ConfigWatcher(config.source_path, config) if config.source_path else None
        self.store = HistoryStore(config.history.database)
        self.engine = Engine(config, self.store)
        self.print_counts = print_counts
        self.recorder = Recorder(record_path) if record_path else None
        self.exit_at_end = exit_at_end
        self.source = None
        self.mqtt = None
        self.api = None
        self.fps = FpsMeter()
        self.started_at = time.time()
        self._started_tick = time.monotonic()
        self.pipeline_restarts = 0
        self.cpu = CpuMeter()
        self.config_loaded_at = time.time()
        self._stop = threading.Event()
        self._clear_request: tuple[threading.Event, dict[str, int]] | None = None
        self._state: dict[str, Any] = {}
        self._cpu_percent: float | None = None
        self._last_cpu_at = 0.0

    # -- public, thread-safe -------------------------------------------------------

    def state(self) -> dict[str, Any]:
        """The latest live state, refreshed by the main loop a few times a second."""
        return self._state

    def latest_frame_rgb(self):
        """The newest camera frame (for the live view), or None. Never stored."""
        source = self.source
        return source.latest_frame_rgb() if source is not None else None

    def clear_history(self, timeout: float = 10.0) -> int:
        """Delete all history. Called from a web thread; the main loop does the work,
        so a half-counted interval can't be written back after the delete."""
        done, result = threading.Event(), {}
        self._clear_request = (done, result)
        if not done.wait(timeout):
            raise TimeoutError("the counter didn't respond; try again")
        return result["deleted"]

    def _wait(self, seconds: float) -> None:
        """Sleep (e.g. between pipeline restarts) while still answering requests."""
        end = time.monotonic() + seconds
        while not self._stop.is_set() and time.monotonic() < end:
            self._handle_requests()
            self._stop.wait(min(0.2, max(0.0, end - time.monotonic())))

    def _handle_requests(self) -> None:
        request, self._clear_request = self._clear_request, None
        if request is not None:
            done, result = request
            result["deleted"] = self.engine.clear_history()
            log.warning("History cleared from the dashboard (%d rows)", result["deleted"])
            done.set()

    @property
    def display_name(self) -> str:
        return self.config.web.name or socket.gethostname()

    def stop(self, *_args) -> None:
        self._stop.set()

    # -- lifecycle -----------------------------------------------------------------

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        self._start_outputs()
        self._start_api()
        try:
            self._loop()
        finally:
            self._shutdown()

    def _start_source(self) -> None:
        self.source = make_source(self.config)
        self.source.start()
        log.info("Source started: %s %s", self.config.camera.source, self.config.camera.uri)

    def _stop_source(self) -> None:
        if self.source is not None:
            self.source.stop()
            self.source = None

    def _start_outputs(self) -> None:
        mqtt_cfg = self.config.outputs.mqtt
        if mqtt_cfg.enabled:
            try:
                from people_counter.outputs.mqtt import MqttOutput

                self.mqtt = MqttOutput(mqtt_cfg)
                self.mqtt.start()
            except ImportError:
                log.error("MQTT is enabled but paho-mqtt is not installed")
                self.mqtt = None

    def _stop_outputs(self) -> None:
        if self.mqtt is not None:
            self.mqtt.stop()
            self.mqtt = None

    def _start_api(self) -> None:
        if self.config.web.enabled:
            from people_counter.api import ApiServer

            self.api = ApiServer(self, self.config.web.host, self.config.web.port)
            self.api.start()

    def _shutdown(self) -> None:
        log.info("Shutting down")
        self._stop_source()
        self.engine.close()
        self._stop_outputs()
        if self.api is not None:
            self.api.stop()
        if self.recorder is not None:
            self.recorder.close()
        self.store.close()

    # -- main loop -----------------------------------------------------------------

    def _loop(self) -> None:
        # Timers and durations use time.monotonic(), which only moves forward. The wall
        # clock (time.time()) can jump when someone sets the camera's clock, which would
        # otherwise pause these jobs until it caught up, or restart the camera pipeline.
        # It is still used for timestamps: history, MQTT and the live state.
        backoff = 1.0
        last_frame_at = time.monotonic()
        next_housekeeping = 0.0
        next_publish = 0.0
        next_print = 0.0
        next_state = 0.0
        next_retention = 0.0

        while not self._stop.is_set():
            self._handle_requests()
            if self.source is None:
                try:
                    self._start_source()
                    last_frame_at = time.monotonic()
                except Exception as exc:  # noqa: BLE001 - any failure: retry with backoff
                    log.error("Could not start source: %s; retrying in %.0f s", exc, backoff)
                    self._stop_source()
                    self._wait(backoff)
                    backoff = min(backoff * 2, MAX_BACKOFF_S)
                    continue

            frame = self.source.get(timeout=0.2)
            now, tick = time.time(), time.monotonic()
            if frame is not None:
                last_frame_at = tick
                backoff = 1.0
                self.engine.process(frame)
                self.fps.tick(tick)
                if self.recorder is not None:
                    self.recorder.write(frame)

            if tick >= next_state:
                self._publish_state(now, tick)
                next_state = tick + 0.2

            if tick >= next_housekeeping:
                next_housekeeping = tick + 1.0
                try:
                    self.source.check()
                    if tick - last_frame_at > STALL_TIMEOUT_S:
                        raise PipelineError(f"no frames for {STALL_TIMEOUT_S:.0f} s")
                except PipelineError as exc:
                    if self.exit_at_end and "end of" in str(exc):
                        log.info("Source finished")
                        break
                    log.error("Pipeline failed: %s; restarting", exc)
                    self.pipeline_restarts += 1
                    self._stop_source()
                    self._wait(backoff)
                    backoff = min(backoff * 2, MAX_BACKOFF_S)
                    continue
                self._check_config()

            if self.mqtt is not None and tick >= next_publish:
                self.mqtt.publish(now, self.engine.series())
                next_publish = tick + self.config.outputs.mqtt.interval_s

            if self.print_counts and tick >= next_print:
                self._print(tick)
                next_print = tick + 1.0

            if tick >= next_retention:
                deleted = self.store.delete_older_than(self.config.history.retention_days)
                if deleted:
                    log.info("Deleted %d history rows past retention", deleted)
                next_retention = tick + RETENTION_EVERY_S

    def _check_config(self) -> None:
        if self.watcher is None:
            return
        new = self.watcher.poll()
        if new is None:
            return
        old = self.config
        self.config = new
        self.config_loaded_at = time.time()
        self.engine.reconfigure(new)
        if new.camera != old.camera or new.model != old.model:
            log.info("Camera/model settings changed; restarting pipeline")
            self._stop_source()
        if new.outputs != old.outputs:
            self._stop_outputs()
            self._start_outputs()
        if new.history.database != old.history.database:
            log.warning("history.database changes take effect after a restart")

    def _publish_state(self, now: float, tick: float) -> None:
        """``now`` is the wall clock (for the timestamp), ``tick`` time.monotonic()."""
        cfg_error = self.watcher.last_error if self.watcher else None
        if tick - self._last_cpu_at >= 2.0:
            self._cpu_percent = self.cpu.percent()
            self._last_cpu_at = tick
        self._state = {
            "timestamp": now,
            "name": self.display_name,
            "hostname": socket.gethostname(),
            "cpu_percent": self._cpu_percent,
            "config_loaded_at": self.config_loaded_at,
            "fps": round(self.fps.fps(tick), 1),
            "frame_size": [self.config.camera.width, self.config.camera.height],
            "live_video": self.config.web.live_video and self.config.camera.source != "replay",
            "series": self.engine.series(),
            "people": self.engine.people(),
            **self.engine.module_state(),
            "interval": self.engine.aggregator.current(),
            "uptime_s": round(tick - self._started_tick),
            "pipeline_restarts": self.pipeline_restarts,
            "dropped_frames": getattr(self.source, "dropped_frames", 0) if self.source else 0,
            "mqtt_connected": bool(self.mqtt and self.mqtt.connected),
            "config_error": cfg_error.as_dicts() if cfg_error else None,
        }

    def _print(self, tick: float) -> None:
        series = self.engine.series()
        regions = "  ".join(
            f"{k.split(':', 1)[1]}={v}" for k, v in series.items() if k.startswith("region:")
        )
        outside = f"  outside={series['outside']}" if "outside" in series else ""
        tripwires = "  ".join(
            f"{t['name']} in={t['in']} out={t['out']}"
            for t in self.engine.module_state().get("tripwires", [])
        )
        print(
            f"{time.strftime('%H:%M:%S')}  fps={self.fps.fps(tick):4.1f}  "
            f"total={series.get('total', 0)}{outside}  {regions}  {tripwires}".rstrip(),
            flush=True,
        )


def with_overrides(config: Config, **camera: Any) -> Config:
    """Return ``config`` with some camera settings replaced (used by CLI flags)."""
    camera = {k: v for k, v in camera.items() if v is not None}
    if not camera:
        return config
    return dataclasses.replace(config, camera=dataclasses.replace(config.camera, **camera))
