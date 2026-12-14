"""C3-K local-only height-aware site option analysis.

Consumes C3-J results. Never treats per-height marginal coverage as an
additive multi-height network total. No production application changes.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def analyse(report, *, max_height_m=15.0, require_screened_path=False, top_n=5):
    if not 1 <= top_n <= 5 or not 0 < max_height_m <= 1000:
        raise ValueError('invalid selection constraints')
    results = report.get('results')
    if not isinstance(results, list) or not results:
        raise ValueError('missing height results')
    grouped = defaultdict(list)
    for entry in results:
        height = entry['candidate_antenna_height_m']
        if height > max_height_m:
            continue
        for arm, summary in entry['comparison'].items():
            for site in summary['sites']:
                key = (arm, round(site['lat'], 7), round(site['lon'], 7))
                weighted = site.get('weighted_marginal_area_m2_equivalent')
                if weighted is None:
                    continue
                grouped[key].append({
                    'id_at_height': site['id'], 'height_m': height,
                    'lat': site['lat'], 'lon': site['lon'],
                    'weighted_marginal_area_m2_equivalent': weighted,
                    'marginal_modelled_local_area_m2': site['marginal_modelled_local_area_m2'],
                    'screened_paths': site['screened_paths_with_nonnegative_margin'],
                    'fresnel_sufficient_paths': site['fresnel_sufficient_paths'],
                    'backhaul_verified': False,
                })
    arms = {}
    for arm in sorted({key[0] for key in grouped}):
        options = []
        for key, variants in grouped.items():
            if key[0] != arm:
                continue
            valid = [v for v in variants if not require_screened_path or v['screened_paths'] > 0]
            if not valid:
                continue
            # Compare each location's measured-at-this-height *planning score*;
            # choose the lowest tested height within 5% of its best weighted value.
            peak = max(v['weighted_marginal_area_m2_equivalent'] for v in valid)
            close = [v for v in valid if v['weighted_marginal_area_m2_equivalent'] >= .95 * peak]
            best = min(close, key=lambda v: (v['height_m'], -v['screened_paths'], v['id_at_height']))
            options.append({**best, 'tested_heights_m': sorted(v['height_m'] for v in variants),
                            'minimum_tested_height_with_screened_path_m': min((v['height_m'] for v in variants if v['screened_paths'] > 0), default=None),
                            'highest_observed_weighted_score_m2_equivalent': peak})
        options.sort(key=lambda v: (-v['weighted_marginal_area_m2_equivalent'], v['height_m'], v['lat'], v['lon']))
        arms[arm] = {'site_height_options': options[:top_n], 'eligible_location_count': len(options)}
    return {
        'experiment': 'C3-K exploratory height-aware options from C3-J output',
        'status': 'experimental_only', 'selection': arms,
        'limitations': [
            'Candidate discovery and ranking were rerun at each height: different site sets may be compared.',
            'Marginal areas from separate height runs cannot be added to estimate mixed-height combined coverage.',
            'A coordinate absent at a height was not assessed at that height; no interpolation is performed.',
            'Five options are not a joint mixed-height optimum; fixed-coordinate shared-grid RF reruns are required.',
            'Screened paths require terrain, Fresnel and nonnegative theoretical margin; they are not verified connectivity.',
            'Antenna mounting feasibility, permissions, structural constraints, clutter and interference are not assessed.',
        ]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=Path('c3j-height-results.json'))
    parser.add_argument('--output', type=Path, default=Path('c3k-options.json'))
    parser.add_argument('--max-height', type=float, default=15)
    parser.add_argument('--require-screened-path', action='store_true')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output exists; refusing overwrite')
    report = analyse(json.loads(args.input.read_text(encoding='utf-8')),
                     max_height_m=args.max_height, require_screened_path=args.require_screened_path)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2)
    for arm, result in report['selection'].items():
        print(arm, 'eligible locations:', result['eligible_location_count'])
        for i, site in enumerate(result['site_height_options'], 1):
            print(f"  {i}. {site['lat']:.5f},{site['lon']:.5f} | {site['height_m']:g}m | "
                  f"weighted={site['weighted_marginal_area_m2_equivalent']/1e6:.2f} | "
                  f"screened paths={site['screened_paths']}")
    print('Saved:', args.output)


if __name__ == '__main__':
    main()
