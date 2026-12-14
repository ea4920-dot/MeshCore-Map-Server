"""Experimental read-only C3-D pool assessment orchestrator.

Inject the existing validated 1 km RF engine; never infer operational backhaul.
This module does not register an HTTP route or change public recommendations.
"""
from copy import deepcopy
from math import isfinite
from time import monotonic
from planning.area_evidence_weights import assign_evidence_weights

MAX_POOL = 20
MAX_RESULTS = 5


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def assess_candidate_pool(pool, assessment_settings, assess_fn, *,
                          max_sites=20, total_seconds=120, per_site_path_limit=10000,
                          per_site_work_units=800000, max_total_work_units=4000000,
                          top_n=5, now=monotonic, evidence_targets=None):
    """Run bounded individual RF assessments; return diagnostic-only results.

    assess_fn(request, *, remaining_work_units, deadline_seconds) must enforce
    the provided limits. This function cannot interrupt a blocking raster call.
    No result is a verified radio link or field-measured reception.
    """
    if not isinstance(pool, (list, tuple)) or not 1 <= len(pool) <= MAX_POOL:
        raise ValueError('pool must contain 1..20 candidates')
    if not isinstance(assessment_settings, dict) or not callable(assess_fn) or not callable(now):
        raise ValueError('validated settings, assessment runner and clock required')
    if assessment_settings.get('cell_size_m') != 1000:
        raise ValueError('C3-D requires a validated 1000 m assessment grid')
    for n, val, maximum in [('max_sites',max_sites,20),('per_site_path_limit',per_site_path_limit,100000),
                             ('per_site_work_units',per_site_work_units,10000000),
                             ('max_total_work_units',max_total_work_units,100000000),('top_n',top_n,5)]:
        if type(val) is not int or not 1 <= val <= maximum:
            raise ValueError('invalid '+n)
    if not _number(total_seconds) or not 0 < total_seconds <= 600:
        raise ValueError('invalid total deadline')
    seen = set()
    for site in pool:
        if not isinstance(site, dict) or not isinstance(site.get('id'), str) or not site['id'] or site['id'] in seen:
            raise ValueError('invalid or duplicate candidate ID')
        seen.add(site['id'])
        if not all(_number(site.get(k)) for k in ('lat','lon')) or not -90 <= site['lat'] <= 90 or not -180 <= site['lon'] <= 180:
            raise ValueError('invalid candidate coordinates')
    if evidence_targets is not None and not isinstance(evidence_targets, (list, tuple)):
        raise ValueError("invalid evidence targets")
    start = now()
    spent = 0
    evaluated = []
    skipped = []
    reference = None
    reference_cells = None
    for site in pool:
        if len(evaluated) >= max_sites:
            skipped.append({'id':site['id'],'reason':'site_cap'})
            continue
        remaining_seconds = total_seconds - (now() - start)
        remaining_work = max_total_work_units - spent
        if remaining_seconds <= 0 or remaining_work <= 0:
            skipped.append({'id':site['id'],'reason':'total_budget_exhausted'})
            continue
        request = deepcopy(assessment_settings)
        request['proposed_repeater'] = deepcopy(assessment_settings.get('proposed_repeater') or {})
        request['proposed_repeater']['coordinates'] = [site['lat'],site['lon']]
        request['max_path_evaluations'] = per_site_path_limit
        work_cap = min(per_site_work_units,remaining_work)
        result = assess_fn(request, remaining_work_units=work_cap, deadline_seconds=remaining_seconds)
        if not isinstance(result, dict):
            raise ValueError('RF engine returned invalid result')
        work = (result.get('terrain_work_units_consumed') if 'terrain_work_units_consumed' in result
                else (result.get('diagnostics') or {}).get('terrain_work_units_consumed'))
        if type(work) is not int or work < 0 or work > work_cap:
            raise ValueError('RF engine did not report valid bounded terrain work')
        spent += work
        cells = result.get('cells')
        complete = (result.get('status') == 'available'
                    and (result.get('computation_limits') or {}).get('status') == 'not_reached'
                    and isinstance(cells,list) and bool(cells))
        record = {'id':site['id'],'lat':site['lat'],'lon':site['lon'],
                  'complete':complete,'work_units':work,'backhaul_state':(result.get('candidate_backhaul') or {}).get('state','unknown')}
        if complete:
            mapping = {}
            for cell in cells:
                cid = cell['cell_id']
                if cid in mapping or not _number(cell['area_m2']) or cell['area_m2'] < 0:
                    raise ValueError('invalid RF cell')
                if cell['proposed_local_state'] not in ('pass','fail','unknown','unassessed'):
                    raise ValueError('invalid RF cell state')
                mapping[cid] = (cell['area_m2'],cell['proposed_local_state'],cell['existing_state'])
            baseline = {cid:(v[0],v[2]) for cid,v in mapping.items()}
            if reference_cells is None:
                reference_cells = cells
            if reference is None:
                reference = baseline
            elif baseline != reference:
                raise ValueError('candidate RF grids or existing-network scenarios differ')
            record['cells'] = mapping
        evaluated.append(record)
    complete = [r for r in evaluated if r['complete']]
    # Evidence multipliers are planning priorities, not reception probabilities.
    weights, evidence_diagnostics = assign_evidence_weights(
        reference_cells or [], evidence_targets or [])
    # Marginal RF pass coverage is a selection criterion, not verified network gain.
    covered = set()
    selected = []
    remaining = list(complete)
    while remaining and len(selected) < top_n:
        def value(r):
            passed = {cid for cid,v in r['cells'].items() if v[1] == 'pass'}
            new_area = sum(r['cells'][cid][0] for cid in passed - covered)
            total_area = sum(r['cells'][cid][0] for cid in passed)
            new_weighted = sum(r['cells'][cid][0] * weights[cid] for cid in passed - covered)
            total_weighted = sum(r['cells'][cid][0] * weights[cid] for cid in passed)
            return new_weighted,new_area,total_weighted,total_area
        chosen = max(remaining,key=lambda r:(*value(r),r['id']))
        weighted_gain,gain,weighted_total,total = value(chosen)
        selected.append({'id':chosen['id'],'lat':chosen['lat'],'lon':chosen['lon'],
                         'marginal_modelled_local_area_m2':gain,
                         'weighted_marginal_area_m2_equivalent':weighted_gain,
                         'weighted_individual_area_m2_equivalent':weighted_total,
                         'individual_modelled_local_area_m2':total,
                         'backhaul_state':chosen['backhaul_state']})
        covered.update(cid for cid,v in chosen['cells'].items() if v[1]=='pass')
        remaining.remove(chosen)
    return {'status':'experimental_only','selected':selected,
            'assessed_count':len(evaluated),'complete_count':len(complete),
            'incomplete':[{'id':r['id'],'reason':'incomplete_assessment'} for r in evaluated if not r['complete']],
            'skipped':skipped,'terrain_work_units_consumed':spent,
            'evidence_diagnostics':evidence_diagnostics,
            'note':'Evidence-weighted planning priority, not measured reception or verified network gain. No field reception or backhaul verified.'}
