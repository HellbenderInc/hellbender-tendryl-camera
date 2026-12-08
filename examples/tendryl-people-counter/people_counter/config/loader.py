"""Load, validate and watch the config file (FR-13 to FR-15).

The file may be YAML or JSON with the same schema. Every problem is reported with
the line it is on, e.g.::

    config.yaml line 41 (regions[1].polygon): needs at least 3 points, got 2

An invalid file is never applied: :class:`ConfigWatcher` keeps the last valid
config running and exposes the error for the dashboard and logs.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import logging
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from people_counter.config.schema import (
    SOURCES,
    CameraConfig,
    Config,
    HistoryConfig,
    ModelConfig,
    MqttConfig,
    OutputsConfig,
    RegionConfig,
    TlsConfig,
    TrackerConfig,
    TripwireConfig,
    WebConfig,
)

log = logging.getLogger(__name__)


# -- errors -------------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    line: int | None
    path: str
    message: str


class ConfigError(Exception):
    """One or more problems in the config file."""

    def __init__(self, problems: list[Problem], filename: str = "config") -> None:
        self.problems = problems
        self.filename = filename
        super().__init__(self.format())

    def format(self) -> str:
        lines = []
        for p in self.problems:
            where = f"line {p.line}" if p.line else "top level"
            loc = f" ({p.path})" if p.path else ""
            lines.append(f"{self.filename} {where}{loc}: {p.message}")
        return "\n".join(lines)

    def as_dicts(self) -> list[dict[str, Any]]:
        return [dataclasses.asdict(p) for p in self.problems]


# -- a YAML loader that remembers line numbers ---------------------------------------


class LineDict(dict):
    """A dict that knows the line of each key (1-based)."""

    line: int | None = None
    key_lines: dict[Any, int]


class LineList(list):
    line: int | None = None
    item_lines: list[int]


class _LineLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _LineLoader, node: yaml.MappingNode) -> LineDict:
    loader.flatten_mapping(node)
    result = LineDict()
    result.line = node.start_mark.line + 1
    result.key_lines = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in result:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key '{key}'", key_node.start_mark
            )
        result[key] = loader.construct_object(value_node, deep=True)
        result.key_lines[key] = key_node.start_mark.line + 1
    return result


def _construct_sequence(loader: _LineLoader, node: yaml.SequenceNode) -> LineList:
    result = LineList(loader.construct_object(child, deep=True) for child in node.value)
    result.line = node.start_mark.line + 1
    result.item_lines = [child.start_mark.line + 1 for child in node.value]
    return result


_LineLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)
_LineLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_SEQUENCE_TAG, _construct_sequence)


def _parse_text(text: str, is_json: bool, filename: str) -> Any:
    if is_json:
        # Check strict JSON syntax first; YAML would accept some invalid JSON.
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            problem = Problem(exc.lineno, "", f"invalid JSON: {exc.msg}")
            raise ConfigError([problem], filename) from None
    try:
        return yaml.load(text, Loader=_LineLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = mark.line + 1 if mark else None
        msg = exc.problem or str(exc)
        raise ConfigError([Problem(line, "", f"invalid YAML: {msg}")], filename) from None


# -- validation ---------------------------------------------------------------------


class _Validator:
    """Turns the parsed tree into typed dataclasses, collecting every problem."""

    def __init__(self, base_dir: Path, check_files: bool) -> None:
        self.problems: list[Problem] = []
        self.base_dir = base_dir
        self.check_files = check_files

    def problem(self, line: int | None, path: str, message: str) -> None:
        self.problems.append(Problem(line, path, message))

    def path(self, value: str) -> str:
        """Resolve relative paths against the config file's folder."""
        if not value or "://" in value:
            return value
        p = Path(value).expanduser()
        return str(p if p.is_absolute() else (self.base_dir / p).resolve())

    def mapping(self, raw: Any, path: str, line: int | None) -> LineDict | None:
        if raw is None:
            empty = LineDict()
            empty.line, empty.key_lines = line, {}
            return empty
        if not isinstance(raw, dict):
            self.problem(line, path, f"must be a mapping of settings, got {type(raw).__name__}")
            return None
        return raw

    def section(self, cls: type, raw: Any, path: str, line: int | None) -> Any:
        """Build dataclass ``cls`` from mapping ``raw``, checking names and types."""
        data = self.mapping(raw, path, line)
        if data is None:
            return cls()
        hints = typing.get_type_hints(cls)
        names = [f.name for f in dataclasses.fields(cls)]
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            key_line = data.key_lines.get(key, data.line)
            sub = f"{path}.{key}" if path else str(key)
            if key not in names:
                guess = difflib.get_close_matches(str(key), names, n=1)
                hint = f" (did you mean '{guess[0]}'?)" if guess else ""
                self.problem(key_line, sub, f"unknown setting '{key}'{hint}")
                continue
            expected = hints[key]
            if dataclasses.is_dataclass(expected):
                kwargs[key] = self.section(expected, value, sub, key_line)
            elif self.check_type(value, expected, sub, key_line):
                kwargs[key] = float(value) if expected is float else value
        return cls(**kwargs)

    def check_type(self, value: Any, expected: Any, path: str, line: int | None) -> bool:
        names = {int: "a whole number", float: "a number", str: "text", bool: "true or false"}
        if expected is float:
            ok = isinstance(value, int | float) and not isinstance(value, bool)
        elif expected is int:
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif expected in (str, bool):
            ok = isinstance(value, expected)
        else:
            return True
        if not ok:
            self.problem(line, path, f"must be {names[expected]}, got {value!r}")
        return ok

    def key_line(self, data: Any, key: str) -> int | None:
        if isinstance(data, LineDict):
            return data.key_lines.get(key, data.line)
        return None

    def at_least(self, obj: Any, field_name: str, minimum: float, raw: Any, path: str) -> None:
        value = getattr(obj, field_name)
        if value < minimum:
            self.problem(
                self.key_line(raw, field_name), f"{path}.{field_name}", f"must be ≥ {minimum}"
            )

    def file_exists(self, value: str, raw: Any, key: str, path: str) -> None:
        if self.check_files and value and not Path(value).exists():
            self.problem(self.key_line(raw, key), f"{path}.{key}", f"file not found: {value}")

    # -- sections with extra rules ---------------------------------------------------

    def camera(self, raw: Any, line: int | None) -> CameraConfig:
        cam: CameraConfig = self.section(CameraConfig, raw, "camera", line)
        if cam.source not in SOURCES:
            self.problem(
                self.key_line(raw, "source"),
                "camera.source",
                f"must be one of {', '.join(SOURCES)}; got '{cam.source}'",
            )
        if cam.source != "camera" and not cam.uri:
            self.problem(
                self.key_line(raw, "source"),
                "camera.uri",
                f"is required when source is '{cam.source}'",
            )
        for name in ("width", "height", "fps"):
            self.at_least(cam, name, 1, raw, "camera")
        if cam.source in ("file", "replay"):
            cam = dataclasses.replace(cam, uri=self.path(cam.uri))
            self.file_exists(cam.uri, raw, "uri", "camera")
        return cam

    def model(self, raw: Any, line: int | None, needed: bool = True) -> ModelConfig:
        m: ModelConfig = self.section(ModelConfig, raw, "model", line)
        m = dataclasses.replace(
            m,
            hef=self.path(m.hef),
            postprocess=self.path(m.postprocess),
            postprocess_config=self.path(m.postprocess_config),
        )
        for key in ("hef", "postprocess", "postprocess_config"):
            if needed:  # a replayed recording needs no model
                self.file_exists(getattr(m, key), raw, key, "model")
        if not 0 <= m.min_confidence <= 1:
            self.problem(
                self.key_line(raw, "min_confidence"), "model.min_confidence", "must be 0–1"
            )
        return m

    def tracker(self, raw: Any, line: int | None) -> TrackerConfig:
        t: TrackerConfig = self.section(TrackerConfig, raw, "tracker", line)
        for key in ("high_confidence", "match_iou"):
            if not 0 <= getattr(t, key) <= 1:
                self.problem(self.key_line(raw, key), f"tracker.{key}", "must be 0–1")
        self.at_least(t, "min_hits", 1, raw, "tracker")
        for key in ("max_lost_s", "count_grace_s"):
            self.at_least(t, key, 0, raw, "tracker")
        if not -1 <= t.id_reset_hour <= 23:
            self.problem(
                self.key_line(raw, "id_reset_hour"), "tracker.id_reset_hour", "must be 0–23, or -1"
            )
        return t

    def history(self, raw: Any, line: int | None) -> HistoryConfig:
        h: HistoryConfig = self.section(HistoryConfig, raw, "history", line)
        self.at_least(h, "interval_s", 1, raw, "history")
        self.at_least(h, "retention_days", 1, raw, "history")
        return dataclasses.replace(h, database=self.path(h.database))

    def regions(
        self, raw: Any, line: int | None, frame: tuple[int, int]
    ) -> tuple[RegionConfig, ...]:
        if raw is None:
            return ()
        if not isinstance(raw, list):
            self.problem(line, "regions", "must be a list of regions")
            return ()
        regions: list[RegionConfig] = []
        seen: set[str] = set()
        for i, item in enumerate(raw):
            path = f"regions[{i}]"
            item_line = raw.item_lines[i] if isinstance(raw, LineList) else line
            data = self.mapping(item, path, item_line)
            if data is None:
                continue
            for key in data:
                if key not in ("name", "polygon", "min_dwell_s"):
                    guess = difflib.get_close_matches(
                        str(key), ["name", "polygon", "min_dwell_s"], 1
                    )
                    hint = f" (did you mean '{guess[0]}'?)" if guess else ""
                    self.problem(
                        self.key_line(data, key), f"{path}.{key}", f"unknown setting '{key}'{hint}"
                    )
            name = data.get("name")
            if not isinstance(name, str) or not name.strip():
                self.problem(
                    self.key_line(data, "name") or item_line, f"{path}.name", "is required"
                )
                name = f"region {i + 1}"
            elif name in seen:
                self.problem(self.key_line(data, "name"), f"{path}.name", f"'{name}' is used twice")
            seen.add(name)

            dwell = data.get("min_dwell_s", 0)
            if not isinstance(dwell, int | float) or isinstance(dwell, bool) or dwell < 0:
                self.problem(
                    self.key_line(data, "min_dwell_s"),
                    f"{path}.min_dwell_s",
                    "must be a number ≥ 0",
                )
                dwell = 0
            polygon = self.polygon(data.get("polygon"), data, path, frame)
            if polygon:
                regions.append(RegionConfig(name, polygon, float(dwell)))
        return tuple(regions)

    def tripwires(
        self,
        raw: Any,
        line: int | None,
        frame: tuple[int, int],
        region_names: set[str],
        key: str = "tripwires",
    ) -> tuple[TripwireConfig, ...]:
        if raw is None:
            return ()
        if not isinstance(raw, list):
            self.problem(line, key, "must be a list of tripwires")
            return ()
        tripwires: list[TripwireConfig] = []
        seen: set[str] = set()
        for i, item in enumerate(raw):
            path = f"{key}[{i}]"
            item_line = raw.item_lines[i] if isinstance(raw, LineList) else line
            data = self.mapping(item, path, item_line)
            if data is None:
                continue
            for key in data:
                if key not in ("name", "points"):
                    guess = difflib.get_close_matches(str(key), ["name", "points"], 1)
                    hint = f" (did you mean '{guess[0]}'?)" if guess else ""
                    self.problem(
                        self.key_line(data, key), f"{path}.{key}", f"unknown setting '{key}'{hint}"
                    )
            name = data.get("name")
            if not isinstance(name, str) or not name.strip():
                self.problem(
                    self.key_line(data, "name") or item_line, f"{path}.name", "is required"
                )
                name = f"line {i + 1}"
            elif name in seen:
                self.problem(self.key_line(data, "name"), f"{path}.name", f"'{name}' is used twice")
            elif name in region_names:
                # Lines and regions share the dashboard and MQTT, so keep names distinct.
                self.problem(
                    self.key_line(data, "name"), f"{path}.name", f"'{name}' is also a region's name"
                )
            seen.add(name)
            points = self.polygon(data.get("points"), data, path, frame, key="points", exactly=2)
            if points:
                (x1, y1), (x2, y2) = points
                if abs(x2 - x1) + abs(y2 - y1) < 10:
                    self.problem(
                        self.key_line(data, "points"),
                        f"{path}.points",
                        "the two points are too close",
                    )
                else:
                    tripwires.append(TripwireConfig(name, (points[0], points[1])))
        return tuple(tripwires)

    def polygon(
        self,
        raw: Any,
        region: Any,
        path: str,
        frame: tuple[int, int],
        *,
        key: str = "polygon",
        exactly: int | None = None,
    ):
        path = f"{path}.{key}"
        line = self.key_line(region, key)
        if raw is None:
            self.problem(line or getattr(region, "line", None), path, "is required")
            return None
        n = len(raw) if isinstance(raw, list) else 0
        if exactly is not None and n != exactly:
            self.problem(line, path, f"needs exactly {exactly} points, got {n}")
            return None
        if not isinstance(raw, list) or n < 3 and exactly is None:
            self.problem(line, path, f"needs at least 3 points, got {n}")
            return None
        points = []
        w, h = frame
        for j, pt in enumerate(raw):
            pt_line = raw.item_lines[j] if isinstance(raw, LineList) else line
            if (
                not isinstance(pt, list)
                or len(pt) != 2
                or not all(isinstance(v, int | float) and not isinstance(v, bool) for v in pt)
            ):
                self.problem(pt_line, f"{path}[{j}]", f"must be [x, y] in pixels, got {pt!r}")
                return None
            x, y = float(pt[0]), float(pt[1])
            if not (0 <= x <= w and 0 <= y <= h):
                self.problem(
                    pt_line,
                    f"{path}[{j}]",
                    f"point ({pt[0]}, {pt[1]}) is outside the {w}x{h} frame",
                )
            points.append((x, y))
        return tuple(points)

    def analytics(self, raw: Any, line: int | None) -> dict[str, dict[str, Any]]:
        from people_counter.analytics import available_modules

        if raw is None:
            from people_counter.config.schema import DEFAULT_ANALYTICS

            return dict(DEFAULT_ANALYTICS)
        data = self.mapping(raw, "analytics", line)
        if data is None:
            return {}
        modules = available_modules()
        result: dict[str, dict[str, Any]] = {}
        for name, options in data.items():
            key_line = data.key_lines.get(name, data.line)
            if name == "lines":  # the old name of the tripwires module
                name = "tripwires"
            path = f"analytics.{name}"
            if name not in modules:
                known = ", ".join(sorted(modules))
                self.problem(
                    key_line, path, f"unknown analytics module '{name}' (available: {known})"
                )
                continue
            opts = self.mapping(options, path, key_line)
            if opts is None:
                continue
            for message in modules[name].validate_options(dict(opts)):
                self.problem(key_line, path, message)
            result[name] = dict(opts)
        return result

    def web(self, raw: Any, line: int | None) -> WebConfig:
        w: WebConfig = self.section(WebConfig, raw, "web", line)
        if not 0.5 <= w.live_video_fps <= 15:
            self.problem(
                self.key_line(raw, "live_video_fps"), "web.live_video_fps", "must be 0.5–15"
            )
        if not 160 <= w.live_video_width <= 1920:
            self.problem(
                self.key_line(raw, "live_video_width"), "web.live_video_width", "must be 160–1920"
            )
        if not 1 <= w.port <= 65535:
            self.problem(self.key_line(raw, "port"), "web.port", "must be 1–65535")
        return w

    def outputs(self, raw: Any, line: int | None) -> OutputsConfig:
        out: OutputsConfig = self.section(OutputsConfig, raw, "outputs", line)
        mqtt: MqttConfig = out.mqtt
        mraw = raw.get("mqtt") if isinstance(raw, dict) else None
        if mqtt.interval_s <= 0:
            self.problem(
                self.key_line(mraw, "interval_s"), "outputs.mqtt.interval_s", "must be > 0"
            )
        if not 1 <= mqtt.port <= 65535:
            self.problem(self.key_line(mraw, "port"), "outputs.mqtt.port", "must be 1–65535")
        tls: TlsConfig = mqtt.tls
        traw = mraw.get("tls") if isinstance(mraw, dict) else None
        tls = dataclasses.replace(
            tls,
            ca_file=self.path(tls.ca_file),
            certfile=self.path(tls.certfile),
            keyfile=self.path(tls.keyfile),
        )
        if tls.enabled:
            for key in ("ca_file", "certfile", "keyfile"):
                self.file_exists(getattr(tls, key), traw, key, "outputs.mqtt.tls")
        return OutputsConfig(mqtt=dataclasses.replace(mqtt, tls=tls))


SECTIONS = (
    "camera",
    "model",
    "tracker",
    "history",
    "regions",
    "tripwires",
    "lines",  # the old name for tripwires, still accepted
    "analytics",
    "outputs",
    "web",
)


def parse_config(
    text: str,
    *,
    filename: str = "config.yaml",
    base_dir: Path | None = None,
    check_files: bool = True,
) -> Config:
    """Parse and validate config text. Raises :class:`ConfigError` listing every problem."""
    is_json = filename.lower().endswith(".json")
    tree = _parse_text(text, is_json, filename)
    v = _Validator(base_dir or Path.cwd(), check_files)
    if tree is None:
        tree = LineDict()
        tree.line, tree.key_lines = 1, {}
    if not isinstance(tree, dict):
        raise ConfigError([Problem(1, "", "the file must be a mapping of sections")], filename)

    for key in tree:
        if key not in SECTIONS:
            guess = difflib.get_close_matches(str(key), SECTIONS, n=1)
            hint = f" (did you mean '{guess[0]}'?)" if guess else ""
            v.problem(tree.key_lines.get(key), str(key), f"unknown section '{key}'{hint}")

    def line(key: str) -> int | None:
        return tree.key_lines.get(key)

    camera = v.camera(tree.get("camera"), line("camera"))
    frame = (camera.width, camera.height)
    regions = v.regions(tree.get("regions"), line("regions"), frame)
    # Tripwires were called "lines" in early versions; accept either name, not both.
    tripwire_key = "lines" if "lines" in tree and "tripwires" not in tree else "tripwires"
    if "lines" in tree and "tripwires" in tree:
        v.problem(line("lines"), "lines", "use 'tripwires' (the new name) or 'lines', not both")
    tripwires = v.tripwires(
        tree.get(tripwire_key), line(tripwire_key), frame, {r.name for r in regions}, tripwire_key
    )
    analytics = v.analytics(tree.get("analytics"), line("analytics"))
    if tripwires and "tripwires" not in analytics:
        # Drawing a tripwire should just work, even in a config written before they existed.
        analytics = {**analytics, "tripwires": {}}
    config = Config(
        camera=camera,
        model=v.model(tree.get("model"), line("model"), needed=camera.source != "replay"),
        tracker=v.tracker(tree.get("tracker"), line("tracker")),
        history=v.history(tree.get("history"), line("history")),
        regions=regions,
        tripwires=tripwires,
        analytics=analytics,
        outputs=v.outputs(tree.get("outputs"), line("outputs")),
        web=v.web(tree.get("web"), line("web")),
    )
    if v.problems:
        v.problems.sort(key=lambda p: (p.line or 0, p.path))
        raise ConfigError(v.problems, filename)
    return config


def load_config(path: str | Path, *, check_files: bool = True) -> Config:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([Problem(None, "", f"cannot read file: {exc}")], path.name) from None
    config = parse_config(text, filename=path.name, base_dir=path.parent, check_files=check_files)
    return dataclasses.replace(config, source_path=path.resolve())


class ConfigWatcher:
    """Reloads the config when the file changes (FR-15), keeping the last valid one (FR-14)."""

    def __init__(self, path: str | Path, initial: Config, *, check_files: bool = True) -> None:
        self.path = Path(path)
        self.current = initial
        self.check_files = check_files
        self.last_error: ConfigError | None = None
        self._digest = self._read_digest()

    def _read_digest(self) -> str | None:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()
        except OSError:
            return None

    def poll(self) -> Config | None:
        """Return the new config if the file changed and is valid, else None."""
        digest = self._read_digest()
        if digest is None or digest == self._digest:
            return None
        self._digest = digest
        try:
            new = load_config(self.path, check_files=self.check_files)
        except ConfigError as exc:
            self.last_error = exc
            log.error("Config not applied; still running the last valid config.\n%s", exc.format())
            return None
        self.last_error = None
        self.current = new
        log.info("Config reloaded from %s", self.path)
        return new
