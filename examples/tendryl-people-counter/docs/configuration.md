# Configuration reference

All settings live in one file, `config.yaml` (or `config.json` with the same
structure), next to the app. [`config.example.yaml`](../config.example.yaml) is the
same reference as a commented file to copy.

<p align="center">
  <img src="images/config.png" width="70%" alt="The Config page: two checkout regions and an entrance tripwire drawn over an illustrated store scene, with the config file below">
</p>

Most settings are changed on the dashboard's **Config** page: draw regions and
tripwires on the picture at the top, and edit everything else in the file below it.

- Every setting is optional. Leave one out and you get the default shown here.
- **Relative paths** are relative to the config file.
- **Hot reload.** The service watches the file and applies changes within a second.
  Settings marked *restart* in the tables below need `sudo systemctl restart
  people-counter` instead.
- **Mistakes are caught.** An invalid file is rejected with the line and the problem
  (a misspelled setting name also gets a suggestion), and the last valid config keeps
  running.
- **Checking the file:** `.venv/bin/python -m people_counter validate` checks it
  without touching the service.

## `camera`

| Setting | Default | Meaning |
|---|---|---|
| `source` | `camera` | `camera` (the Tendryl's sensor), `rtsp`, `file` (a video, played in real time) or `replay` (a detection recording; no camera or Hailo needed) |
| `uri` | `""` | Stream URL, video file or recording. Required unless `source` is `camera`. |
| `width`, `height` | `1920`, `1080` | Frame size the counter works at. Region coordinates are in these pixels. |
| `fps` | `30` | Frames per second to request from the camera |
| `loop` | `true` | Restart files and recordings when they end |

Changing a camera or model setting restarts the video pipeline automatically, which
takes a few seconds.

## `model`

| Setting | Default | Meaning |
|---|---|---|
| `hef` | `/usr/share/hailo-models/yolox_s_leaky_h8l_rpi.hef` | Compiled Hailo model. Any Hailo Model Zoo detector using Hailo's YOLO post-process works. |
| `postprocess` | `…/tappas/post_processes/libyolo_hailortpp_post.so` | Hailo post-process library for the model |
| `postprocess_config` | `""` | Optional JSON for the post-process (labels, thresholds) |
| `person_label` | `person` | Class name the model uses for people |
| `min_confidence` | `0.1` | Detections scoring below this are ignored (0–1) |

## `tracker`

Usually fine as they are.

| Setting | Default | Meaning |
|---|---|---|
| `high_confidence` | `0.45` | A detection must score this to start a new track (0–1). Raise it if an empty scene shows phantom people; lower it if distant people are missed. |
| `match_iou` | `0.3` | How much a box must overlap a track's predicted box to continue it (0–1) |
| `min_hits` | `3` | Frames a new person must be seen before they count |
| `max_lost_s` | `1.5` | Keep a person's ID through missed detections for this long |
| `count_grace_s` | `0.5` | …but keep counting them for only this long |
| `id_reset_hour` | `4` | Local hour at which track IDs restart from 1 (0–23), or `-1` for never |

## `history`

| Setting | Default | Meaning |
|---|---|---|
| `database` | `data/history.db` | SQLite file (*restart*) |
| `interval_s` | `60` | One row per interval per series: average, peak and unique people |
| `retention_days` | `30` | Rows older than this are deleted (checked hourly) |

To delete all history at once, use **Clear history** under **Data** on the Config page,
or `.venv/bin/python -m people_counter clear-history`. Both ask first; neither can be
undone.

## `regions`

A list of regions. See [defining regions](regions.md).

| Setting | Default | Meaning |
|---|---|---|
| `name` | required | Unique name, shown on the dashboard and used in MQTT |
| `polygon` | required | Three or more `[x, y]` points in frame pixels |
| `min_dwell_s` | `0` | Only count people who have stayed inside this many seconds |

## `tripwires`

A list of tripwires: lines on the floor that count people crossing them, in each
direction. See [tripwires](regions.md#tripwires). (Configs written before the rename
may call this section `lines:`; that still works.)

| Setting | Default | Meaning |
|---|---|---|
| `name` | required | Unique name (not shared with a region), shown on the dashboard and used in MQTT |
| `points` | required | Exactly two `[x, y]` points in frame pixels. Looking from the first to the second, crossing to the right counts as "in". |

## `analytics`

The modules to run, each with its options. A module that isn't listed doesn't run.

```yaml
analytics:
  counter: {}            # people in view
  regions:               # per-region counts and people outside every region
    exit_grace_s: 1.0    # seconds someone may step out without restarting their dwell timer
  tripwires:             # tripwire crossings; runs automatically when any are defined
    margin_px: 20        # feet must be this far past a tripwire before a crossing counts
```

To write your own, see [adding a module](adding-a-module.md).

## `outputs.mqtt`

See [MQTT](mqtt.md) for topics and payloads.

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Publish counts over MQTT |
| `host`, `port` | `localhost`, `1883` | Broker address (usually port 8883 with TLS) |
| `topic_prefix` | `tendryl/people-counter` | Topics are `<prefix>/<device_id>/counts` and `/status` |
| `device_id` | the hostname | This camera's name in the topics |
| `interval_s` | `5` | Publish every N seconds |
| `client_id` | `people-counter-<device_id>` | MQTT client ID |
| `username`, `password` | `""` | Broker login, if needed |
| `tls.enabled` | `false` | Use TLS |
| `tls.ca_file` | `""` | Broker CA certificate (PEM) |
| `tls.certfile`, `tls.keyfile` | `""` | Client certificate and key, if the broker requires them |
| `tls.insecure` | `false` | Skip the hostname check (self-signed test brokers only) |

## `web`

**There is no login.** Run the dashboard only on a network you trust.

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Serve the dashboard and API (*restart*) |
| `name` | the hostname | Shown on the dashboard, e.g. "Lobby camera" |
| `host`, `port` | `0.0.0.0`, `8080` | Address to listen on (*restart*). `127.0.0.1` keeps it local to the camera. |
| `config_read_only` | `false` | `true` lets the Config page show the file but not change it. |
| `live_video` | `true` | Show live video on the Overview and Config pages. Anyone who opens the dashboard sees the camera's picture, including people; it is never stored. Set to `false` where video must not leave the camera: the dashboard then draws boxes on a blank frame. |
| `live_video_fps` | `4` | Frames per second sent to each open dashboard (0.5–15) |
| `live_video_width` | `960` | Width in pixels (160–1920); height follows the camera's aspect ratio |

## Environment

| Variable | Meaning |
|---|---|
| `PEOPLE_COUNTER_CONFIG` | Config file the commands use when `--config` isn't given (default `config.yaml`) |
