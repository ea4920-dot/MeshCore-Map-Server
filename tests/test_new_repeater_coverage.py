"""Weak places a newer repeater probably covers now are not planned for again."""
from datetime import datetime, timedelta, timezone
import sqlite3
import time
from unittest.mock import patch

import pytest

import repeater_sync
import signal_planner as sp
from repeater_sync import merge_repeaters, repeaters_since
from tests.test_planner_sees_live_repeaters import directory_db, hear, key, planner, rep  # noqa: F401
from tests.test_signal_planner import AREA, Matcher, free_space, packet

NEW = (51.6, -1.75)
ADDED = datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()


def model(place):
    """What the engine predicts there with no extra loss."""
    with free_space(NEW, 10, 2) as loss_at:
        return 27 - loss_at(*place)


def heard_after(extra, squares=8, key='new', day=20):
    """The new repeater, measured `extra` dB weaker than predicted, in squares along a road."""
    places = [(51.62, -1.80 + i*.008) for i in range(squares)]
    return [packet(*p, model(p) - extra, key, day=day) for p in places]


def find(rows, since=None, repeaters=None, **options):
    grid = sp.Squares(AREA)
    squares = sp.survey_squares(rows, Matcher(), grid)
    sp.mark_newly_covered(squares, rows, Matcher(), grid, {'new': NEW} if repeaters is None else repeaters,
                          {'new': ADDED} if since is None else since, free_space, 27, time.monotonic()+20, **options)
    return squares, grid


OLD_WEAK = (51.598, -1.748)       # right beside the new repeater, driven before it existed


def at(result, place=OLD_WEAK):
    squares, grid = result
    return squares[grid.key(*place)]


def test_a_place_beside_a_newer_repeater_is_probably_covered():
    square = at(find([packet(*OLD_WEAK, -120, 'far', day=1)] + heard_after(10)))
    assert square['state'] == 'likely' and square['likely_from'] == 'new' and square['weight'] == 0


def test_a_place_driven_since_keeps_what_was_measured():
    elsewhere = packet(51.55, -1.85, -120, 'far', day=1)      # so there is still something to work out
    square = at(find([elsewhere, packet(*OLD_WEAK, -120, 'far', day=12)] + heard_after(10)))
    assert square['state'] == 'weak' and square['weight'] > 0


def test_the_repeater_must_have_been_heard_in_enough_places():
    old = packet(*OLD_WEAK, -120, 'far', day=1)
    assert at(find([old] + heard_after(10, squares=sp.MIN_PROOF_SQUARES - 1)))['state'] == 'weak'
    assert at(find([old] + heard_after(10, squares=sp.MIN_PROOF_SQUARES)))['state'] == 'likely'


def test_a_repeater_measured_weak_does_not_cover_what_terrain_alone_says():
    place = (51.598, -1.72)
    old = packet(*place, -120, 'far', day=1)
    spare = model(place) - sp.GOOD_DBM
    assert at(find([old] + heard_after(spare - sp.PROOF_MARGIN_DB - 1)), place)['state'] == 'likely'
    assert at(find([old] + heard_after(spare - sp.PROOF_MARGIN_DB + 1)), place)['state'] == 'weak'


def test_what_it_measured_before_it_moved_does_not_count():
    rows = [packet(*OLD_WEAK, -120, 'far', day=1)] + heard_after(10, day=5)
    earlier = datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp()
    # Another repeater arrived before those receptions, so they are looked at.
    assert at(find(rows, since={'new': ADDED, 'other': earlier},
                   repeaters={'new': NEW, 'other': (51.69, -1.61)}))['state'] == 'weak'


def test_unknown_dates_and_gone_repeaters_change_nothing():
    rows = [packet(*OLD_WEAK, -120, 'far', day=1)] + heard_after(10)
    assert at(find(rows, since={}))['state'] == 'weak'
    assert at(find(rows, repeaters={}))['state'] == 'weak'


def test_good_places_stay_good():
    assert at(find([packet(*OLD_WEAK, -90, 'far', day=1)] + heard_after(10)))['state'] == 'good'


# ------------------------------------------------ since when a repeater has been there

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)


def since(path):
    with sqlite3.connect(path) as db:
        return repeaters_since(db)


@pytest.fixture
def clock():
    with patch.object(repeater_sync, 'utc_now', return_value=NOW):
        yield


def sync(path, *entries):
    document = [dict(public_key=key(n), type='2', adv_name=f'R{n}', adv_lat=str(lat), adv_lon='-1.5',
                     updated_date='2026-12-31T00:00:00.000Z', inserted_date=added) for n, lat, added in entries]
    with patch.object(repeater_sync, 'download_directory', return_value=document), \
            patch.object(repeater_sync, 'MIN_REPEATERS', 1):
        repeater_sync.sync_repeaters(path)


def test_the_list_says_when_a_repeater_was_added(directory_db, clock):
    sync(directory_db, (1, 51.5, '2026-12-22T08:00:00.000Z'), (2, 51.5, None), (3, 51.5, 'junk'))
    assert since(directory_db) == {key(1): datetime(2026, 12, 22, 8, tzinfo=timezone.utc).timestamp()}


def test_a_moved_repeater_counts_from_the_move(directory_db, clock):
    entry = '2026-05-06T00:00:00.000Z'
    sync(directory_db, (1, 51.5, entry), (2, 51.5, entry))
    sync(directory_db, (1, 51.6, entry), (2, 51.5005, entry))      # 11 km, and 55 m
    found = since(directory_db)
    assert found[key(1)] == NOW.timestamp() and found[key(2)] < NOW.timestamp()
    sync(directory_db, (1, 51.6, entry), (2, 51.5005, entry))      # the list still says May
    assert since(directory_db)[key(1)] == NOW.timestamp()


def test_being_listed_again_does_not_make_it_new(directory_db, clock):
    sync(directory_db, (1, 51.5, '2026-05-06T00:00:00.000Z'))
    first = since(directory_db)
    sync(directory_db, (1, 51.5, '2026-12-22T08:00:00.000Z'))
    assert since(directory_db) == first


def test_a_repeater_first_heard_live_counts_from_then(directory_db, clock):
    hear(directory_db, 5)
    assert since(directory_db) == {}      # the first look: it may have been there for years
    sync(directory_db, (1, 51.5, None))
    hear(directory_db, 5, 6)
    assert since(directory_db) == {key(6): NOW.timestamp()}


# ------------------------------------------------ the page

def test_the_plan_says_which_repeater_without_saying_when_it_was_driven(planner):
    plan, path = planner
    report = plan()
    assert report['summary']['likely'] == 0
    assert all(set(q) == {'bounds', 'state', 'days', 'signal_dbm', 'fixed_by', 'likely_from'} for q in report['squares'])


def test_the_planning_route_uses_the_recorded_dates(planner, monkeypatch):
    import app
    from repeater_matching import RepeaterMatcher

    class ByNumber(RepeaterMatcher):
        def classify(self, payload_hex, lat, lon):
            return dict(evidence='likely', repeater_key=key(int(payload_hex or 0)), candidate_key=None,
                        width=2, match_method='id')

    plan, path = planner
    monkeypatch.setattr(app, 'load_matcher', lambda db, directory: ByNumber(directory))
    now = datetime.now(timezone.utc)
    with sqlite3.connect(path) as db:
        for i in range(8):
            place = (51.62, -1.80 + i*.008)
            db.execute("INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,accuracy,payload_hex) "
                       "VALUES ('s','packet',?,?,?,?,5,'1')",
                       ((now - timedelta(hours=1, minutes=i)).isoformat(), *place, model(place) - 10))
    merge_repeaters(path, [rep(1, *NEW, name='Newcomer')])      # no date for it yet
    assert plan()['summary']['likely'] == 0
    merge_repeaters(path, [rep(1, *NEW, name='Newcomer')], added={key(1): (now - timedelta(hours=12)).timestamp()})
    report = plan()
    assert report['summary']['likely'] > 0
    assert {q['likely_from'] for q in report['squares'] if q['state'] == 'likely'} == {'Newcomer'}


def test_the_page_shows_the_version_that_was_built(monkeypatch):
    import app
    monkeypatch.setitem(app.app.jinja_env.globals, 'app_version', 'v9.8.7')
    page = app.app.test_client().get('/').get_data(as_text=True)
    assert '>v9.8.7<' in page
    import re
    assert set(re.findall(r'\?v=([^"]+)', page)) == {'v9.8.7'}      # browsers fetch new files after an update
