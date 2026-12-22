"""C3 Phase 2: deterministic budget-aware wide-area screening tests.

The budget simulation is not an RF propagation benchmark: it proves that a
smaller grid can fit a fixed per-option budget without treating incomplete
assessments as passes.
"""
import sqlite3

import pytest

from coverage_grid import generate_coverage_grid
from stage_c3_screening_policy import (
    LEGACY_TARGET_CELLS,
    WIDE_AREA_TARGET_CELLS,
    screening_policy_name,
    target_screening_cells,
)
import stage_c3_assessment_service as service


WIDE_BOUNDS = {'south': 51.55, 'north': 51.75, 'west': -1.95, 'east': -1.60}


def test_small_areas_keep_original_policy_and_1km_resolution():
    assert target_screening_cells(75) == LEGACY_TARGET_CELLS == 180
    assert target_screening_cells(180) == 180
    assert screening_policy_name(75) == 'legacy_1km_or_bounded_grid'
    assert max(1000, int(__import__('math').ceil((75 / 180) ** .5)) * 1000) == 1000


def test_wide_grid_reduces_screened_cells_without_changing_assessed_area():
    old = generate_coverage_grid(WIDE_BOUNDS, 2000, max_cells=1000,
                                 include_geometry=False)
    new = generate_coverage_grid(WIDE_BOUNDS, 3000, max_cells=1000,
                                 include_geometry=False)
    assert target_screening_cells(537) == WIDE_AREA_TARGET_CELLS == 72
    assert len(new['cells']) < len(old['cells']) * 0.6
    assert new['boundary_area_m2'] == pytest.approx(old['boundary_area_m2'], rel=1e-10)
    assert screening_policy_name(537) == 'budget_aware_wide_area_coarse_grid'


@pytest.mark.parametrize('bad', [0, -1, float('inf'), float('nan'), True, '500'])
def test_invalid_area_rejected(bad):
    with pytest.raises(ValueError):
        target_screening_cells(bad)


def test_fixed_pool_completes_bounded_synthetic_wide_area(tmp_path, monkeypatch):
    db_path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
    monkeypatch.setattr(service, 'validate_plan_request',
                        lambda *a, **k: {'area': WIDE_BOUNDS, 'area_km2': 537.0,
                                          'max_radius_km': 35})
    monkeypatch.setattr(service, 'load_bounded_observations',
                        lambda *a, **k: ([], {'sampled': False}))
    monkeypatch.setattr(service, 'load_matcher', lambda *a: None)
    monkeypatch.setattr(service, 'filter_current_evidence',
                        lambda *a, **k: ([], {}))
    monkeypatch.setattr(service, 'collect_planning_evidence',
                        lambda *a, **k: {'targets': []})
    monkeypatch.setattr(service, '_valid_directory_positions', lambda *a: [])
    monkeypatch.setattr(service, 'propose_candidate_pool',
                        lambda *a, **k: {'candidate_pool': [
                            {'id': 'test-site', 'lat': 51.65, 'lon': -1.78}]})
    monkeypatch.setattr(service, 'assign_evidence_weights',
                        lambda cells, targets: ({c['cell_id']: 1 for c in cells}, {}))

    seen = []
    def fake_assess(request, *, budget, **kwargs):
        grid = generate_coverage_grid(request['boundary'], request['cell_size_m'],
                                      max_cells=1000, include_geometry=False)
        units = len(grid['cells']) * 1000  # Synthetic work cost per cell
        seen.append((request['cell_size_m'], len(grid['cells']), units))
        if not budget.charge(units):
            return {'status': 'partial', 'computation_limits': {
                'status': 'work_budget_exhausted'}, 'cells': []}
        return {'status': 'available', 'computation_limits': {'status': 'not_reached'},
                'cells': [{'cell_id': c['cell_id'], 'area_m2': c['area_m2'],
                           'existing_state': 'unknown',
                           'proposed_local_state': 'pass' if i == 0 else 'fail'}
                          for i, c in enumerate(grid['cells'])]}

    result = service.assess_fixed_pool(
        {'planning': {}, 'assessment': {}}, db_path,
        validate_assessment_request=lambda _: {'boundary': WIDE_BOUNDS,
                                               'proposed_repeater': {}},
        open_terrain=lambda _: ([], 'available', None),
        terrain_directory=lambda: tmp_path, assess_coverage=fake_assess,
        pool_size=1, heights=(8,), max_height_m=8,
        per_option_work=120_000, total_work=120_000, total_seconds=30)
    assert result['assessed_complete_options'] == 1
    assert result['incomplete'] == []
    assert result['screening_cell_size_m'] == 3000
    assert result['screening_grid_cell_count'] == seen[0][1]
    assert result['screening_grid_target_cells'] == 72
    assert result['screening_grid_policy'] == 'budget_aware_wide_area_coarse_grid'
    assert result['terrain_work_units_consumed'] == seen[0][2]
    assert len(generate_coverage_grid(WIDE_BOUNDS, 2000, max_cells=1000,
                                      include_geometry=False)['cells']) * 1000 > 120_000
