"""Clearing history: the store, the engine's running totals, and the CLI."""

from sim import Walker, frames

from people_counter.cli import main
from people_counter.config import parse_config
from people_counter.engine import Engine
from people_counter.history import HistoryRow, HistoryStore

DOOR = """\
tracker: {id_reset_hour: -1}
tripwires:
  - name: Door
    points: [[600, 600], [1300, 600]]
"""


def test_engine_clear_deletes_rows_and_resets_line_totals():
    store = HistoryStore(":memory:")
    engine = Engine(parse_config(DOOR, check_files=False), store)
    walkers = [Walker([(t, 950, 300), (t + 4, 950, 900)]) for t in (0, 70)]
    for f in frames(walkers, 80):
        engine.process(f)
    assert engine.series()["tripwire:Door:in"] == 2
    assert store.query(0)

    assert engine.clear_history() > 0
    assert store.query(0) == []
    assert engine.series()["tripwire:Door:in"] == 0
    # The interval being counted when history was cleared isn't written afterwards.
    engine.close()
    assert store.query(0) == []


def test_cli_clears_the_database_when_the_service_is_not_running(tmp_path, capsys):
    db = tmp_path / "data" / "history.db"
    store = HistoryStore(db)
    store.write([HistoryRow(1_764_590_400, 60, "total", 1.0, 1, 5)])
    store.close()
    config = tmp_path / "config.yaml"
    # A port nothing listens on, so the CLI falls back to the file.
    config.write_text("camera: {source: replay, uri: x.jsonl}\nweb: {port: 1}\n")

    assert main(["clear-history", "-c", str(config), "--yes"]) == 0
    assert "Deleted 1 history rows" in capsys.readouterr().out
    assert HistoryStore(db).query(0) == []


def test_cli_asks_first(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text("camera: {source: replay, uri: x.jsonl}\nweb: {port: 1}\n")
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert main(["clear-history", "-c", str(config)]) == 1
    assert "Nothing deleted" in capsys.readouterr().out
