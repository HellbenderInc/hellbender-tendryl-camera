import json
from pathlib import Path

import pytest
import yaml

from people_counter.config import ConfigError, ConfigWatcher, load_config, parse_config

ROOT = Path(__file__).parent.parent


def parse(text: str, **kw):
    return parse_config(text, check_files=False, **kw)


def problems(text: str, **kw):
    with pytest.raises(ConfigError) as info:
        parse(text, **kw)
    return info.value.problems


def test_example_config_is_valid():
    config = load_config(ROOT / "config.example.yaml", check_files=False)
    assert [r.name for r in config.regions] == ["Queue A", "Entrance"]
    assert config.regions[0].min_dwell_s == 5
    assert set(config.analytics) == {"counter", "regions", "tripwires"}


def test_empty_file_gives_defaults():
    config = parse("")
    assert config.camera.width == 1920
    assert config.regions == ()
    assert set(config.analytics) == {"counter", "regions"}


def test_json_and_yaml_give_the_same_config():
    text = (ROOT / "config.example.yaml").read_text()
    as_json = json.dumps(yaml.safe_load(text))
    a = parse(text, base_dir=ROOT)
    b = parse(as_json, filename="config.json", base_dir=ROOT)
    assert a == b


def test_polygon_with_two_points_names_the_line():
    text = """\
regions:
  - name: Door
    polygon: [[0, 0], [10, 10]]
"""
    (p,) = problems(text)
    assert p.line == 3
    assert p.path == "regions[0].polygon"
    assert "at least 3 points" in p.message


def test_point_outside_frame():
    text = """\
camera:
  width: 640
  height: 480
regions:
  - name: R
    polygon:
      - [0, 0]
      - [700, 0]
      - [0, 100]
"""
    (p,) = problems(text)
    assert p.line == 8
    assert "outside the 640x480 frame" in p.message


def test_typo_gets_suggestion():
    (p,) = problems("regions:\n  - name: Q\n    polygon: [[0,0],[9,0],[9,9]]\n    min_dwel_s: 5\n")
    assert p.line == 4
    assert "did you mean 'min_dwell_s'" in p.message


def test_unknown_section_and_wrong_type_are_both_reported():
    errs = problems("camra:\n  fps: 3\nhistory:\n  interval_s: soon\n")
    assert [(e.line, e.path) for e in errs] == [(1, "camra"), (4, "history.interval_s")]
    assert "did you mean 'camera'" in errs[0].message


def test_duplicate_region_names():
    text = """\
regions:
  - name: A
    polygon: [[0,0],[9,0],[9,9]]
  - name: A
    polygon: [[0,0],[9,0],[9,9]]
"""
    (p,) = problems(text)
    assert p.line == 4
    assert "used twice" in p.message


def test_invalid_yaml_syntax_reports_line():
    (p,) = problems("camera:\n  width: 1920\n  height: [1080\n")
    assert p.line is not None
    assert "invalid YAML" in p.message


def test_invalid_json_syntax_reports_line():
    (p,) = problems('{\n  "camera": {\n    "width": 1920,\n  }\n}', filename="c.json")
    assert p.line in (3, 4)  # Python ≥3.13 points at the comma, older versions at the brace
    assert "invalid JSON" in p.message


def test_unknown_analytics_module():
    (p,) = problems("analytics:\n  counter: {}\n  heatmap: {}\n")
    assert p.line == 3
    assert "unknown analytics module 'heatmap'" in p.message


def test_source_needs_uri():
    (p,) = problems("camera:\n  source: rtsp\n")
    assert p.path == "camera.uri"


def test_missing_files_are_reported(tmp_path):
    with pytest.raises(ConfigError) as info:
        parse_config("model:\n  hef: nope.hef\n", base_dir=tmp_path)
    assert any("file not found" in p.message and p.line == 2 for p in info.value.problems)


def test_relative_paths_resolve_against_config_dir(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("history:\n  database: data/h.db\n")
    config = load_config(cfg, check_files=False)
    assert config.history.database == str((tmp_path / "data/h.db").resolve())


def test_error_message_format():
    with pytest.raises(ConfigError) as info:
        parse("tracker:\n  min_hits: 0\n", filename="config.yaml")
    assert str(info.value) == "config.yaml line 2 (tracker.min_hits): must be ≥ 1"


def test_watcher_keeps_last_valid_config(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("camera:\n  fps: 25\n")
    initial = load_config(path, check_files=False)
    watcher = ConfigWatcher(path, initial, check_files=False)
    assert watcher.poll() is None  # unchanged

    path.write_text("camera:\n  fps: -5\n")
    assert watcher.poll() is None
    assert watcher.current.camera.fps == 25
    assert watcher.last_error is not None
    assert watcher.last_error.problems[0].line == 2

    path.write_text("camera:\n  fps: 15\n")
    new = watcher.poll()
    assert new is not None and new.camera.fps == 15
    assert watcher.last_error is None


def test_replay_source_does_not_need_model_files(tmp_path):
    rec = tmp_path / "rec.jsonl"
    rec.write_text("")
    config = parse_config(
        f"camera:\n  source: replay\n  uri: {rec}\n", base_dir=tmp_path, check_files=True
    )
    assert config.camera.source == "replay"


def test_live_video_is_on_by_default_and_validated():
    assert parse("").web.live_video is True
    assert parse("web: {live_video: false}\n").web.live_video is False
    (p,) = problems("web:\n  live_video: true\n  live_video_fps: 60\n")
    assert p.line == 3 and p.path == "web.live_video_fps"
