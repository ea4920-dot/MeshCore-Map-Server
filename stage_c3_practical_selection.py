"""Experimental coverage-first selection with a transparent mast-height trade-off.

No claim of verified RF reception or MeshCore connectivity is made.
"""
from math import isfinite
from stage_c3_fixed_optimizer import margin_quality, marginal_utility, record_utility


def valid_cell_id(value):
    return (type(value) in (str, int) and (type(value) is not str or bool(value))) or (type(value) is tuple and len(value) == 2 and all(type(x) is int for x in value))


def select_practical_installations(options, weights, *, top_n=5, max_height_m=15, retain_fraction=0.95):
    """Greedy distinct weighted coverage; prefer shortest height retaining a fraction
    of the best *current marginal* coverage for each site, then choose best site.
    """
    if not isinstance(options, list) or not 1 <= len(options) <= 200:
        raise ValueError('expected 1..200 options')
    if type(top_n) is not int or not 1 <= top_n <= 5:
        raise ValueError('invalid top_n')
    if type(max_height_m) not in (int, float) or not isfinite(max_height_m) or max_height_m <= 0:
        raise ValueError('invalid maximum height')
    if type(retain_fraction) not in (int, float) or not isfinite(retain_fraction) or not 0 < retain_fraction <= 1:
        raise ValueError('retain_fraction must be in (0,1]')
    if not isinstance(weights, dict) or any(not valid_cell_id(k) or type(v) not in (int,float) or not isfinite(v) or v < 0 for k,v in weights.items()):
        raise ValueError('invalid cell priorities')
    baseline = None
    prepared = []
    seen = set()
    for option in options:
        site_id, height, cells = option['site_id'], option['height_m'], option['cells']
        if not isinstance(site_id,str) or not site_id or type(height) not in (int,float) or not isfinite(height) or height <= 0 or (site_id,height) in seen:
            raise ValueError('invalid/duplicate site-height')
        seen.add((site_id,height))
        if not isinstance(cells,dict) or not cells:
            raise ValueError('missing cells')
        areas, passed = {}, set()
        for cid, (area,state) in cells.items():
            if not valid_cell_id(cid) or type(area) not in (int,float) or not isfinite(area) or area < 0 or state not in ('pass','fail','unknown','unassessed'):
                raise ValueError('invalid RF cell')
            areas[cid] = area
            if state == 'pass': passed.add(cid)
        if baseline is None: baseline = areas
        elif baseline != areas: raise ValueError('RF cell grids differ')
        prepared.append((option,passed))
    if set(weights)-set(baseline): raise ValueError('priority references unknown cell')
    covered, used, selected = set(),set(),[]
    achieved = {}
    while len(selected)<top_n:
        by_site = {}
        for option,passed in prepared:
            sid,h = option['site_id'],option['height_m']
            if sid in used or h>max_height_m: continue
            fresh, weighted = marginal_utility(option, passed, covered, achieved, baseline, weights)
            area = sum(baseline[c] for c in fresh - covered)
            by_site.setdefault(sid,[]).append((weighted,area,h,option,passed))
        choices=[]
        for sid, variants in by_site.items():
            variants = [v for v in variants if v[0] > 0]
            if not variants: continue
            priority = min(v[3].get("network_priority", 0) for v in variants)
            variants = [v for v in variants if v[3].get("network_priority", 0) == priority]
            best = max(v[0] for v in variants)
            if best<=0: continue
            eligible=[v for v in variants if v[0] >= retain_fraction*best]
            chosen=min(eligible,key=lambda v:(v[2],-v[0],-margin_quality(v[3],v[4]-covered,baseline,weights),sid))
            choices.append((chosen[0],chosen[1],sid,chosen,best))
        if not choices: break
        _,_,sid,(gain,area,h,option,passed),best = sorted(choices,key=lambda v:(v[3][3].get("network_priority", 0),-v[0],-v[1],-margin_quality(v[3][3],v[3][4]-covered,baseline,weights),v[2]))[0]
        selected.append({'site_id':sid,'lat':option['lat'],'lon':option['lon'],'height_m':h,
                         'marginal_modelled_local_area_m2':area,
                         'weighted_marginal_area_m2_equivalent':gain,
                         'best_weighted_marginal_at_any_allowed_height':best,
                         'height_retained_fraction':gain/best,
                         'backhaul_state':'not_assessed_in_optimizer'})
        used.add(sid);covered.update(passed)
        record_utility(option, passed, achieved)
    return {'status':'experimental_only','selected':selected,
            'total_distinct_modelled_area_m2':sum(baseline[c] for c in covered),
            'total_weighted_area_m2_equivalent':sum(baseline[c]*weights.get(c,1)*achieved[c] for c in covered),
            'stopping_reason':'five_site_limit' if len(selected)==top_n else 'no_positive_marginal_gain_or_eligible_options',
            'retain_fraction':retain_fraction,
            'note':'Heuristic height preference; terrain/RF predictions not field verified. Backhaul assessed separately.'}
