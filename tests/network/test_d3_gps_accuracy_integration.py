"""D3.3: real SQLite GPS accuracy reaches the spatial evidence engine."""
from datetime import datetime, timezone
import sqlite3

from rf.coverage_grid import generate_coverage_grid
from network.current_evidence import load_bounded_observations
from network.spatial_evidence import assess_spatial_coverage

BOUNDARY = {'west': -1.78, 'east': -1.76, 'south': 51.54, 'north': 51.56}
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def _database(tmp_path, *, with_accuracy=True, with_surveys=True):
    path = tmp_path / 'observations.sqlite'
    with sqlite3.connect(path) as db:
        if with_surveys:
            db.execute('CREATE TABLE sessions (id TEXT PRIMARY KEY, survey_id TEXT)')
        cols = 'id INTEGER PRIMARY KEY, session_id TEXT, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT'
        if with_accuracy:
            cols += ', accuracy REAL'
        db.execute('CREATE TABLE observations (' + cols + ')')
    return path


def _insert(path, sid, lat, lon, *, accuracy=None, survey=None):
    with sqlite3.connect(path) as db:
        if survey is not None:
            db.execute('INSERT OR IGNORE INTO sessions(id,survey_id) VALUES (?,?)', (sid, survey))
        db.execute('INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id' +
                   (',accuracy' if accuracy is not None else '') + ') VALUES (?,?,?,?,?,?,?,?,?' +
                   (',?' if accuracy is not None else '') + ')',
                   (sid, 'packet', NOW.isoformat(), lat, lon, -115, -7, 'aabb', None) +
                   ((accuracy,) if accuracy is not None else ()))


def _load(path, limit=32):
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        return load_bounded_observations(db, BOUNDARY, limit)


def _grid():
    grid = generate_coverage_grid(BOUNDARY, 400)
    cell = next(c for c in grid['cells'] if not c['clipped'])
    model = [{'cell_id': c['cell_id'], 'proposed_local_state': 'pass'} for c in grid['cells']]
    return grid, cell, model


def test_real_accuracy_and_d1_survey_reach_spatial_join(tmp_path):
    grid, cell, model = _grid()
    p = cell['sample_point']
    path = _database(tmp_path)
    _insert(path, 'segment-1', p['lat'], p['lon'], accuracy=4.0, survey='survey-A')
    _insert(path, 'segment-2', p['lat'], p['lon'], accuracy=4.0, survey='survey-B')
    rows, meta = _load(path)
    assert not meta['sampled']
    assert {r['gps_accuracy_m'] for r in rows} == {4.0}
    assert {r['survey_id'] for r in rows} == {'survey-A', 'survey-B'}
    report = assess_spatial_coverage(grid, model, rows, boundary=BOUNDARY,
                                     now=NOW.timestamp(), scan_completeness='complete')
    assert report['summary']['spatial_join']['assigned_packets'] == 2
    target = next(c for c in report['cells'] if c['cell_id'] == ','.join(map(str, cell['cell_id'])))
    assert target['recent_distinct_d1_surveys'] == 2


def test_missing_accuracy_is_not_fabricated(tmp_path):
    grid, cell, model = _grid()
    p = cell['sample_point']
    path = _database(tmp_path)
    _insert(path, 'segment-1', p['lat'], p['lon'], survey='survey-A')
    rows, _ = _load(path)
    assert rows[0]['gps_accuracy_m'] is None
    report = assess_spatial_coverage(grid, model, rows, boundary=BOUNDARY,
                                     now=NOW.timestamp(), scan_completeness='complete')
    assert report['summary']['spatial_join']['assigned_packets'] == 0
    assert report['summary']['spatial_join']['missing_or_invalid_gps_accuracy'] == 1


def test_zero_accuracy_is_not_promoted_to_precision(tmp_path):
    grid, cell, model = _grid()
    p = cell['sample_point']
    path = _database(tmp_path)
    _insert(path, 'segment-1', p['lat'], p['lon'], accuracy=0, survey='survey-A')
    rows, _ = _load(path)
    assert rows[0]['gps_accuracy_m'] == 0
    report = assess_spatial_coverage(grid, model, rows, boundary=BOUNDARY,
                                     now=NOW.timestamp(), scan_completeness='complete')
    assert report['summary']['spatial_join']['assigned_packets'] == 0


def test_old_fixture_without_accuracy_or_survey_still_loads(tmp_path):
    grid, cell, _ = _grid()
    p = cell['sample_point']
    path = _database(tmp_path, with_accuracy=False, with_surveys=False)
    _insert(path, 'legacy-1', p['lat'], p['lon'])
    rows, _ = _load(path)
    assert len(rows) == 1
    assert rows[0]['gps_accuracy_m'] is None
    assert 'survey_id' not in rows[0]


def test_legacy_database_with_accuracy_but_no_survey(tmp_path):
    grid, cell, _ = _grid()
    p = cell['sample_point']
    path = _database(tmp_path, with_surveys=False)
    _insert(path, 'legacy-1', p['lat'], p['lon'], accuracy=6.5)
    rows, _ = _load(path)
    assert rows[0]['gps_accuracy_m'] == 6.5
    assert 'survey_id' not in rows[0]


def test_sampled_rows_keep_accuracy_and_partial_flag(tmp_path):
    grid, cell, _ = _grid()
    p = cell['sample_point']
    path = _database(tmp_path)
    for i in range(40):
        _insert(path, f'segment-{i}', p['lat'], p['lon'], accuracy=7.5, survey=f'survey-{i}')
    rows, meta = _load(path, 32)
    assert meta['sampled'] is True
    assert meta['coverage_completeness'] == 'partial'
    assert rows and all(r['gps_accuracy_m'] == 7.5 for r in rows)
    assert all(r['survey_id'].startswith('survey-') for r in rows)
