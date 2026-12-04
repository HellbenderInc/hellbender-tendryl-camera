import json

import pytest

from people_counter.config.edit import RegionEditError, replace_regions
from people_counter.config.loader import parse_config

YAML = """\
# My camera
camera:
  source: replay
  uri: x.jsonl   # recording

# ── Regions ──
regions:
  - name: Old   # will be lost
    polygon: [[0, 0], [10, 0], [10, 10]]

# ── Analytics ──
analytics:
  counter: {}
"""

NEW = [
    {"name": "Queue A", "polygon": [[100.4, 200], [300, 200], [300, 400]], "min_dwell_s": 5},
    {"name": "Door: east", "polygon": [[1, 2], [3, 4], [5, 6]], "min_dwell_s": 0},
]


def test_replaces_only_the_regions_block():
    out = replace_regions(YAML, NEW, is_json=False)
    assert out.startswith("# My camera\ncamera:\n  source: replay\n  uri: x.jsonl   # recording\n")
    assert "# ── Regions ──\nregions:\n  - name: Queue A\n" in out
    assert "    polygon: [[100, 200], [300, 200], [300, 400]]\n    min_dwell_s: 5\n" in out
    assert "\n\n# ── Analytics ──\nanalytics:\n  counter: {}\n" in out
    assert "Old" not in out
    cfg = parse_config(out, filename="c.yaml", base_dir=".", check_files=False)
    assert [r.name for r in cfg.regions] == ["Queue A", "Door: east"]
    assert cfg.regions[0].min_dwell_s == 5
    assert cfg.regions[1].min_dwell_s == 0


def test_regions_last_in_file_and_empty_list():
    text = "camera:\n  source: camera\nregions:\n  - name: A\n    polygon: [[0,0],[1,0],[1,1]]\n"
    assert replace_regions(text, [], is_json=False) == "camera:\n  source: camera\nregions: []\n"


def test_appends_when_there_are_no_regions():
    out = replace_regions("camera:\n  source: camera\n", NEW[:1], is_json=False)
    assert out.startswith("camera:\n  source: camera\n\nregions:\n  - name: Queue A\n")


def test_json_is_reserialised():
    text = json.dumps({"camera": {"source": "camera"}, "regions": []})
    data = json.loads(replace_regions(text, NEW, is_json=True))
    assert data["camera"] == {"source": "camera"}
    assert data["regions"][0] == {
        "name": "Queue A",
        "polygon": [[100, 200], [300, 200], [300, 400]],
        "min_dwell_s": 5,
    }
    assert "min_dwell_s" not in data["regions"][1]


@pytest.mark.parametrize(
    "bad",
    [None, [{"polygon": [[0, 0]]}], [{"name": "A", "polygon": [[0, "x"]]}], ["A"]],
)
def test_rejects_malformed_regions(bad):
    with pytest.raises(RegionEditError):
        replace_regions(YAML, bad, is_json=False)


def test_names_that_need_quoting_survive():
    out = replace_regions(
        YAML, [{"name": "#1 - yes", "polygon": [[0, 0], [1, 0], [1, 1]]}], is_json=False
    )
    cfg = parse_config(out, filename="c.yaml", base_dir=".", check_files=False)
    assert cfg.regions[0].name == "#1 - yes"


def test_saving_keeps_file_permissions(tmp_path):
    from people_counter.api import write_atomically

    path = tmp_path / "config.yaml"
    path.write_text("a: 1\n")
    path.chmod(0o644)
    write_atomically(path, "a: 2\n")
    assert path.stat().st_mode & 0o777 == 0o644
    assert path.read_text() == "a: 2\n"
    assert (tmp_path / "config.yaml.bak").read_text() == "a: 1\n"
