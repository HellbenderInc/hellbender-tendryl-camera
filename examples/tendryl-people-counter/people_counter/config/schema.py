"""Typed settings. One dataclass per section of the config file (FR-13).

Defaults here are the single source of truth; ``config.example.yaml`` documents them.
Validation lives in :mod:`people_counter.config.loader`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SOURCES = ("camera", "rtsp", "file", "replay")


@dataclass(frozen=True)
class CameraConfig:
    source: str = "camera"  # camera | rtsp | file | replay
    uri: str = ""  # RTSP URL, video file or detection recording (not used for "camera")
    width: int = 1920
    height: int = 1080
    fps: int = 30
    loop: bool = True  # restart files and recordings when they end


@dataclass(frozen=True)
class ModelConfig:
    hef: str = "/usr/share/hailo-models/yolox_s_leaky_h8l_rpi.hef"
    postprocess: str = (
        "/usr/lib/aarch64-linux-gnu/hailo/tappas/post_processes/libyolo_hailortpp_post.so"
    )
    postprocess_config: str = ""
    person_label: str = "person"
    min_confidence: float = 0.1  # detections below this are discarded before tracking
    input_width: int = 640  # only used if the size cannot be read from the .hef
    input_height: int = 640


@dataclass(frozen=True)
class TrackerConfig:
    high_confidence: float = 0.45  # a new person must score at least this
    match_iou: float = 0.3
    min_hits: int = 3  # frames before a new track is counted
    max_lost_s: float = 1.5  # keep a track's ID through misses this long
    count_grace_s: float = 0.5  # keep counting a missed track this long
    id_reset_hour: int = 4  # local hour at which track IDs restart from 1 (-1 = never)


@dataclass(frozen=True)
class HistoryConfig:
    database: str = "data/history.db"
    interval_s: int = 60
    retention_days: int = 30


@dataclass(frozen=True)
class RegionConfig:
    name: str
    polygon: tuple[tuple[float, float], ...]
    min_dwell_s: float = 0.0


@dataclass(frozen=True)
class TripwireConfig:
    """A tripwire: two points on the floor. Crossing it towards the right-hand side,
    looking from the first point to the second, counts as "in"; the other way, "out"."""

    name: str
    points: tuple[tuple[float, float], tuple[float, float]]


@dataclass(frozen=True)
class TlsConfig:
    enabled: bool = False
    ca_file: str = ""
    certfile: str = ""
    keyfile: str = ""
    insecure: bool = False  # skip hostname verification (self-signed test brokers only)


@dataclass(frozen=True)
class MqttConfig:
    enabled: bool = False
    host: str = "localhost"
    port: int = 1883
    topic_prefix: str = "tendryl/people-counter"
    device_id: str = ""  # topic segment naming this camera; defaults to the hostname
    interval_s: float = 5.0
    client_id: str = ""
    username: str = ""
    password: str = ""
    tls: TlsConfig = field(default_factory=TlsConfig)


@dataclass(frozen=True)
class OutputsConfig:
    mqtt: MqttConfig = field(default_factory=MqttConfig)


@dataclass(frozen=True)
class WebConfig:
    enabled: bool = True
    name: str = ""  # shown on the dashboard, e.g. "Lobby camera"; defaults to the hostname
    host: str = "0.0.0.0"
    port: int = 8080
    config_read_only: bool = False
    # The Overview and Config pages show the camera's live picture (with people in it)
    # to anyone who opens the dashboard. It is never stored. Turn it off where video
    # must not leave the camera: the pages then draw boxes on a blank frame.
    live_video: bool = True
    live_video_fps: float = 4.0
    live_video_width: int = 960


DEFAULT_ANALYTICS: dict[str, dict[str, Any]] = {"counter": {}, "regions": {}}


@dataclass(frozen=True)
class Config:
    camera: CameraConfig = field(default_factory=CameraConfig)
    model: ModelConfig = field(default_factory=ModelConfig)
    tracker: TrackerConfig = field(default_factory=TrackerConfig)
    history: HistoryConfig = field(default_factory=HistoryConfig)
    regions: tuple[RegionConfig, ...] = ()
    tripwires: tuple[TripwireConfig, ...] = ()
    # Analytics modules to run, keyed by module name, with their options (see analytics/).
    analytics: dict[str, dict[str, Any]] = field(default_factory=lambda: dict(DEFAULT_ANALYTICS))
    outputs: OutputsConfig = field(default_factory=OutputsConfig)
    web: WebConfig = field(default_factory=WebConfig)
    source_path: Path | None = None  # the file this was loaded from
