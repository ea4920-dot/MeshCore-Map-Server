"""D4 contextual reception is advisory, bounded and cannot change C3 ranking."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sqlite3

import pytest

from planning.reception_context import assess_planner_context

BOUNDS = {"south": 51.0, "north": 52.0, "west": -2.0, "east": -1.0}
SITES = [{"rank": 1, "lat": 51.5, "lon": -1.5},
         {"rank": 2, "lat": 51.8, "lon": -1.8}]
NOW = datetime(2026, 12, 6, tzinfo=timezone.utc).timestamp()


def _database(tmp_path, rows):
    path = tmp_path / "wardriver.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, survey_id TEXT);
            CREATE TABLE observations (
                id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL,
                rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT,
                session_id TEXT, accuracy REAL
            );
        """)
        for i, (kind, lat, lon, accuracy, survey, age_days) in enumerate(rows):
            sid = f"segment-{i}"
            db.execute("INSERT INTO sessions VALUES (?, ?)", (sid, survey))
            ts = datetime.fromtimestamp(NOW - age_days * 86400, timezone.utc).isoformat()
            db.execute(
                "INSERT INTO observations (kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id,accuracy)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (kind, ts, lat, lon, -105, 4, "deadbeef", "secret", sid, accuracy),
            )
    return path


def test_repeated_d1_surveys_and_rotated_segments(tmp_path):
    path = _database(tmp_path, [
        ("packet", 51.5, -1.5, 5, "survey-A", 1),
        ("packet", 51.5, -1.5, 5, "survey-A", 2),
        ("packet", 51.5, -1.5, 5, "survey-B", 3),
    ])
    before = tuple(sqlite3.connect(path).iterdump())
    result = assess_planner_context(path, BOUNDS, SITES, now=NOW)
    a, b = result["recommendations"]
    assert a["qualified_packet_count"] == 3
    assert a["recent_distinct_d1_surveys"] == 2
    assert a["evidence_quality"] == "repeated_recent_reception"
    assert a["candidate_rf_verified"] is False
    assert b["qualified_packet_count"] == 0
    assert b["reason"] == "no_qualifying_reception_in_supplied_sample"
    assert tuple(sqlite3.connect(path).iterdump()) == before
    assert "deadbeef" not in str(result) and "secret" not in str(result)
    assert "survey-A" not in str(result)


def test_legacy_not_independent(tmp_path):
    path = _database(tmp_path, [
        ("packet", 51.5, -1.5, 5, None, 1),
        ("packet", 51.5, -1.5, 5, None, 2),
        ("packet", 51.5, -1.5, 5, None, 3),
    ])
    a = assess_planner_context(path, BOUNDS, SITES, now=NOW)["recommendations"][0]
    assert a["evidence_quality"] == "recent_legacy_or_unidentified_survey"
    assert a["recent_distinct_d1_surveys"] == 0


def test_gps_boundary_uncertainty_and_track_excluded(tmp_path):
    path = _database(tmp_path, [
        ("packet", 51.5, -1.5, None, "A", 1),
        ("packet", 51.5, -1.5, 0, "A", 1),
        ("packet", 51.5, -1.5, 1500, "A", 1),
        ("track", 51.5, -1.5, 5, "A", 1),
        ("packet", 51.5, -1.5, 5, "A", 1),
    ])
    a = assess_planner_context(path, BOUNDS, SITES, now=NOW)["recommendations"][0]
    assert a["qualified_packet_count"] == 1
    assert a["evidence_quality"] == "limited_recent_survey_evidence"


def test_old_packet_not_recent(tmp_path):
    path = _database(tmp_path, [("packet", 51.5, -1.5, 5, "A", 200)])
    a = assess_planner_context(path, BOUNDS, SITES, now=NOW)["recommendations"][0]
    assert a["historical_packet_count"] == 1
    assert a["recent_packet_count"] == 0
    assert a["evidence_quality"] == "historical_reception_only"


def test_sampled_scan_is_explicit_and_not_absence(tmp_path):
    rows = [("packet", 51.5, -1.5, 5, "A", 1)] * 40
    path = _database(tmp_path, rows)
    result = assess_planner_context(path, BOUNDS, SITES, row_limit=32, now=NOW)
    assert result["sampled"] is True
    assert result["status"] == "partial_sample"
    assert result["recommendations"][1]["observation_scope"] == "partial_sample_only"
    assert "not exhaustive" in " ".join(result["limitations"])


def test_no_database_creation_and_no_sites(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        assess_planner_context(missing, BOUNDS, SITES, now=NOW)
    assert not missing.exists()
    assert assess_planner_context(missing, BOUNDS, [], now=NOW)["status"] == "no_recommendations"


@pytest.mark.parametrize("limit", [0, 31, 10001, True])
def test_rejects_invalid_limits(tmp_path, limit):
    with pytest.raises(ValueError):
        assess_planner_context(tmp_path / "missing", BOUNDS, SITES, row_limit=limit, now=NOW)


def test_invalid_site_rejected(tmp_path):
    with pytest.raises(ValueError):
        assess_planner_context(tmp_path / "missing", BOUNDS, [{"lat": 999, "lon": 0}], now=NOW)
