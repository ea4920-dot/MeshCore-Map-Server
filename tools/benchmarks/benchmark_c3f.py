"""Local-only C3-F real RF comparison; no production endpoints or DB writes.

This experiment deliberately reports unweighted marginal RF area: evidence-weighted
ranking is NOT yet implemented in the experimental 20-site runner.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import sqlite3
import time


def run(config, db_path, pool_size=12, work_units=800000, total_work=4000000,
        total_seconds=120):
    import app
    from planning.repeater_planner import (validate_plan_request, collect_planning_evidence,
                                  _valid_directory_positions, MAX_PLANNING_ROWS)
    from planning.area_search import geographic_exploration
    from planning.candidates import propose_candidate_pool
    from planning.pool_assessment import assess_candidate_pool
    from rf.coverage_screening import create_terrain_work_budget

    planning = validate_plan_request(config['planning'])
    assessment = app.validate_coverage_assessment_request(config['assessment'])
    if assessment['boundary'] != planning['area']:
        raise ValueError('planning and assessment boundaries differ')
    assessment = dict(assessment, cell_size_m=1000)
    with closing(sqlite3.connect(f'file:{db_path.resolve()}?mode=ro', uri=True)) as con:
        con.row_factory = sqlite3.Row
        directory = [dict(r) for r in con.execute(
            'SELECT public_key,name,lat,lon FROM repeaters ORDER BY name,public_key LIMIT 10001')]
        if len(directory) > 10000:
            raise ValueError('directory scan limit exceeded')
        bounds = planning['area']
        rows = [dict(r) for r in con.execute(
            '''SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
               FROM observations WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
               ORDER BY id DESC LIMIT ?''',
            (bounds['south'], bounds['north'], bounds['west'], bounds['east'], MAX_PLANNING_ROWS+1))]
        if len(rows) > MAX_PLANNING_ROWS:
            raise ValueError('observation scan cap exceeded; refusing biased comparison')
    evidence = collect_planning_evidence(rows, directory, bounds)
    repeaters = _valid_directory_positions(directory, bounds, planning['max_radius_km'])
    baseline = geographic_exploration(planning, evidence['targets'], repeaters, limit=5)
    proposed = propose_candidate_pool(planning, evidence['targets'], repeaters, pool_size=pool_size)
    # The existing engine handles terrain, Fresnel and RF. Each candidate gets a
    # fresh bounded budget. The same input settings and resources are used by both arms.
    datasets, terrain_status, terrain_warning = app._open_dem(app.dem_directory())
    try:
        def assess_one(request, *, remaining_work_units, deadline_seconds):
            cap = min(work_units, remaining_work_units)
            budget = create_terrain_work_budget(maximum=cap)
            result = app.run_coverage_assessment(
                request, directory_rows=directory, datasets=datasets,
                terrain_status=terrain_status, terrain_warning=terrain_warning,
                budget=budget, deadline=time.monotonic()+min(deadline_seconds, 10),
                existing_state_cache={})
            result['terrain_work_units_consumed'] = cap - budget.remaining
            return result
        outputs = {}
        for name, sites in [('original_five', baseline['shortlist']),
                            ('experimental_pool', proposed['candidate_pool'])]:
            started = time.monotonic()
            output = assess_candidate_pool(
                sites, assessment, assess_one, max_sites=len(sites),
                total_seconds=total_seconds, per_site_work_units=work_units,
                max_total_work_units=total_work, top_n=5, evidence_targets=evidence['targets'])
            output['elapsed_seconds'] = round(time.monotonic()-started, 3)
            outputs[name] = output
    finally:
        for ds in datasets:
            ds.close()
    return {'experiment':'C3-G real engine, evidence-weighted marginal RF coverage',
            'survey': {'observations_in_area':len(rows),
                       'targets':len(evidence['targets']),
                       'directory_repeaters':len(repeaters)},
            'terrain_status':terrain_status,
            'pool_size':pool_size,
            'comparison':outputs,
            'limitations':['Evidence multipliers are heuristic priorities, not probabilities',
                           'Different candidate pools; compare modelled area not ground truth',
                           'No verified repeater activity, reception or backhaul',
                           'Separate total budgets for the two arms; each is capped',
                           'A complete model assessment is not a field validation']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('c3f-results.json'))
    parser.add_argument('--dem-dir', type=Path)
    parser.add_argument('--pool-size', type=int, default=12)
    parser.add_argument('--work-per-site', type=int, default=800000)
    parser.add_argument('--total-work', type=int, default=4000000)
    parser.add_argument('--total-seconds', type=float, default=120)
    args=parser.parse_args()
    if not args.database.is_file():
        parser.error('database does not exist')
    if args.dem_dir:
        os.environ['DEM_DATA_DIR']=str(args.dem_dir.resolve())
    config=json.loads(args.input.read_text(encoding='utf-8'))
    report=run(config, args.database, args.pool_size, args.work_per_site,
               args.total_work, args.total_seconds)
    args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    for name, result in report['comparison'].items():
        print(f"{name}: {result['elapsed_seconds']}s; {result['complete_count']}/{result['assessed_count']} complete; "
              f"{len(result['selected'])} selected; work {result['terrain_work_units_consumed']}")
    print('Saved:', args.output)


if __name__=='__main__':
    main()
