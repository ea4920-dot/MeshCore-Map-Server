"""Fixture tests: actual planner evidence logic, no fabricated packet identity."""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
from planning.repeater_planner import collect_planning_evidence
from create_synthetic_wardrive import create

AREA = {'south':51.53, 'north':51.60, 'west':-1.86, 'east':-1.67}

@pytest.fixture
def synthetic_db(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    create(path)
    return path

def test_fixture_has_three_survey_sessions_and_distinct_signal_zones(synthetic_db):
    with sqlite3.connect(synthetic_db) as db:
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM observations WHERE kind='track'").fetchone()[0] == 270
        assert db.execute("SELECT COUNT(*) FROM observations WHERE kind='packet'").fetchone()[0] > 100
        assert db.execute("SELECT COUNT(*) FROM observations WHERE kind='packet' AND rssi <= -110").fetchone()[0] > 0
        assert db.execute("SELECT COUNT(*) FROM observations WHERE kind='packet' AND rssi > -100").fetchone()[0] > 0
        assert db.execute("SELECT COUNT(*) FROM observations WHERE payload_hex IS NOT NULL").fetchone()[0] == 0

def test_real_planner_detects_weak_and_uncertain_evidence(synthetic_db):
    db = sqlite3.connect(synthetic_db)
    db.row_factory = sqlite3.Row
    with db:
        rows = [dict(r) for r in db.execute('SELECT * FROM observations ORDER BY id')]
        repeaters = [dict(r) for r in db.execute('SELECT * FROM repeaters')]
    result = collect_planning_evidence(rows, repeaters, AREA)
    survey = result['survey']
    assert survey['track_sessions'] == 3
    assert survey['packet_reception_count'] > 0
    assert survey['weak_reception_cells'] > 0
    assert survey['surveyed_uncertain_cells'] > 0
    assert result['diagnostics']['unique_last_hop_matches'] == 0

def test_generator_refuses_to_overwrite(synthetic_db):
    with pytest.raises(FileExistsError):
        create(synthetic_db)
