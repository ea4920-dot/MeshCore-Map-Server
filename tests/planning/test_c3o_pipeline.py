from copy import deepcopy
import sys
import types

from planning.pipeline import run


def option(site, height, indices):
    return {'site_id': site, 'lat': 51.5, 'lon': -1.7, 'height_m': height,
            'cells': {(0, i): [1_000_000, 'pass' if i in indices else 'fail'] for i in range(4)}}


def mock_assessment(monkeypatch, options=None):
    options = options if options is not None else [
        option('A', 5, [0, 1, 2]), option('A', 12, [0, 1, 2]),
        option('B', 5, [3])]
    def fake(config, db, *, evaluation_sink, **kwargs):
        evaluation_sink(options, {})
        return {'candidate_pool': [], 'optimization': {'selected': []},
                'assessed_complete_options': len(options),
                'incomplete': [], 'skipped': [],
                'terrain_work_units_consumed': 0, 'elapsed_seconds': 0,
                'evidence_diagnostics': {}}
    import planning.report_runner as benchmark_c3l
    monkeypatch.setattr(benchmark_c3l, 'run', fake)


def test_single_assessment_and_practical_sites(monkeypatch):
    mock_assessment(monkeypatch)
    report = run({'planning': {}}, 'unused')
    assert report['status'] == 'experimental_only'
    assert [r['site_id'] for r in report['recommendations']] == ['A', 'B']
    assert report['recommendations'][0]['height_m'] == 5
    assert report['practical_height']['total_distinct_modelled_area_m2'] == 4_000_000
    assert report['recommendations'][0]['backhaul_state'] == 'not_assessed'


def test_no_complete_options(monkeypatch):
    mock_assessment(monkeypatch, [])
    report = run({'planning': {}}, 'unused')
    assert not report['recommendations']
    assert report['practical_height']['status'] == 'no_complete_options'


def test_backhaul_each_site_uses_its_selected_height(monkeypatch):
    mock_assessment(monkeypatch, [option('A', 5, [0]), option('A', 12, [0,1,2,3])])
    captured = []
    def fake_backhaul(stub, config, db):
        captured.append((stub['comparison']['practical']['selected'][0]['id'],
                         config['planning']['candidate_height_m']))
        return {'comparison': {'practical': {'sites': [{
            'id': captured[-1][0], 'paths': [{
                'name': 'R', 'terrain_status': 'terrain_clear',
                'fresnel_status': 'sufficient_fresnel_clearance',
                'rf_diagnostics': {
                    'status': 'calculated',
                    'radio_parameters': {'candidate': {
                        'antenna_gain_dbi': 2., 'system_loss_db': 1.5}},
                    'candidate_to_repeater': {'link_margin_db': 10.},
                    'repeater_to_candidate': {'link_margin_db': 9.}}}]}]}}}
    fake_module = types.ModuleType('benchmark_c3h2')
    fake_module.run = fake_backhaul
    monkeypatch.setitem(sys.modules, 'benchmark_c3h2', fake_module)
    config = {'planning': {'candidate_height_m': 8}}
    original = deepcopy(config)
    report = run(config, 'unused', with_backhaul=True)
    assert captured == [('A', 12)]
    assert config == original
    assert [o['gain_dbi'] for o in report['recommendations'][0]['omni_antenna_options']] == [3., 6.]
    assert report['recommendations'][0]['backhaul_state'] == 'unknown_unverified'
    assert report['recommendations'][0]['omni_antenna_options'][0]['screened_path_count'] == 1
