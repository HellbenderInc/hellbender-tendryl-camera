"""Local web server: the dashboard plus a small JSON API (FR-19).

Built on the standard library so the camera needs no extra packages and no
internet. There is no login: it is meant for a trusted local network (FR-22).

Read endpoints (GET):

* ``/``                     the dashboard (``people_counter/web/``)
* ``/api/state``            live counts, people, regions, fps, CPU (refreshed ~5x a second)
* ``/api/today``            today's peak (and when), average and people seen, per series
* ``/api/history``          raw rows; ``?range=1h|24h|7d`` or ``?since=&until=`` (Unix time)
* ``/api/chart``            bucketed history for one series: ``?series=total&range=24h``
                            or ``?series=region:Queue A&range=today&bucket=900``
* ``/api/history.csv``      CSV export (FR-8), same range parameters
* ``/api/config``           the config file's text, format, validity and regions
* ``/api/config/file``      download the config file
* ``/api/live.mjpg``        live video for the Overview, only if ``web.live_video`` is on
* ``/healthz``              200 while frames are flowing, 503 otherwise

Write endpoints (POST, JSON body):

* ``/api/config/validate``  ``{"text": ...}`` → problems and parsed regions; changes nothing
* ``/api/config/convert``   ``{"text": ...}`` → the same settings as JSON, for the JSON tab
* ``/api/config/shapes``    ``{"text": ..., "regions": [...], "tripwires": [...]}`` → the
  text with its regions and/or tripwires replaced (the Config page's editor; nothing saved)
* ``/api/config``           ``{"text": ...}`` → validate, then save; the app reloads it
* ``/api/history/clear``    ``{}`` → delete all history; refused when
  ``web.config_read_only`` is on

POSTs must be ``Content-Type: application/json``. Browsers will not send that
cross-site without a CORS preflight, which this server never approves, so a web
page on another site cannot change the camera's settings through a viewer's browser.
"""

from __future__ import annotations

import io
import json
import logging
import mimetypes
import os
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from people_counter.config import ConfigError, parse_config
from people_counter.config.edit import replace_shapes
from people_counter.history import bucket_rows, summarize

if TYPE_CHECKING:
    from people_counter.app import App

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"
RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400}
DEFAULT_BUCKETS = {"1h": 60, "24h": 1800, "7d": 3 * 3600, "today": 900}
MAX_BODY = 1_000_000
MAX_LIVE_STREAMS = 3  # each open dashboard with live video costs some CPU for JPEG encoding


def local_midnight(now: float) -> float:
    return (
        datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )


def parse_range(query: dict[str, list[str]], now: float) -> tuple[float, float | None]:
    if "since" in query:
        since = float(query["since"][0])
        until = float(query["until"][0]) if "until" in query else None
        return since, until
    name = query.get("range", ["24h"])[0]
    if name == "today":
        return local_midnight(now), None
    span = RANGES.get(name)
    if span is None:
        raise ValueError(f"range must be one of {', '.join([*RANGES, 'today'])}")
    return now - span, None


def today_summary(app: App) -> dict[str, dict[str, Any]]:
    """Per series since local midnight: peak (and when), average, and how many
    different people it counted (``unique``; see :mod:`people_counter.history`)."""
    now = time.time()
    rows = sorted(app.store.query(local_midnight(now)), key=lambda r: r.ts_start)
    acc: dict[str, dict[str, Any]] = {}
    for r in rows:
        a = acc.get(r.series)
        if a is None:
            # The first interval's unique count, then only the people new in each later one.
            a = acc[r.series] = {"sum": 0.0, "n": 0, "peak": 0, "peak_at": None,
                                 "since": r.ts_start, "unique": r.unique or 0}  # fmt: skip
        else:
            a["unique"] += r.entered or 0
        a["sum"] += r.average * r.samples
        a["n"] += r.samples
        if r.peak > a["peak"] or a["peak_at"] is None:
            a["peak"], a["peak_at"] = r.peak, r.ts_start
    for series, cur in app.engine.aggregator.current().items():
        a = acc.get(series)
        if a is None:
            a = acc[series] = {"sum": 0.0, "n": 0, "peak": 0, "peak_at": None,
                               "since": now, "unique": cur["unique"] or 0}  # fmt: skip
        else:
            a["unique"] += cur["entered"] or 0
        if cur["peak"] > a["peak"] or a["peak_at"] is None:
            a["peak"], a["peak_at"] = int(cur["peak"]), now
    return {
        s: {
            "peak": int(a["peak"]),
            "peak_at": a["peak_at"],
            "average": round(a["sum"] / a["n"], 2) if a["n"] else 0.0,
            "unique": int(a["unique"]),
            "since": a["since"],
        }
        for s, a in acc.items()
    }


def config_info(app: App, text: str, path: Path) -> dict[str, Any]:
    """Validate config text the way the app would load it."""
    try:
        cfg = parse_config(text, filename=path.name, base_dir=path.parent)
    except ConfigError as exc:
        return {"valid": False, "problems": exc.as_dicts(), "regions": None, "tripwires": None}
    return {
        "valid": True,
        "problems": [],
        "frame_size": [cfg.camera.width, cfg.camera.height],
        "regions": [
            {"name": r.name, "polygon": [list(p) for p in r.polygon], "min_dwell_s": r.min_dwell_s}
            for r in cfg.regions
        ],
        "tripwires": [
            {"name": t.name, "points": [list(p) for p in t.points]} for t in cfg.tripwires
        ],
    }


def write_atomically(path: Path, text: str) -> None:
    """Replace the file in one step (and keep a .bak) so a crash never leaves half a file."""
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_bytes(path.read_bytes())
    # mkstemp creates the file as owner-only; keep the original file's permissions.
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter than the default
        log.debug("%s - %s", self.address_string(), fmt % args)

    # -- helpers -------------------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json")

    def _body(self) -> dict[str, Any]:
        if self.headers.get_content_type() != "application/json":
            raise PermissionError("POST requests must be application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("request too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    @property
    def app(self) -> App:
        return self.server.app

    def _config_path(self) -> Path:
        path = self.app.config.source_path
        if path is None:
            raise LookupError("the app was not started from a config file")
        return Path(path)

    def _static(self, rel: str) -> None:
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents or not target.is_file():
            self._json({"error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    # -- GET -----------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        url = urlparse(self.path)
        query = parse_qs(url.query)
        app = self.app
        try:
            if url.path in ("/", "/index.html"):
                self._static("index.html")
            elif url.path.startswith("/static/"):
                self._static(url.path.removeprefix("/static/"))
            elif url.path == "/api/state":
                self._json(app.state())
            elif url.path == "/healthz":
                state = app.state()
                ok = bool(state) and state.get("fps", 0) > 0
                self._json({"ok": ok}, 200 if ok else 503)
            elif url.path == "/api/today":
                self._json(today_summary(app))
            elif url.path == "/api/history":
                since, until = parse_range(query, time.time())
                self._json(
                    [
                        {
                            "t": r.ts_start,
                            "interval_s": r.interval_s,
                            "series": r.series,
                            "average": round(r.average, 2),
                            "peak": r.peak,
                            "unique": r.unique,
                        }
                        for r in app.store.query(since, until)
                    ]
                )
            elif url.path == "/api/chart":
                self._chart(query)
            elif url.path == "/api/history.csv":
                since, until = parse_range(query, time.time())
                out = io.StringIO()
                app.store.export_csv(out, since, until)
                name = f"people-counter-{datetime.now():%Y%m%d-%H%M}.csv"
                self._send(
                    200,
                    out.getvalue().encode(),
                    "text/csv; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="{name}"'},
                )
            elif url.path == "/api/config":
                path = self._config_path()
                text = path.read_text(encoding="utf-8")
                self._json(
                    {
                        "path": str(path),
                        "format": "json" if path.suffix.lower() == ".json" else "yaml",
                        "text": text,
                        "read_only": app.config.web.config_read_only,
                        **config_info(app, text, path),
                    }
                )
            elif url.path == "/api/config/file":
                path = self._config_path()
                self._send(
                    200,
                    path.read_bytes(),
                    "text/plain; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="{path.name}"'},
                )
            elif url.path == "/api/live.mjpg":
                self._live_stream()
            else:
                self._json({"error": "not found"}, 404)
        except (ValueError, LookupError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception:  # noqa: BLE001 - never kill the server thread
            log.exception("API error on %s", self.path)
            self._json({"error": "internal error"}, 500)

    def _chart(self, query: dict[str, list[str]]) -> None:
        now = time.time()
        series = query.get("series", ["total"])[0]
        range_name = query.get("range", ["24h"])[0]
        since, until = parse_range(query, now)
        until = until or now
        bucket = int(query.get("bucket", [DEFAULT_BUCKETS.get(range_name, 1800)])[0])
        if bucket < 60:
            raise ValueError("bucket must be at least 60 seconds")
        rows = self.app.store.query(since, until, [series])
        buckets = bucket_rows(rows, since, until, bucket)
        # Fold in the interval still being counted, so the newest bar is live.
        cur = self.app.engine.aggregator.current().get(series)
        if cur and buckets:
            last = buckets[-1]
            if last["peak"] is None:
                last["average"], last["peak"] = round(cur["average"], 2), int(cur["peak"])
                last["unique"] = cur["unique"]
            else:
                last["peak"] = max(int(last["peak"]), int(cur["peak"]))
                if cur["entered"] is not None:
                    last["unique"] = (last["unique"] or 0) + cur["entered"]
        summary = summarize(rows, cur)
        if summary["peak_at"] is None and cur:
            summary["peak_at"] = now  # the peak is happening in the open interval
        self._json(
            {
                "series": series,
                "bucket_s": bucket,
                "since": since,
                "until": until,
                "buckets": buckets,
                # Over the whole range: peak (and when) and different people seen.
                "summary": summary,
            }
        )

    # -- POST ----------------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        url = urlparse(self.path)
        app = self.app
        try:
            body = self._body()
            if url.path == "/api/config/validate":
                path = self._config_path()
                self._json(config_info(app, str(body.get("text", "")), path))
            elif url.path == "/api/config/convert":
                self._convert(str(body.get("text", "")))
            elif url.path == "/api/config/shapes":
                # The region/line editor: rewrite them in the editor's text. Not saved.
                if app.config.web.config_read_only:
                    self._json(
                        {"error": "the Config page is read-only (web.config_read_only)"}, 403
                    )
                    return
                path = self._config_path()
                text = replace_shapes(
                    str(body.get("text", "")),
                    regions=body.get("regions"),
                    tripwires=body.get("tripwires"),
                    is_json=path.suffix.lower() == ".json",
                )
                self._json({**config_info(app, text, path), "text": text})
            elif url.path == "/api/config":
                if app.config.web.config_read_only:
                    self._json(
                        {"error": "the Config page is read-only (web.config_read_only)"}, 403
                    )
                    return
                path = self._config_path()
                text = str(body.get("text", ""))
                info = config_info(app, text, path)
                if not info["valid"]:
                    self._json(info, 422)
                    return
                write_atomically(path, text)
                log.info("Config saved from the dashboard (%s)", self.client_address[0])
                self._json({**info, "saved": True})
            elif url.path == "/api/history/clear":
                if app.config.web.config_read_only:
                    self._json({"error": "the dashboard is read-only (web.config_read_only)"}, 403)
                    return
                deleted = app.clear_history()
                log.warning("History cleared by %s", self.client_address[0])
                self._json({"deleted": deleted})
            else:
                self._json({"error": "not found"}, 404)
        except PermissionError as exc:
            self._json({"error": str(exc)}, 415)
        except (ValueError, LookupError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception:  # noqa: BLE001 - never kill the server thread
            log.exception("API error on %s", self.path)
            self._json({"error": "internal error"}, 500)

    def _convert(self, text: str) -> None:
        import yaml

        try:
            data = yaml.safe_load(text) if text.strip() else {}
        except yaml.YAMLError as exc:
            self._json({"error": f"cannot convert: {exc}"}, 422)
            return
        self._json({"text": json.dumps(data, indent=2, ensure_ascii=False) + "\n"})

    def _live_stream(self) -> None:
        """Motion-JPEG stream for the Overview, only when ``web.live_video`` is on.

        MJPEG is just a sequence of JPEGs in one HTTP response, which every browser
        shows in a plain <img> tag: no video codecs or libraries needed. Frames are
        downscaled and rate-limited, encoded in memory and never written to disk.
        """
        import cv2

        web = self.app.config.web
        if not web.live_video:
            self._json({"error": "live video is off (set web.live_video: true)"}, 403)
            return
        server = self.server
        with server.live_lock:
            if server.live_streams >= MAX_LIVE_STREAMS:
                self._json({"error": "too many live viewers"}, 503)
                return
            server.live_streams += 1
        boundary = "frame"
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={boundary}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while not server.closing:
                web = self.app.config.web
                if not web.live_video:  # switched off by a config reload
                    break
                started = time.monotonic()
                rgb = self.app.latest_frame_rgb()
                if rgb is not None:
                    h, w = rgb.shape[:2]
                    tw = min(web.live_video_width, w)
                    small = cv2.resize(rgb, (tw, round(h * tw / w)), interpolation=cv2.INTER_AREA)
                    ok, jpg = cv2.imencode(
                        ".jpg",
                        cv2.cvtColor(small, cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 70],
                    )
                    if ok:
                        data = jpg.tobytes()
                        self.wfile.write(
                            f"--{boundary}\r\nContent-Type: image/jpeg\r\n"
                            f"Content-Length: {len(data)}\r\n\r\n".encode()
                        )
                        self.wfile.write(data + b"\r\n")
                        self.wfile.flush()
                time.sleep(max(0.0, 1.0 / web.live_video_fps - (time.monotonic() - started)))
        except (BrokenPipeError, ConnectionResetError):
            pass  # the viewer closed the page
        finally:
            with server.live_lock:
                server.live_streams -= 1


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, app: App) -> None:
        self.app = app
        self.live_lock = threading.Lock()
        self.live_streams = 0
        self.closing = False
        super().__init__(addr, _Handler)


class ApiServer:
    def __init__(self, app: App, host: str, port: int) -> None:
        self._server = _Server((host, port), app)
        self._thread = threading.Thread(target=self._server.serve_forever, name="api", daemon=True)

    def start(self) -> None:
        self._thread.start()
        host, port = self._server.server_address[:2]
        log.info("Dashboard and API on http://%s:%s", host, port)

    def stop(self) -> None:
        self._server.closing = True  # ends open live-video streams
        self._server.shutdown()
        self._server.server_close()
