"""The planner must know every live repeater near the area, and no dead ones."""
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import repeater_sync
import signal_planner as sp
from repeater_matching import RepeaterMatcher
from repeater_sync import merge_repeaters, sync_live, working_repeaters
from stage_c3_assessment_service import heard_repeaters_near

BOUNDS = dict(south=51.0, north=52.0, west=-3.0, east=-1.0)
SWINDON = (51.58, -1.78)


def key(number):
    return f'{number:064x}'


def rep(number, lat=51.5, lon=-1.5, name=None):
    return dict(public_key=key(number), name=name or f'R{number}', lat=lat, lon=lon)


# ------------------------------------------------ which repeaters still exist

@pytest.fixture
def directory_db(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters(public_key TEXT PRIMARY KEY,name TEXT NOT NULL,lat REAL,lon REAL)')
    return path


def working(path):
    with sqlite3.connect(path) as db:
        return working_repeaters(db)


def hear(path, *numbers):
    with patch.object(repeater_sync, 'download_live', return_value=None), \
            patch.object(repeater_sync, 'live_repeaters', return_value=[rep(n) for n in numbers]):
        sync_live(path)


def test_a_repeater_that_left_the_list_no_longer_counts(directory_db):
    merge_repeaters(directory_db, [rep(1), rep(2)])
    merge_repeaters(directory_db, [rep(2)])
    assert working(directory_db).listed == {key(2)}


def test_a_repeater_heard_live_counts_even_if_it_is_not_listed(directory_db):
    merge_repeaters(directory_db, [rep(1)])
    hear(directory_db, 5)
    found = working(directory_db)
    assert found.heard == {key(5)} and found.all == {key(1), key(5)}
    hear(directory_db, 6)
    assert working(directory_db).heard == {key(6)}


def test_a_listed_repeater_nobody_has_heard_for_a_month_no_longer_counts(directory_db):
    now = datetime(2026, 12, 31, tzinfo=timezone.utc).timestamp()
    entries = [dict(public_key=key(n), type='2', adv_name=f'R{n}', adv_lat='51.5', adv_lon='-1.5', updated_date=when)
               for n, when in ((1, '2026-12-30T22:52:51.000Z'), (2, '2026-03-02T21:00:06.000Z'), (3, None), (4, 'junk'))]
    with patch.object(repeater_sync, 'download_directory', return_value=entries), \
            patch.object(repeater_sync, 'MIN_REPEATERS', 1), patch.object(repeater_sync.time, 'time', return_value=now):
        repeater_sync.sync_repeaters(directory_db)
    # Without a readable date there is no reason to call it dead.
    assert working(directory_db).listed == {key(1), key(3), key(4)}


def test_before_the_first_sync_nothing_is_called_dead(directory_db):
    assert working(directory_db) is None
    hear(directory_db, 5)      # only half the picture: the full list has not arrived
    assert working(directory_db) is None


# ------------------------------------------------ repeaters heard on drives

def survey_db(packets, tracks=0):
    # Track points go in before and after, as neither the oldest nor newest rows may be enough.
    """packets: (repeater number, lat, lon, survey)."""
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''CREATE TABLE sessions(id TEXT PRIMARY KEY,survey_id TEXT);
        CREATE TABLE observations(id INTEGER PRIMARY KEY,session_id TEXT,kind TEXT,ts TEXT,lat REAL,lon REAL,
                                  rssi REAL,snr REAL,accuracy REAL,payload_hex TEXT,node_id TEXT);''')
    when = datetime.now(timezone.utc) - timedelta(days=1)
    rows = [(survey, 'packet', number, lat, lon) for number, lat, lon, survey in packets]
    track = [('s1', 'track', None, 51.62, -1.72)] * (tracks // 2)
    rows = track + rows + track
    for survey in {r[0] for r in rows}:
        db.execute('INSERT INTO sessions VALUES (?,?)', (survey, survey))
    for i, (survey, kind, number, lat, lon) in enumerate(rows):
        db.execute('INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex) VALUES (?,?,?,?,?,?,?,?,?)',
                   (survey, kind, (when + timedelta(milliseconds=i)).isoformat(), lat, lon,
                    -90 if number is not None else None, 5, 5, None if number is None else str(number)))
    return db


class Matcher(RepeaterMatcher):
    """The payload is the repeater's number, so these tests are not about IDs."""

    def classify(self, payload_hex, lat, lon):
        found = key(int(payload_hex))
        return dict(evidence='likely', repeater_key=found, candidate_key=None, width=2, match_method='id')


def heard_near(db, directory, limit=30, centre=SWINDON):
    return heard_repeaters_near(db, directory, BOUNDS, centre, Matcher(directory), limit=limit)[0]


def heard_twice(number, lat, lon):
    return [(number, lat, lon, survey) for survey in ('s1', 's2')]


def test_repeaters_near_the_terrain_centre_do_not_crowd_out_the_planned_place():
    crowd = [rep(n, 51.5, -2.0 + n*1e-4) for n in range(100, 250)]
    highworth = rep(1, 51.63, -1.71)
    db = survey_db(heard_twice(1, 51.62, -1.72))
    assert heard_near(db, crowd + [highworth]) == [key(1)]


def test_a_crowd_of_unheard_repeaters_beside_the_place_does_not_hide_a_heard_one():
    crowd = [rep(n, 51.58, -1.78 + n*1e-5) for n in range(100, 250)]
    db = survey_db(heard_twice(1, 51.62, -1.72))
    assert heard_near(db, crowd + [rep(1, 51.63, -1.71)]) == [key(1)]


def test_the_nearest_heard_repeaters_to_the_planned_place_come_first():
    directory = [rep(1, 51.5, -2.0), rep(2, 51.6, -1.8)]
    db = survey_db(heard_twice(1, 51.5, -1.99) + heard_twice(2, 51.6, -1.81))
    assert heard_near(db, directory, limit=1) == [key(2)]
    assert heard_near(db, directory, limit=1, centre=(51.5, -2.0)) == [key(1)]


def test_gps_track_points_do_not_push_receptions_out():
    db = survey_db(heard_twice(1, 51.62, -1.72), tracks=70_000)
    assert heard_near(db, [rep(1, 51.63, -1.71)]) == [key(1)]


def test_more_than_fifty_heard_repeaters_are_all_kept():
    directory = [rep(n, 51.3 + n*.005, -1.8) for n in range(1, 61)]
    db = survey_db([p for r, n in zip(directory, range(1, 61)) for p in heard_twice(n, r['lat'], -1.81)])
    assert len(heard_near(db, directory, limit=100)) == 60


# ------------------------------------------------ what the planner does with them

def test_only_heard_repeaters_are_offered_as_a_link():
    """A listed repeater may be off or in the wrong place: keep clear of it, do not rely on it."""
    from tests.test_signal_planner import free_space, weak_road, Matcher as ByPayload
    targets = sp.targets_from(sp.survey_squares(weak_road(), ByPayload(), sp.Squares(
        dict(south=51.5, west=-1.9, north=51.7, east=-1.6))))
    place = (51.62, -1.78, 200.)
    existing = {'listed': (51.63, -1.77), 'heard': (51.60, -1.70)}
    import time
    [site] = sp.assess_candidates([place], targets, existing, free_space, 12, dict(walker=27, repeater=27),
                                  0, time.monotonic()+20, linkable={'heard'})
    assert site['link']['public_key'] == 'heard'


def test_existing_repeaters_are_the_working_ones_near_the_area():
    from repeater_sync import Working
    area = dict(south=51.5, west=-1.9, north=51.7, east=-1.6)
    directory = [rep(1, 51.6, -1.7), rep(2, 51.6, -1.71), rep(3, 53.0, -1.7), rep(4, None, None), rep(5, 51.75, -1.7)]
    found = sp.existing_repeaters(directory, area, Working(listed={key(1), key(3), key(4)}, heard={key(5)}))
    assert set(found) == {key(1), key(5)}
    assert set(sp.existing_repeaters(directory, area, None)) == {key(1), key(2), key(5)}


# ------------------------------------------------ the whole route

@pytest.fixture
def planner(tmp_path, monkeypatch):
    """The real planning route, with flat terrain, one hill and a free-space radio engine."""
    import importlib
    import sys
    np, rasterio = pytest.importorskip('numpy'), pytest.importorskip('rasterio')
    from rasterio.transform import from_bounds
    from tests.test_signal_planner import free_space
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('DEM_DATA_DIR', str(tmp_path / 'dem'))
    (tmp_path / 'dem').mkdir()
    ground = np.full((400, 400), 100, 'float32')
    ground[198:202, 198:202] = 250          # a hill in the middle, at 51.6, -1.75
    with rasterio.open(tmp_path / 'dem' / 't.tif', 'w', driver='GTiff', width=400, height=400, count=1,
                       dtype='float32', crs='EPSG:4326', nodata=-9999,
                       transform=from_bounds(-1.9, 51.5, -1.6, 51.7, 400, 400)) as raster:
        raster.write(ground, 1)
    previous = sys.modules.pop('app', None)
    app = importlib.import_module('app')
    monkeypatch.setenv('RF_PROPAGATION_MODEL', 'crc_p1812')
    monkeypatch.setenv('RF_CRC_ENGINE', 'full')
    import crc_engine_config
    import site_heatmap
    monkeypatch.setattr(crc_engine_config.EngineConfig, 'from_env', classmethod(lambda cls: None))
    monkeypatch.setattr(sp, 'native_simulator', lambda *_: free_space)
    monkeypatch.setattr(site_heatmap, 'native_evidence_losses', lambda *_: {})
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO sessions(id,created_at,survey_id,segment_index) VALUES ('s','2026','s',0)")
        for i in range(8):
            db.execute("INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,accuracy,payload_hex) "
                       "VALUES ('s','packet',?,?,?,-120,5,'')",
                       ((datetime.now(timezone.utc) - timedelta(days=1, minutes=i)).isoformat(), 51.6, -1.78 + i*.008))

    def plan():
        reply = app.app.test_client().post('/api/lab/plan/signal', json=dict(
            area=dict(south=51.5, west=-1.9, north=51.7, east=-1.6), height=12, gain=3, site_type='open'))
        assert reply.status_code == 200, reply.get_json()
        return reply.get_json()
    yield plan, path
    sys.modules.pop('app', None)
    if previous:
        sys.modules['app'] = previous


HILL = (51.6, -1.75)


def on_the_hill(report):
    return [s for s in report['recommendations'] if sp.distance_km((s['lat'], s['lon']), HILL) < .5]


def test_no_suggestion_beside_a_live_repeater_no_drive_has_heard(planner):
    plan, path = planner
    assert on_the_hill(plan())
    merge_repeaters(path, [rep(9, 53, -1)])
    with patch.object(repeater_sync, 'download_live', return_value=None), \
            patch.object(repeater_sync, 'live_repeaters', return_value=[rep(1, *HILL)]):
        sync_live(path)
    report = plan()
    assert not on_the_hill(report) and report['summary']['existing_repeaters'] == 1


def test_a_place_becomes_free_again_when_its_repeater_has_gone(planner):
    plan, path = planner
    merge_repeaters(path, [rep(1, *HILL), rep(9, 53, -1)])
    assert not on_the_hill(plan())
    merge_repeaters(path, [rep(9, 53, -1)])
    assert on_the_hill(plan())


def test_a_live_repeater_can_be_the_link_without_any_drive_hearing_it(planner):
    plan, path = planner
    merge_repeaters(path, [rep(9, 53, -1)])
    hear_at = [rep(1, 51.65, -1.70, name='New one')]
    with patch.object(repeater_sync, 'download_live', return_value=None), \
            patch.object(repeater_sync, 'live_repeaters', return_value=hear_at):
        sync_live(path)
    link = plan()['recommendations'][0]['network_backhaul']
    assert link['state'] == 'pass' and link['preferred_repeater_name'] == 'New one'


def test_a_nearer_repeater_that_is_only_listed_is_not_promised_as_the_link(planner):
    plan, path = planner
    merge_repeaters(path, [rep(2, 51.615, -1.75, name='Only listed')])
    with patch.object(repeater_sync, 'download_live', return_value=None), \
            patch.object(repeater_sync, 'live_repeaters', return_value=[rep(1, 51.65, -1.70, name='Heard')]):
        sync_live(path)
    assert plan()['recommendations'][0]['network_backhaul']['preferred_repeater_name'] == 'Heard'


def test_the_planner_map_shows_only_working_repeaters(planner):
    import app
    _, path = planner

    def shown():
        reply = app.app.test_client().get('/api/lab/coverage-assessment/repeaters').get_json()
        return {r['public_key'] for r in reply['repeaters']}
    with sqlite3.connect(path) as db:
        db.execute('INSERT INTO repeaters VALUES (?,?,?,?)', (key(1), 'Old one', 51.6, -1.7))
    assert shown() == {key(1)}      # not synced yet, so nothing is known to have gone
    merge_repeaters(path, [rep(2, 51.6, -1.7)])
    assert shown() == {key(2)}
    hear(path, 1)
    assert shown() == {key(1), key(2)}
