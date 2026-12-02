"""Capture + inference: a GStreamer pipeline that runs the detector on the Hailo-8.

The heavy lifting is done by Hailo's own GStreamer elements (``hailonet`` runs the
.hef on the accelerator, ``hailofilter`` decodes the output with Hailo's YOLO
post-process), so the CPU only scales frames and handles a few dozen boxes per
frame in Python.

Pipeline shape::

    source ─► caps (RGB, WxH) ─► tee ─┬─► appsink "frames"   (latest frame, for the live view)
                                      └─► videoscale (letterbox to model size)
                                          ─► hailonet ─► hailofilter ─► appsink "detections"

The ``frames`` branch keeps only the newest buffer and is read on request, so no
images of people are ever stored (FR-3).
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from dataclasses import dataclass

from people_counter.config.schema import CameraConfig, ModelConfig
from people_counter.core.types import BBox, Detection, DetectionFrame

log = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """The camera or inference pipeline failed; the app restarts it."""


@dataclass(frozen=True, slots=True)
class Letterbox:
    """Maps normalized model-input coordinates back to frame pixels.

    ``videoscale`` keeps the aspect ratio when squeezing e.g. 1920x1080 into a
    square 640x640 model input, adding black bars above and below. Detection boxes
    come back normalized to the padded square, so we undo the padding and scale.
    """

    frame_w: int
    frame_h: int
    model_w: int
    model_h: int

    def to_frame(self, xn: float, yn: float) -> tuple[float, float]:
        scale = min(self.model_w / self.frame_w, self.model_h / self.frame_h)
        content_w = round(self.frame_w * scale)
        content_h = round(self.frame_h * scale)
        pad_x = (self.model_w - content_w) // 2
        pad_y = (self.model_h - content_h) // 2
        x = (xn * self.model_w - pad_x) / scale
        y = (yn * self.model_h - pad_y) / scale
        return (min(max(x, 0.0), self.frame_w), min(max(y, 0.0), self.frame_h))


def model_input_size(hef_path: str, fallback: tuple[int, int]) -> tuple[int, int]:
    """Read the network's input size from the .hef so any Model Zoo model drops in."""
    try:
        from hailo_platform import HEF

        shape = HEF(hef_path).get_input_vstream_infos()[0].shape  # (h, w, c)
        return int(shape[1]), int(shape[0])
    except Exception as exc:  # noqa: BLE001 - fall back to config rather than fail
        log.warning("Could not read input size from %s (%s); using %s", hef_path, exc, fallback)
        return fallback


def source_description(camera: CameraConfig) -> str:
    """The GStreamer source chain, ending in raw RGB frames at the configured size."""
    caps = f"video/x-raw,format=RGB,width={camera.width},height={camera.height}"
    if camera.source == "camera":
        # The ISP scales and converts on the Pi, so no CPU conversion is needed.
        return f"libcamerasrc ! {caps},framerate={camera.fps}/1"
    if camera.source == "rtsp":
        src = f'rtspsrc location="{camera.uri}" latency=200 ! decodebin'
    elif camera.source == "file":
        src = f'filesrc location="{camera.uri}" ! decodebin'
    else:
        raise ValueError(f"source '{camera.source}' is not a GStreamer source")
    return f"{src} ! videoconvert ! videoscale ! videorate ! {caps},framerate={camera.fps}/1"


class HailoPipeline:
    """Runs the GStreamer pipeline and hands out :class:`DetectionFrame` objects."""

    def __init__(self, camera: CameraConfig, model: ModelConfig, queue_size: int = 60) -> None:
        self.camera = camera
        self.model = model
        self._queue: queue.Queue[DetectionFrame] = queue.Queue(maxsize=queue_size)
        self._pipeline = None
        self._gst = None
        self._lock = threading.Lock()
        self.dropped_frames = 0
        self.frames_in = 0

    # -- lifecycle -----------------------------------------------------------------

    def start(self) -> None:
        import gi

        gi.require_version("Gst", "1.0")
        import hailo
        from gi.repository import Gst

        Gst.init(None)
        self._gst = Gst
        self._hailo = hailo

        mw, mh = model_input_size(self.model.hef, (self.model.input_width, self.model.input_height))
        self._letterbox = Letterbox(self.camera.width, self.camera.height, mw, mh)
        # A file should play in real time so counts and dwell times are realistic.
        sync = "true" if self.camera.source == "file" else "false"
        post = f'so-path="{self.model.postprocess}"'
        if self.model.postprocess_config:
            post += f' config-path="{self.model.postprocess_config}"'

        description = (
            f"{source_description(self.camera)} ! tee name=t "
            "t. ! queue leaky=downstream max-size-buffers=2 ! "
            "appsink name=frames drop=true max-buffers=1 sync=false emit-signals=false "
            "t. ! queue leaky=downstream max-size-buffers=3 ! "
            "videoscale add-borders=true ! "
            f"video/x-raw,width={mw},height={mh},pixel-aspect-ratio=1/1 ! "
            f'hailonet hef-path="{self.model.hef}" batch-size=1 force-writable=true ! '
            "queue max-size-buffers=3 ! "
            f"hailofilter {post} qos=false ! "
            f"appsink name=detections emit-signals=true drop=true max-buffers=4 sync={sync}"
        )
        log.info("Starting pipeline: %s", description)
        self._pipeline = Gst.parse_launch(description)
        self._pipeline.get_by_name("detections").connect("new-sample", self._on_detections)
        if self._pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.stop()
            raise PipelineError("pipeline failed to start (is the camera in use by another app?)")

    def stop(self) -> None:
        if self._pipeline is not None:
            self._pipeline.set_state(self._gst.State.NULL)
            self._pipeline = None

    # -- data out ------------------------------------------------------------------

    def get(self, timeout: float) -> DetectionFrame | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def check(self) -> None:
        """Raise :class:`PipelineError` if GStreamer reported an error; loop files at EOS."""
        if self._pipeline is None:
            raise PipelineError("pipeline is not running")
        Gst = self._gst
        bus = self._pipeline.get_bus()
        while True:
            msg = bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if msg is None:
                return
            if msg.type == Gst.MessageType.EOS:
                if self.camera.source == "file" and self.camera.loop:
                    self._pipeline.seek_simple(
                        Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, 0
                    )
                    continue
                raise PipelineError("end of stream")
            err, debug = msg.parse_error()
            raise PipelineError(f"{err.message} ({debug})")

    def latest_frame_rgb(self):
        """Return the newest full-resolution frame as an HxWx3 RGB numpy array, or None."""
        import numpy as np

        if self._pipeline is None:
            return None
        sample = self._pipeline.get_by_name("frames").emit("try-pull-sample", 2 * 10**9)
        if sample is None:
            return None
        buf = sample.get_buffer()
        ok, info = buf.map(self._gst.MapFlags.READ)
        if not ok:
            return None
        try:
            s = sample.get_caps().get_structure(0)
            w, h = s.get_value("width"), s.get_value("height")
            stride = len(info.data) // h
            arr = np.frombuffer(info.data, dtype=np.uint8).reshape(h, stride)[:, : w * 3]
            return arr.reshape(h, w, 3).copy()
        finally:
            buf.unmap(info)

    # -- GStreamer streaming thread ------------------------------------------------

    def _on_detections(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return self._gst.FlowReturn.OK
        now = time.time()
        roi = self._hailo.get_roi_from_buffer(sample.get_buffer())
        detections = []
        for det in roi.get_objects_typed(self._hailo.HAILO_DETECTION):
            if det.get_label() != self.model.person_label:
                continue
            conf = det.get_confidence()
            if conf < self.model.min_confidence:
                continue
            b = det.get_bbox()
            x1, y1 = self._letterbox.to_frame(b.xmin(), b.ymin())
            x2, y2 = self._letterbox.to_frame(b.xmax(), b.ymax())
            detections.append(Detection(BBox(x1, y1, x2, y2), conf))

        frame = DetectionFrame(now, detections, (self.camera.width, self.camera.height))
        self.frames_in += 1
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            # The app fell behind: drop the oldest frame rather than add latency.
            self.dropped_frames += 1
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(frame)
        return self._gst.FlowReturn.OK
