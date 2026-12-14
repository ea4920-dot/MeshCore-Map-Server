"""C3-J local-only antenna-height sensitivity experiment.

Uses the existing C3-G 1 km assessment and C3-H2 backhaul engines. All
predictions remain modelled, not measured or verified connectivity.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def apply_height(config, height):
    if not isinstance(height, (int, float)) or isinstance(height, bool) or not 0 < height <= 1000:
        raise ValueError('invalid candidate antenna height')
    updated = deepcopy(config)
    updated['planning']['candidate_height_m'] = float(height)
    updated['assessment']['proposed_repeater']['antenna_height_m'] = float(height)
    # Deliberately preserve existing-repeater height, radio settings, and area.
    return updated


def summarize(coverage, backhaul):
    out = {}
    for arm_name, arm in coverage['comparison'].items():
        selected = arm['selected']
        backhaul_sites = {s['id']: s for s in backhaul['comparison'][arm_name]['sites']}
        sites = []
        for site in selected:
            b = backhaul_sites[site['id']]
            paths = b['paths']
            sufficient = [p for p in paths if p.get('terrain_status') == 'terrain_clear'
                          and p.get('fresnel_status') == 'sufficient_fresnel_clearance']
            rf_calculated = [p for p in paths if (p.get('rf_diagnostics') or {}).get('status') == 'calculated']
            # Positive theoretical margin is not proof of a viable terrain path.
            plausible = [p for p in sufficient if isinstance((p.get('rf_diagnostics') or {}).get('minimum_bidirectional_margin_db'), (int, float))
                         and (p['rf_diagnostics']['minimum_bidirectional_margin_db']) >= 0]
            sites.append({
                'id': site['id'], 'lat': site['lat'], 'lon': site['lon'],
                'marginal_modelled_local_area_m2': site['marginal_modelled_local_area_m2'],
                'weighted_marginal_area_m2_equivalent': site.get('weighted_marginal_area_m2_equivalent'),
                'terrain_clear_paths': sum(p.get('terrain_status') == 'terrain_clear' for p in paths),
                'fresnel_sufficient_paths': len(sufficient),
                'rf_calculated_paths': len(rf_calculated),
                'screened_paths_with_nonnegative_margin': len(plausible),
                'best_screened_margin_db': max((p['rf_diagnostics']['minimum_bidirectional_margin_db'] for p in plausible), default=None),
                'backhaul_verified': False,
            })
        out[arm_name] = {
            'assessed_count': arm['assessed_count'], 'complete_count': arm['complete_count'],
            'incomplete': arm['incomplete'], 'skipped': arm['skipped'],
            'elapsed_seconds': arm['elapsed_seconds'],
            'terrain_work_units_consumed': arm['terrain_work_units_consumed'],
            'total_distinct_modelled_area_m2': sum(s['marginal_modelled_local_area_m2'] for s in sites),
            'total_weighted_area_m2_equivalent': sum(s['weighted_marginal_area_m2_equivalent'] or 0 for s in sites),
            'sites': sites,
        }
    return out


def run_heights(config, database, heights, *, pool_size=12, work_per_site=800000,
                total_work=4000000, total_seconds=120):
    from tools.benchmarks.benchmark_c3f import run as run_coverage
    from benchmark_c3h2 import run as run_backhaul
    results = []
    for height in heights:
        settings = apply_height(config, height)
        coverage = run_coverage(settings, database, pool_size, work_per_site, total_work, total_seconds)
        backhaul = run_backhaul(coverage, settings, database)
        results.append({'candidate_antenna_height_m': height,
                        'comparison': summarize(coverage, backhaul),
                        'observed_evidence': backhaul.get('observed_evidence')})
    return {'experiment': 'C3-J synthetic antenna height sensitivity',
            'status': 'experimental_only', 'results': results,
            'limitations': [
                'Each height re-runs candidate discovery and ranking; selected positions can differ.',
                'Existing repeater height and radio parameters are held constant.',
                'Theoretical free-space margin does not model clutter, interference, diffraction or fading.',
                'A nonnegative margin and sufficient Fresnel clearance do not verify connectivity.',
                'Synthetic evidence and modelled reception do not establish real-world accuracy.',
                'Comparisons may have different completed candidate counts if budgets are exhausted.',
            ]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, default=Path('synthetic_wardrive/c3i-v2-request.json'))
    p.add_argument('--database', type=Path, default=Path('synthetic_wardrive/c3i-v2/wardriver.sqlite'))
    p.add_argument('--dem-dir', type=Path, default=Path('data/dem'))
    p.add_argument('--output', type=Path, default=Path('c3j-height-results.json'))
    p.add_argument('--heights', type=float, nargs='+', default=[3, 5, 8, 12, 15])
    p.add_argument('--pool-size', type=int, default=12)
    p.add_argument('--work-per-site', type=int, default=800000)
    p.add_argument('--total-work', type=int, default=4000000)
    p.add_argument('--total-seconds', type=float, default=120)
    args = p.parse_args()
    if not args.database.is_file() or not args.input.is_file():
        p.error('input or database not found; use existing C3-I v2 synthetic fixture')
    if args.output.exists():
        p.error('output already exists; choose a new filename (no overwrite)')
    if not 1 <= len(args.heights) <= 10 or len(set(args.heights)) != len(args.heights):
        p.error('provide 1-10 distinct heights')
    if not 1 <= args.pool_size <= 20:
        p.error('pool-size must be 1-20')
    os.environ['DEM_DATA_DIR'] = str(args.dem_dir.resolve())
    config = json.loads(args.input.read_text(encoding='utf-8'))
    report = run_heights(config, args.database.resolve(), args.heights,
                         pool_size=args.pool_size, work_per_site=args.work_per_site,
                         total_work=args.total_work, total_seconds=args.total_seconds)
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    for item in report['results']:
        print(f"Height {item['candidate_antenna_height_m']:g} m")
        for name, arm in item['comparison'].items():
            n = sum(s['screened_paths_with_nonnegative_margin'] for s in arm['sites'])
            print(f"  {name}: {arm['complete_count']}/{arm['assessed_count']} complete; "
                  f"distinct={arm['total_distinct_modelled_area_m2']/1e6:.2f} km2; "
                  f"weighted={arm['total_weighted_area_m2_equivalent']/1e6:.2f}; "
                  f"screened paths with nonnegative theoretical margin={n}")
    print('Saved:', args.output)


if __name__ == '__main__':
    main()
