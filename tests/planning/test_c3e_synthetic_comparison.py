"""C3-E: deterministic counterfactual evidence and marginal-coverage tests."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from create_synthetic_wardrive import create
from planning.area_search import geographic_exploration
from planning.pool_assessment import assess_candidate_pool

AREA = {'south': 51.53, 'west': -1.86, 'north': 51.60, 'east': -1.67}
PLAN = {'area': AREA, 'grid_size': 9, 'max_radius_km': 15}


def test_synthetic_database_contains_no_invented_last_hops(tmp_path):
    path = tmp_path / 'fixture.sqlite'
    create(path)
    with sqlite3.connect(path) as db:
        assert db.execute("select count(*) from observations where kind='packet'").fetchone()[0] > 0
        assert db.execute("select count(*) from observations where kind='packet' and payload_hex is not null").fetchone()[0] == 0
        assert db.execute("select count(*) from observations where kind='track'").fetchone()[0] > 0


def test_moving_weak_targets_changes_geographical_preselection():
    west = [{'lat': 51.565, 'lon': -1.825, 'weight': 1.0}]
    east = [{'lat': 51.565, 'lon': -1.690, 'weight': 1.0}]
    a = geographic_exploration(PLAN, west, [], limit=5, selection_strategy='legacy')
    b = geographic_exploration(PLAN, east, [], limit=5, selection_strategy='legacy')
    assert a['shortlist'][0]['lon'] < b['shortlist'][0]['lon']
    assert a['status'] == b['status'] == 'geographic_preselection_only'


def test_twenty_site_runner_prefers_marginal_not_duplicate_coverage():
    sites = [{'id': name, 'lat': 51.55, 'lon': -1.84 + i*.01} for i,name in enumerate(['A','B','C'])]
    footprints = {'A': {'cell-1','cell-2'}, 'B': {'cell-1','cell-2'}, 'C': {'cell-3'}}
    def synthetic_rf(request, *, remaining_work_units, deadline_seconds):
        index = round((request['proposed_repeater']['coordinates'][1] + 1.84)/.01)
        name = sites[index]['id']
        return {'status': 'available', 'computation_limits': {'status':'not_reached'},
                'terrain_work_units_consumed': 1,
                'cells': [{'cell_id': f'cell-{i}', 'area_m2': 1_000_000,
                           'existing_state': 'unknown',
                           'proposed_local_state': 'pass' if f'cell-{i}' in footprints[name] else 'fail'}
                          for i in (1,2,3)]}
    result = assess_candidate_pool(sites, {'cell_size_m':1000}, synthetic_rf, top_n=3)
    assert result['complete_count'] == 3
    assert result['selected'][0]['id'] in ('A','B')
    assert result['selected'][1]['id'] == 'C'
    assert result['selected'][1]['marginal_modelled_local_area_m2'] == 1_000_000
    assert result['selected'][2]['marginal_modelled_local_area_m2'] == 0
