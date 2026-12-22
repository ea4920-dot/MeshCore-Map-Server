"""Coverage Map D1-tagged visibility is independent of planner ranking."""
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_tmp = tempfile.TemporaryDirectory(prefix='meshcore-evidence-import-')
os.environ['DATA_DIR'] = _tmp.name

import app as server


def _utc(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def test_coverage_evidence_filters_keep_legacy_data_and_original_api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DB', tmp_path / 'wardriver.sqlite')
    server.init()
    with server.connect() as db:
        sessions = [
            ('d1-new', _utc(2), 'survey-new', 0),
            ('d1-old', _utc(90), 'survey-old', 0),
            ('legacy', _utc(1), None, None),
            ('no-accuracy', _utc(1), 'survey-no-accuracy', 0),
        ]
        for sid, date, survey, segment in sessions:
            db.execute('''INSERT INTO sessions(id,created_at,source,packets,track,survey_id,segment_index)
                          VALUES(?,?,?,1,0,?,?)''', (sid, date, 'test', survey, segment))
            db.execute('''INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex)
                          VALUES(?,'packet',?,51.5,-1.5,-95,2,?,NULL)''',
                       (sid, date, None if sid == 'no-accuracy' else 5.0))
        db.execute('''INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex)
                      VALUES('d1-new','track',?,51.5,-1.5,NULL,NULL,5,NULL)''', (_utc(2),))
    client = server.app.test_client()
    last_7 = client.get('/api/coverage?period=7&d1_only=1')
    assert last_7.status_code == 200
    result = last_7.get_json()
    assert result['shown'] == 1
    assert result['points'][0]['d1_tagged'] is True
    assert result['evidence_filter']['other_receptions'] == 2
    assert result['evidence_filter']['d1_tagged_gps_receptions'] == 1
    assert result['evidence_filter']['planner_inputs_unchanged'] is True
    last_30 = client.get('/api/coverage?period=30&d1_only=1').get_json()
    assert last_30['shown'] == 1
    lifetime = client.get('/api/coverage?period=all&d1_only=1').get_json()
    assert lifetime['shown'] == 2
    visible_other = client.get('/api/coverage?period=7&d1_only=0').get_json()
    assert visible_other['shown'] == 3
    assert sum(not p['d1_tagged'] for p in visible_other['points']) == 2
    original = client.get('/api/coverage').get_json()
    assert original['shown'] == 4
    assert original['evidence_filter']['d1_only'] is False
    for query in ('period=60', 'd1_only=yes', 'period=7&period=30', 'limit=abc'):
        assert client.get('/api/coverage?' + query).status_code == 400


def test_coverage_map_ui_filters_are_not_planner_controls():
    root = Path(__file__).resolve().parents[1]
    html = (root / 'templates/index.html').read_text()
    js = (root / 'static/js/reception-map.js').read_text()
    assert 'id="coveragePeriod"' in html
    assert 'id="showOtherEvidence"' not in html
    assert '<option value="all" selected>' in html
    assert "q.set('period',$('coveragePeriod').value)" in js
    # Every drive is shown; the filter stays available to API clients only.
    assert 'd1_only' not in js
    assert "color:'#fff'" not in js
    assert 'grid-template-rows' not in js
    planner = (root / 'static/js/repeater-planner.js').read_text()
    assert "fetch('/api/coverage?period=all'" in planner
    assert 'const source=plannerWardrivePoints' in planner
    assert 'meshcoreRefreshPlannerEvidence?.()' not in js
