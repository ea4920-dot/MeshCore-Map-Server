"""Coverage picture grid: orientation, limits, correction and failure handling."""
from array import array
from base64 import b64decode
import math
from unittest.mock import patch

import pytest

import app as server
from site_heatmap import (GRID_SIZES, MISSING, HeatmapUnavailable, encode,
                          signal_grid, survey_correction)

SITE = (51.46, -1.47)
BODY = {'lat': SITE[0], 'lon': SITE[1], 'height': 5, 'gain': 3}


class Clock:
    def __init__(self, step=0):
        self.now, self.step = 0.0, step

    def __call__(self):
        return self.now


def build(loss, clock=None, deadline=1e9):
    return signal_grid(loss, *SITE, 27, 869.618, deadline, clock=clock or Clock())


def test_grid_runs_north_to_south_and_west_to_east():
    grid = build(lambda lat, lon: 100 if lat > SITE[0] else 140 if lon > SITE[1] else 120)
    n = grid['size']
    at = lambda row, col: grid['values'][row*n + col]
    assert at(n//4, n//2) == -730                      # north
    assert at(3*n//4, 3*n//4) == -1130                 # south-east
    assert at(3*n//4, n//4) == -930                    # south-west
    assert at(0, 0) == MISSING                         # outside the circle


def test_missing_terrain_stays_missing_and_antenna_area_is_filled():
    grid = build(lambda lat, lon: None if lon > SITE[1] else 110)
    n = grid['size']
    assert grid['values'][n//2*n + 3*n//4] == MISSING
    assert grid['values'][n//2*n + n//2] > -600        # too close for P.1812


def test_no_terrain_at_all_is_an_error_not_a_blank_map():
    # Only the points beside the antenna use free space, so drop those too.
    with patch('site_heatmap.MIN_MODEL_DISTANCE_M', 0), pytest.raises(HeatmapUnavailable):
        build(lambda lat, lon: None)


@pytest.mark.parametrize('seconds,size', [(1e-5, GRID_SIZES[0]), (5e-4, 101), (1, GRID_SIZES[-1])])
def test_slow_servers_get_a_coarser_complete_grid(seconds, size):
    clock = Clock()

    def loss(lat, lon):
        clock.now += seconds
        return 110
    assert build(loss, clock)['size'] == size


def test_deadline_never_returns_a_part_filled_map():
    clock = Clock()

    def loss(lat, lon):
        clock.now += 1
        return 110
    with pytest.raises(HeatmapUnavailable):
        build(loss, clock, deadline=200)


def test_encoding_round_trips_as_little_endian():
    grid = build(lambda lat, lon: 110)
    sent = encode(grid)
    raw = b64decode(sent['values'])
    assert [int.from_bytes(raw[i:i+2], 'little', signed=True) for i in range(0, len(raw), 2)] == list(grid['values'])
    assert isinstance(grid['values'], array)


def test_correction_uses_only_repeaters_with_enough_evidence():
    report = {'a': dict(status='estimated', excess_loss_db=4), 'b': dict(status='estimated', excess_loss_db=10),
              'c': dict(status='estimated', excess_loss_db=6), 'd': dict(status='insufficient_evidence', excess_loss_db=0)}
    assert survey_correction(report) == {'excess_loss_db': 6, 'repeater_count': 3}
    assert survey_correction({}) == {'excess_loss_db': None, 'repeater_count': 0}


def test_endpoint_validates_and_needs_the_native_engine(monkeypatch):
    client = server.app.test_client()
    assert client.post('/api/lab/site-heatmap', data='x').status_code == 415
    assert client.post('/api/lab/site-heatmap', json=dict(BODY, gain=9)).status_code == 400
    assert client.post('/api/lab/site-heatmap', json=dict(BODY, extra=1)).status_code == 400
    monkeypatch.setenv('RF_CRC_ENGINE', 'legacy')
    assert client.post('/api/lab/site-heatmap', json=BODY).status_code == 422


def test_endpoint_reports_busy_and_releases_the_planner(monkeypatch):
    from stage_c3_planner_endpoint import _busy
    monkeypatch.setenv('RF_PROPAGATION_MODEL', 'crc_p1812')
    monkeypatch.setenv('RF_CRC_ENGINE', 'full')
    client = server.app.test_client()
    assert _busy.acquire(blocking=False)
    try:
        assert client.post('/api/lab/site-heatmap', json=BODY).status_code == 429
    finally:
        _busy.release()
    monkeypatch.setattr(server, '_open_dem', lambda path: ([], 'unavailable', 'none'))
    assert client.post('/api/lab/site-heatmap', json=BODY).status_code == 422
    assert _busy.acquire(blocking=False)
    _busy.release()
