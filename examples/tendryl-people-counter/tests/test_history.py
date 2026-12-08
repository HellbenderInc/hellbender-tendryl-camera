import io

from people_counter.history import HistoryAggregator, HistoryRow, HistoryStore

T = 1_764_590_400  # aligned to a minute


def test_aggregates_average_and_peak_per_interval():
    agg = HistoryAggregator(60)
    for i, n in enumerate([1, 2, 3, 2]):
        assert agg.add(T + i, {"total": n, "region:A": n - 1}) == []
    rows = agg.add(T + 60, {"total": 0})
    by_series = {r.series: r for r in rows}
    assert by_series["total"].average == 2.0
    assert by_series["total"].peak == 3
    assert by_series["total"].samples == 4
    assert by_series["region:A"].average == 1.0
    assert by_series["region:A"].ts_start == T


def test_intervals_align_to_clock():
    agg = HistoryAggregator(60)
    agg.add(T + 59.9, {"total": 1})
    rows = agg.add(T + 60.0, {"total": 1})
    assert rows[0].ts_start == T


def test_flush_closes_partial_interval():
    agg = HistoryAggregator(60)
    agg.add(T + 5, {"total": 4})
    assert [r.peak for r in agg.flush()] == [4]
    assert agg.flush() == []


def test_store_round_trip_and_query_filters():
    store = HistoryStore(":memory:")
    store.write(
        [HistoryRow(T, 60, "total", 2.0, 3, 10), HistoryRow(T + 60, 60, "total", 1.0, 1, 10)]
    )
    store.write([HistoryRow(T, 60, "region:A", 1.0, 1, 10)])
    assert len(store.query(T)) == 3
    assert len(store.query(T + 60)) == 1
    assert [r.series for r in store.query(T, series=["region:A"])] == ["region:A"]
    assert store.series_names() == ["region:A", "total"]


def test_restart_mid_interval_merges_rows():
    store = HistoryStore(":memory:")
    store.write([HistoryRow(T, 60, "total", 2.0, 5, 10)])
    store.write([HistoryRow(T, 60, "total", 4.0, 3, 30)])
    (row,) = store.query(T)
    assert row.average == 3.5
    assert row.peak == 5
    assert row.samples == 40


def test_retention_deletes_old_rows():
    store = HistoryStore(":memory:")
    store.write(
        [HistoryRow(T - 31 * 86400, 60, "total", 1, 1, 1), HistoryRow(T, 60, "total", 1, 1, 1)]
    )
    assert store.delete_older_than(30, now=T) == 1
    assert len(store.query(0)) == 1


def test_csv_export():
    store = HistoryStore(":memory:")
    store.write([HistoryRow(T, 60, "total", 2.345, 3, 10)])
    out = io.StringIO()
    assert store.export_csv(out, 0) == 1
    lines = out.getvalue().strip().splitlines()
    assert lines[0] == "interval_start,interval_s,series,average,peak,unique_people"
    assert lines[1].endswith(",60,total,2.35,3,")


def test_storage_estimate_for_30_days(tmp_path):
    """30 days, 60 s interval, 6 series must stay far below the 500 MB target."""
    store = HistoryStore(tmp_path / "h.db")
    series = ["total", "outside", "region:A", "region:B", "region:C", "region:D"]
    rows = [HistoryRow(T + i * 60, 60, s, 3.21, 7, 1800) for i in range(30 * 1440) for s in series]
    store.write(rows)
    store.close()
    size_mb = (tmp_path / "h.db").stat().st_size / 1e6
    assert size_mb < 50


def test_bucket_rows_weights_by_samples_and_keeps_gaps():
    from people_counter.history import bucket_rows

    rows = [
        HistoryRow(T, 60, "total", 2.0, 3, 10),
        HistoryRow(T + 60, 60, "total", 4.0, 5, 30),
        HistoryRow(T + 600, 60, "total", 1.0, 1, 10),
    ]
    out = bucket_rows(rows, T, T + 900, 300)
    assert [b["t"] for b in out] == [T, T + 300, T + 600]
    assert out[0] == {"t": T, "average": 3.5, "peak": 5, "unique": None}
    assert out[1]["average"] is None
    assert out[2]["peak"] == 1


def test_unique_people_per_interval_and_carry_over():
    agg = HistoryAggregator(60)
    agg.add(T + 1, {"total": 2}, {"total": {1, 2}})
    agg.add(T + 30, {"total": 2}, {"total": {2, 3}})  # 1 left, 3 arrived
    rows = agg.add(T + 61, {"total": 2}, {"total": {3, 4}})  # 3 stays into the next minute
    assert (rows[0].unique, rows[0].entered) == (3, 3)
    assert agg.current()["total"]["unique"] == 2
    assert agg.current()["total"]["entered"] == 1  # only 4 is new
    rows = agg.flush()
    assert (rows[0].unique, rows[0].entered) == (2, 1)


def test_no_carry_over_across_a_gap():
    agg = HistoryAggregator(60)
    agg.add(T + 1, {"total": 1}, {"total": {7}})
    rows = agg.add(T + 600, {"total": 1}, {"total": {7}})
    assert rows[0].entered == 1
    assert agg.flush()[0].entered == 1


def test_series_without_members_have_no_unique_count():
    agg = HistoryAggregator(60)
    agg.add(T, {"total": 1})
    row = agg.flush()[0]
    assert row.unique is None and row.entered is None


def test_bucket_unique_counts_someone_staying_once():
    from people_counter.history import bucket_rows

    rows = [
        HistoryRow(T, 60, "total", 1.0, 1, 30, unique=2, entered=2),
        HistoryRow(T + 60, 60, "total", 1.0, 1, 30, unique=2, entered=1),
        HistoryRow(T + 120, 60, "total", 1.0, 1, 30, unique=1, entered=0),
    ]
    assert bucket_rows(rows, T, T + 300, 300)[0]["unique"] == 3


def test_store_round_trips_unique_and_migrates_old_databases(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE history (ts_start INTEGER NOT NULL, interval_s INTEGER NOT NULL,"
        " series TEXT NOT NULL, average REAL NOT NULL, peak INTEGER NOT NULL,"
        " samples INTEGER NOT NULL, PRIMARY KEY (series, ts_start))"
    )
    db.execute("INSERT INTO history VALUES (?, 60, 'total', 1.0, 1, 5)", (T,))
    db.commit()
    db.close()
    store = HistoryStore(path)
    store.write([HistoryRow(T + 60, 60, "total", 1.0, 2, 5, unique=4, entered=3)])
    store.write([HistoryRow(T + 60, 60, "total", 1.0, 2, 5, unique=1, entered=1)])
    old, new = store.query(0)
    assert old.unique is None
    assert (new.unique, new.entered) == (5, 4)


def test_today_counts_people_staying_across_intervals_once():
    import time
    from types import SimpleNamespace

    import pytest

    from people_counter.api import local_midnight, today_summary

    now = time.time()
    if now - local_midnight(now) < 600:
        pytest.skip("too close to midnight")
    start = int((now - 300) // 60) * 60
    store = HistoryStore(":memory:")
    store.write(
        [
            HistoryRow(start, 60, "total", 1.5, 2, 30, unique=3, entered=3),
            HistoryRow(start + 60, 60, "total", 1.0, 1, 30, unique=2, entered=1),
        ]
    )
    agg = HistoryAggregator(60)
    agg.add(now, {"total": 1}, {"total": {42}})  # someone new in the open interval
    app = SimpleNamespace(store=store, engine=SimpleNamespace(aggregator=agg))
    today = today_summary(app)["total"]
    assert today["unique"] == 3 + 1 + 1
    assert today["peak"] == 2


def test_summarize_range():
    from people_counter.history import summarize

    rows = [
        HistoryRow(T + 60, 60, "total", 1.0, 4, 30, unique=5, entered=2),
        HistoryRow(T, 60, "total", 1.0, 2, 30, unique=3, entered=3),
    ]
    out = summarize(rows, {"average": 1.0, "peak": 1, "unique": 1, "entered": 1})
    assert out == {"peak": 4, "peak_at": T + 60, "unique": 3 + 2 + 1}
    assert summarize([], {"average": 1.0, "peak": 2, "unique": 2, "entered": 0})["unique"] == 2
