# Architecture

The counter is one Python process on the camera. Video never leaves the GStreamer
pipeline except as boxes; everything after inference is plain Python that runs the
same on a laptop, which is how the tests and sample recordings work.

```
 camera ─▶ GStreamer + Hailo-8 ─▶ detections ─▶ tracker ─▶ analytics modules ─▶ series
 (libcamera)  core/pipeline.py      (boxes)    core/tracker.py  analytics/*        │
                                                                    ┌──────────────┼──────────────┐
                                                                    ▼              ▼              ▼
                                                              history (SQLite)   MQTT     web API + dashboard
                                                                history.py    outputs/       api.py, web/
```

## Layout

| Path | What it does |
|---|---|
| `core/pipeline.py` | GStreamer pipeline: camera → letterbox to 640×640 → `hailonet` (Hailo-8) → `hailofilter` (YOLO post-process). Hands out person boxes in frame pixels. A second branch keeps the latest frame for the dashboard's live view. |
| `core/recording.py` | Record detections to JSON Lines and replay them, so everything below runs without a camera. |
| `core/tracker.py` | ByteTrack-style tracker: gives each person a track ID across frames, keeps it through brief misses, and only counts a person after a few frames. |
| `analytics/` | One folder per module. `counter` counts people in view; `regions` counts people inside each polygon, with dwell timers; `tripwires` counts crossings of each tripwire in each direction. See [adding a module](adding-a-module.md). |
| `engine.py` | Detections in, counts out: runs the tracker and modules on each frame and folds the counts into per-minute history. Knows nothing about cameras or networks. |
| `history.py` | Per-interval average, peak and unique people per series in SQLite; retention; CSV export; chart buckets. |
| `outputs/mqtt.py` | Publishes counts as JSON. [Topics and schema](mqtt.md). |
| `config/` | Schema (dataclasses with defaults), a validating loader that reports line numbers, hot reload, and the region editor's text rewriting. |
| `api.py`, `web/` | Standard-library HTTP server with a JSON API, and the dashboard: plain HTML, CSS and JavaScript, no build step and no external assets. |
| `app.py` | The service: main loop, pipeline restarts with backoff, stall watchdog, config reload, retention, MQTT, web server. |
| `cli.py` | `run`, `status`, `validate`, `export`, `clear-history`. |

## Threads

The main thread runs the counting loop: take detections, track, count, write history.
GStreamer runs its own threads and passes detections through a small queue (dropping
the oldest if the loop ever falls behind, so counts never lag). The web server
handles each request on its own thread and only reads a copy of the latest state.
MQTT runs on paho's network thread. Nothing on the counting path waits on the
network.

## Why these choices

### Model: YOLOX-S

- **License:** Apache 2.0. The requirements rule out AGPL models such as Ultralytics
  YOLOv8 and YOLO11.
- **Installed already:** it ships with the Tendryl's OS image (`hailo-models`) as a
  ready-compiled `.hef`, so there is nothing to download.
- **Not hard-wired:** any Hailo Model Zoo detector that uses Hailo's YOLO post-process
  can be swapped in with `model.hef`.
- **Small catch:** the image's file (`yolox_s_leaky_h8l_rpi.hef`) is compiled for the
  Hailo-8L. It runs on the Hailo-8 at the full 30 fps. A Hailo-8 build of the same
  model would leave more headroom, but it isn't needed.

### Tracker: written for this project

- **Small and readable:** it's a ByteTrack-style tracker in about 150 lines of plain
  Python.
- **Why not Hailo's tracker:** the GStreamer tracker element would hide the matching
  logic inside the pipeline. The counting rules depend on that logic, so it should be
  easy to read and change.
- **Testable without a camera:** it runs on recorded detections.

### Web server: Python standard library

- **No dependencies to install:** the camera may have no internet.
- **Light load:** a handful of dashboards polling once a second is nothing for it.
- **Easy to swap:** the API is a few dozen lines to port if you'd rather use FastAPI.

### Dashboard: plain JavaScript

- **Easy to fork:** no build step and no framework.
- **Works offline:** it makes no requests to the internet. That includes fonts: it uses
  system fonts only.

### Config file: the source of truth

- **One file for everything:** the Config page and its region editor change the same
  file you can edit over SSH.
- **Always valid:** every change is validated before it is applied.

## Measured on a Tendryl

Measured on a CM5 with 4 GB RAM, the Hailo-8 and the IMX708 wide camera at 1920×1080:

| | Measured | Target |
|---|---|---|
| Throughput | 30 fps, the camera's full rate | ≥ 15 fps |
| CPU, whole process | ~17% (about 21% with one live-video viewer) | < 60% |
| Memory | ~210 MB, flat | no growth over 24 h |
| History, 30 days at 60 s | ~15–30 MB | < 500 MB |

## Dependencies and licenses

| Component | License | Source |
|---|---|---|
| PyYAML | MIT | apt (`python3-yaml`) |
| paho-mqtt | EDL-1.0 (BSD-3-Clause style) | pip, bundled offline by `deploy.sh` |
| OpenCV (JPEG encoding and resizing only) | Apache 2.0 | apt (`python3-opencv`) |
| PyGObject / GStreamer | LGPL-2.1, used as unmodified system libraries | apt |
| HailoRT, TAPPAS core (`hailonet`, post-process) | MIT / LGPL-2.1 | apt (Hellbender OS image) |
| YOLOX-S model | Apache 2.0 | apt (`hailo-models`) |

There is no GPL or AGPL code in this repository. The LGPL system libraries are
dynamically loaded and unmodified, which keeps forks free to use any license.

## Privacy by design

- **Only boxes reach analytics:** the analytics layer sees boxes, never pixels.
- **What's stored:** recordings hold boxes only, and history holds counts only. No
  image is ever written to disk.
- **The live view** streams low-rate video to the dashboard only while the Overview or
  Config page is open. `web.live_video: false` turns it off where video must not leave
  the camera; the dashboard then draws boxes on a blank frame.
- **No identity:** there is no face recognition, re-identification or demographic
  estimation.
- **Track IDs are temporary,** and reset daily.
