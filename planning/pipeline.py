"""C3-O experimental orchestration: one assessment, two site policies, separate backhaul and antenna comparisons.

No web routes or production planner behaviour are changed. All RF/coverage limitations
of the underlying C3-L/M/N modules remain in effect.
"""
from copy import deepcopy

from planning.practical_selection import select_practical_installations
from planning.antenna import compare_gain


def run(config, database, *, pool_size=6, heights=(5, 8, 12), max_height=12,
        retain_fraction=0.95, with_backhaul=False, gains=(3, 6), feeder_loss=0.5,
        per_option_work=800000, total_work=8000000, total_seconds=300, assessment_runner=None):
    from planning.report_runner import run as legacy_assess_fixed_pool
    assess_fixed_pool = assessment_runner or legacy_assess_fixed_pool
    captured = {}

    def store(options, weights):
        captured['options'] = options
        captured['weights'] = weights

    assessed = assess_fixed_pool(
        config, database, pool_size=pool_size, heights=heights,
        max_height_m=max_height, per_option_work=per_option_work,
        total_work=total_work, total_seconds=total_seconds, evaluation_sink=store)
    options = captured['options']
    weights = captured['weights']
    practical = (select_practical_installations(
        options, weights, max_height_m=max_height, retain_fraction=retain_fraction)
        if options else {'status': 'no_complete_options', 'selected': [],
                         'total_distinct_modelled_area_m2': 0,
                         'total_weighted_area_m2_equivalent': 0})

    report = {
        'experiment': 'C3-O consolidated experimental planner',
        'status': 'experimental_only',
        'input_assumptions': {'heights_m': list(heights), 'max_height_m': max_height,
                              'retain_fraction': retain_fraction,
                              'antenna_gains_dbi': list(gains),
                              'candidate_feeder_loss_db': feeder_loss,
                              'gain_changes_local_coverage': False},
        'candidate_pool': assessed['candidate_pool'],
        'assessment_summary': {key: assessed[key] for key in (
            'assessed_complete_options', 'incomplete', 'skipped',
            'terrain_work_units_consumed', 'elapsed_seconds', 'evidence_diagnostics')},
        'observation_sampling': assessed.get('observation_sampling', {}),
        'current_evidence': assessed.get('current_evidence', {}),
        'screening_cell_size_m': assessed.get('screening_cell_size_m', 1000),
        'screening_grid_cell_count': assessed.get('screening_grid_cell_count'),
        'screening_grid_target_cells': assessed.get('screening_grid_target_cells'),
        'screening_grid_policy': assessed.get('screening_grid_policy'),
        'coverage_maximising': assessed['optimization'],
        'practical_height': practical,
        'recommendations': [],
        'limitations': [
            'No model of actual vertical omnidirectional antenna radiation patterns.',
            '3/6 dBi affects theoretical backhaul margin ONLY, not local 1 km coverage or site ranking.',
            'Existing repeater RF configuration comes from the request and is not replaced.',
            'Backhaul, where enabled, is screened after selection and is not a site-ranking constraint.',
            'No theoretical link is evidence of confirmed MeshCore connectivity.',
            'Only completed RF assessments contribute to the optimiser; resource budgets can bias results.',
            'Wide-area planning may use a coarser screening grid; separate site inspection remains 1 km.',
            'Access, permission, cost and mast feasibility are not established.']}
    if 'network_aware' in assessed:
        report['network_aware'] = assessed['network_aware']
        report['limitations'] = [x for x in report['limitations'] if not x.startswith('Backhaul, where enabled')]
        report['limitations'].append('Ranking prioritises modelled evidence-supported backhaul; alternatives are local potential only, not connected gain. No verified onward connectivity.')
    for rank, selected in enumerate(practical['selected'], 1):
        report['recommendations'].append({
            'rank': rank, 'site_id': selected['site_id'], 'lat': selected['lat'],
            'lon': selected['lon'], 'height_m': selected['height_m'],
            'weighted_marginal_area_m2_equivalent': selected['weighted_marginal_area_m2_equivalent'],
            'marginal_modelled_local_area_m2': selected['marginal_modelled_local_area_m2'],
            'height_retained_fraction': selected['height_retained_fraction'],
            'backhaul_state': 'not_assessed', 'antenna_gain_assessment': 'not_assessed'})

    if 'network_aware' in assessed:
        by_option = {(o['site_id'], o['height_m']): o for o in options}
        for site in report['recommendations']:
            site['network_backhaul'] = by_option[(site['site_id'], site['height_m'])]['network_backhaul']
            state = site['network_backhaul'].get('state')
            site['backhaul_state'] = {'pass': 'modelled_pass_unverified', 'fail': 'modelled_fail_requires_relay'}.get(state, 'unknown_unverified')
            site['coverage_basis'] = by_option[(site['site_id'], site['height_m'])]['coverage_basis']
    if with_backhaul and report['recommendations']:
        from benchmark_c3h2 import run as assess_backhaul
        assessed_sites = []
        for selected in report['recommendations']:
            per_site = deepcopy(config)
            per_site['planning']['candidate_height_m'] = selected['height_m']
            stub = {'comparison': {'practical': {'selected': [
                {'id': selected['site_id'], 'lat': selected['lat'], 'lon': selected['lon']}]}}}
            diagnostic = assess_backhaul(stub, per_site, database)
            sites = diagnostic['comparison']['practical']['sites']
            if len(sites) != 1:
                raise ValueError('backhaul assessor did not return exactly one site')
            site = sites[0]
            site['height_m'] = selected['height_m']
            assessed_sites.append(site)
        backhaul = {'status': 'experimental_only', 'sites': assessed_sites}
        report['backhaul_diagnostics'] = backhaul
        gain_report = compare_gain({'backhaul_diagnostics': backhaul},
                                   gains=gains, feeder_loss_db=feeder_loss)
        report['antenna_gain_diagnostics'] = gain_report
        by_id = {site['site_id']: site for site in gain_report['sites']}
        for selected in report['recommendations']:
            site = by_id[selected['site_id']]
            selected['backhaul_state'] = 'unknown_unverified'
            selected['antenna_gain_assessment'] = 'theoretical_only'
            selected['omni_antenna_options'] = [
                {'gain_dbi': option['gain_dbi'],
                 'screened_path_count': option['screened_path_count'],
                 'best_screened_minimum_margin_db': max(
                     (path['minimum_margin_db'] for path in option['paths']
                      if path['screened_plausible']), default=None)}
                for option in site['options']]
    return report
