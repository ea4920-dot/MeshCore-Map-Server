"""C3-P simplified settings and wider-area guardrails."""

from frontend_contract_source import combined_source
from pathlib import Path
from jinja2 import Environment
import pytest
from planning.repeater_planner import validate_plan_request
from rf.coverage_grid import generate_coverage_grid

HTML = Path(__file__).resolve().parents[2] / 'templates' / 'index.html'


def test_jinja_template_renders():
    Environment().from_string(combined_source()).render()


def test_only_two_public_radio_controls():
    html = combined_source()
    for field in ('candidateGain', 'maxCandidateHeight'):
        assert html.count(f'id="{field}"') == 1
    for field in ('txPower', 'frequency', 'systemLoss', 'rxSensitivity', 'searchRadius',
                  'receiverGain', 'existingHeight', 'existingGain', 'recommendationCount'):
        assert f'id="{field}"' not in html


def test_heights_and_gains_are_bounded_choices():
    html = combined_source()
    for v in (3, 5, 8, 10, 12):
        assert f'<option value="{v}"' in html
    assert '<option value="6">6 dBi omni</option>' in html
    assert 'tx_dbm:22' in html
    assert 'frequency_mhz:869.618' in html


def test_coarse_screening_and_1km_inspection_are_disclosed():
    html = combined_source()
    service = (HTML.parents[1] / 'planning/assessment_service.py').read_text()
    assert 'report.screening_cell_size_m' in html
    assert 'inspectionBounds(site)' in html
    assert 'generate_coverage_grid(settings' in service
    assert 'resolution += 1000' in service


def test_large_area_is_c3_only():
    req = {'area': {'south': 51.2, 'north': 52.0, 'west': -2.1, 'east': -1.0},
           'candidate_height_m': 12, 'existing_height_m': 10,
           'max_radius_km': 35, 'grid_size': 11, 'recommendation_count': 5,
           'radio_frequency_mhz': 869.618}
    with pytest.raises(ValueError, match='Planning area exceeds limits'):
        validate_plan_request(req)
    assert 2500 < validate_plan_request(req, max_area_km2=10000, max_side_km=120)['area_km2'] < 10000
    grid = generate_coverage_grid(req['area'], 3000, max_cells=1000, include_geometry=False)
    assert len(grid['cells']) <= 1000


def test_recommendation_rank_and_backhaul_preserved():
    html = combined_source()
    for token in ('c3-ranked-pin', 'fetch(\'/api/lab/plan/c3\'',
                  'fetch(\'/api/lab/c3/backhaul\'', 'drawExistingRepeaters()',
                  'selectSite(site)', 'Math.min(first.lat,e.latlng.lat)'):
        assert token in html
