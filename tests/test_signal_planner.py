"""The planner must fix weak driven places, never credit unvisited ones."""
from contextlib import contextmanager
import math
import time

import pytest

import signal_planner as sp

AREA = dict(south=51.5, west=-1.9, north=51.7, east=-1.6)


class Matcher:
    def classify(self, payload, lat, lon):
        return {'repeater_key': payload}


def packet(lat, lon, rssi, key='a', day=1):
    return dict(kind='packet', ts=f'2026-12-{day:02d}T10:00:00Z', lat=lat, lon=lon, rssi=rssi, payload_hex=key)


def track(lat, lon):
    return dict(kind='track', ts='2026-12-01T10:00:00Z', lat=lat, lon=lon, rssi=None, payload_hex=None)


def classify(rows):
    return list(sp.survey_squares(rows, Matcher(), sp.Squares(AREA)).values())


def test_square_uses_the_best_repeater_heard_there():
    [square] = classify([packet(51.6, -1.8, -120, 'far'), packet(51.6, -1.8, -90, 'near')])
    assert square['state'] == 'good' and square['weight'] == 0
    [square] = classify([packet(51.6, -1.8, -120, 'far'), packet(51.6, -1.8, -118, 'near')])
    assert square['state'] == 'weak' and square['signal_dbm'] == -118


def test_places_driven_often_matter_more():
    once, often = classify([packet(51.6, -1.8, -120)] + [packet(51.65, -1.7, -120, day=d) for d in (1, 2, 3)])
    assert once['weight'] < often['weight'] == 1


def test_silence_counts_only_away_from_good_signal():
    quiet = [track(51.65, -1.7)] * 3
    assert classify(quiet)[0]['state'] == 'silent'
    assert classify(quiet[:2]) == []
    step = sp.Squares(AREA).dlat
    assert {s['state'] for s in classify(quiet + [packet(51.65 + step, -1.7, -80)])} == {'good'}


@contextmanager
def free_space(place, height, receiver_height):
    yield lambda lat, lon: 95 + 25*math.log10(max(.05, sp.distance_km(place, (lat, lon))))


def assess(rows, candidates, extra=0, repeaters=None):
    squares = sp.survey_squares(rows, Matcher(), sp.Squares(AREA))
    targets = sp.targets_from(squares)
    found = sp.assess_candidates(candidates, targets, repeaters or {'a': (51.6, -1.75)}, free_space, 12,
                                 dict(walker=27, repeater=27), extra, time.monotonic()+20)
    return sp.choose_sites(found, targets)


def weak_road(lat=51.6):
    return [packet(lat, -1.8 + i*.008, -120) for i in range(6)]


def test_unvisited_countryside_earns_nothing():
    near, empty = (51.605, -1.78, 200.), (51.69, -1.61, 300.)
    sites = assess(weak_road(), [empty, near], extra=20)
    assert [s['place'] for s in sites] == [near[:2]]


def test_measured_loss_reduces_what_a_site_can_fix():
    site = [(51.62, -1.78, 200.)]
    assert len(assess(weak_road(), site)[0]['fixed']) == 6
    assert assess(weak_road(), site, extra=40) == []


def test_second_site_is_judged_on_what_is_left():
    rows = weak_road() + weak_road(51.69)
    sites = assess(rows, [(51.601, -1.78, 1.), (51.603, -1.75, 1.), (51.689, -1.78, 1.)], extra=25)
    fixed = [i for s in sites for i in s['fixed']]
    assert len(fixed) == len(set(fixed)) and len(sites) == 2


def test_linked_site_beats_an_isolated_one():
    base = dict(ground_m=1, signals={})
    targets = [dict(weight=1, share=1)]*5
    alone = dict(base, place=(51.6, -1.8), fixes=[0, 1, 2, 3, 4], link=dict(state='fail'))
    linked = dict(base, place=(51.65, -1.7), fixes=[0, 1, 2], link=dict(state='pass'))
    assert sp.choose_sites([alone, linked], targets)[0]['place'] == linked['place']


def test_shortlist_prefers_high_ground_and_avoids_existing_repeaters():
    targets = [dict(place=(51.6, -1.8), weight=1, share=1)]
    low, high, taken = (51.61, -1.8, 100.), (51.61, -1.79, 200.), (51.62, -1.8, 300.)
    found = sp.shortlist([low, high, taken], targets, {'a': (51.62, -1.8)})
    assert found == [high, low]


def test_high_points_finds_the_hill(tmp_path):
    np, rasterio = pytest.importorskip('numpy'), pytest.importorskip('rasterio')
    from rasterio.transform import from_bounds
    ground = np.full((400, 400), 100, 'float32')
    ground[100:104, 300:304] = 250
    with rasterio.open(tmp_path/'t.tif', 'w', driver='GTiff', width=400, height=400, count=1, dtype='float32',
                       crs='EPSG:4326', transform=from_bounds(-1.9, 51.5, -1.6, 51.7, 400, 400), nodata=-9999) as d:
        d.write(ground, 1)
    with rasterio.open(tmp_path/'t.tif') as d:
        lat, lon, metres = max(sp.high_points([d], AREA), key=lambda p: p[2])
    assert metres > 200 and abs(lat-51.649) < .002 and abs(lon+1.674) < .002


@pytest.mark.parametrize('change', [
    dict(area=dict(AREA, north=51.4)), dict(area=dict(AREA, east=2.0)), dict(area={'south': 1}),
    dict(height=4), dict(height=True), dict(gain=9), dict(site_type='moon'), dict(extra=1)])
def test_request_is_validated(change):
    import app
    body = dict(area=AREA, height=12, gain=3, site_type='open')
    assert app.app.test_client().post('/api/lab/plan/signal', json={**body, **change}).status_code == 400


def test_without_the_native_engine_the_page_is_told_to_fall_back(monkeypatch):
    import app
    monkeypatch.setenv('RF_PROPAGATION_MODEL', 'strict')
    reply = app.app.test_client().post('/api/lab/plan/signal', json=dict(area=AREA, height=12, gain=3, site_type='open'))
    assert reply.status_code == 422 and reply.get_json()['code'] == 'native_required'
