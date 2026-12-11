#!/usr/bin/env python3
"""Compare two saved C3 planner JSON responses from matching planning requests.

Informational only: response JSON does not prove the DEM, database, software
configuration, or request inputs were identical. Does not make a pass/fail RF
accuracy claim. Store reports privately; they may include site coordinates.
"""
import argparse
import json
from pathlib import Path


def summarize(report):
    if not isinstance(report, dict) or not isinstance(report.get('assessment_summary'), dict):
        raise ValueError('Expected C3 planner JSON with assessment_summary')
    summary = report['assessment_summary']
    recommendations = report.get('recommendations', [])
    if not isinstance(recommendations, list):
        raise ValueError('recommendations must be an array')
    return {
        'complete': summary.get('assessed_complete_options'),
        'incomplete': len(summary.get('incomplete') or []),
        'skipped': len(summary.get('skipped') or []),
        'elapsed_seconds': summary.get('elapsed_seconds'),
        'terrain_work_units': summary.get('terrain_work_units_consumed'),
        'screening_cell_size_m': report.get('screening_cell_size_m'),
        'screening_grid_cell_count': summary.get('screening_grid_cell_count'),
        'recommendation_count': len(recommendations),
        'recommended_site_ids': [r.get('site_id') for r in recommendations],
        'status': report.get('status'),
    }


def compare(before, after):
    a, b = summarize(before), summarize(after)
    return {
        'baseline': a, 'consolidated': b,
        'screening_resolution_changed': a['screening_cell_size_m'] != b['screening_cell_size_m'],
        'caution': ('Use identical area, input request, database snapshot and DEM. '
                    'If screening resolution changes, RF results and rankings are not numerically equivalent. '
                    'Neither report proves field reception or network connectivity.'),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before', type=Path, required=True)
    parser.add_argument('--after', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    report = compare(json.loads(args.before.read_text()), json.loads(args.after.read_text()))
    output = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(output + '\n')
        print(f'Wrote {args.output}')
    else:
        print(output)
    return report


if __name__ == '__main__':
    main()
