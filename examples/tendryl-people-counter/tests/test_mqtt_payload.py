from people_counter.outputs.mqtt import counts_payload


def test_payload_matches_documented_schema():
    series = {"total": 7, "outside": 2, "region:Queue A": 3, "region:Entrance": 2}
    p = counts_payload(1_764_597_900.0, "hb-tendryl", series)
    assert p == {
        "schema": 1,
        "device": "hb-tendryl",
        "timestamp": "2025-12-01T14:05:00+00:00",
        "total": 7,
        "outside": 2,
        "regions": {"Queue A": 3, "Entrance": 2},
        "tripwires": {},
        "other": {},
    }


def test_payload_without_regions():
    p = counts_payload(0, "cam", {"total": 1})
    assert p["outside"] is None
    assert p["regions"] == {}


def test_series_from_other_modules_go_under_other():
    p = counts_payload(0, "cam", {"total": 3, "lingering": 1, "region:A": 2, "outside": 1})
    assert p["other"] == {"lingering": 1}
    assert p["regions"] == {"A": 2}
