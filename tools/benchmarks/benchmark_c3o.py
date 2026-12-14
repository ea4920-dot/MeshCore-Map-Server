"""Single experimental C3-O planning command (no public application changes)."""
import argparse
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from planning.pipeline import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--dem-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pool-size', type=int, default=6)
    parser.add_argument('--heights', type=float, nargs='+', default=[5, 8, 12])
    parser.add_argument('--max-height', type=float, default=12)
    parser.add_argument('--retain-fraction', type=float, default=0.95)
    parser.add_argument('--with-backhaul', action='store_true')
    parser.add_argument('--gains', type=float, nargs='+', default=[3, 6])
    parser.add_argument('--feeder-loss', type=float, default=0.5)
    parser.add_argument('--work-per-option', type=int, default=800000)
    parser.add_argument('--total-work', type=int, default=8000000)
    parser.add_argument('--total-seconds', type=float, default=300)
    args = parser.parse_args()
    if not args.input.is_file() or not args.database.is_file() or not args.dem_dir.is_dir():
        parser.error('input, SQLite database or DEM directory missing')
    if args.output.exists():
        parser.error('refusing to overwrite output')
    os.environ['DEM_DATA_DIR'] = str(args.dem_dir.resolve())
    os.environ.setdefault('DATA_DIR', str(args.database.resolve().parent))
    report = run(json.loads(args.input.read_text()), args.database,
                 pool_size=args.pool_size, heights=args.heights,
                 max_height=args.max_height, retain_fraction=args.retain_fraction,
                 with_backhaul=args.with_backhaul, gains=args.gains,
                 feeder_loss=args.feeder_loss,
                 per_option_work=args.work_per_option,
                 total_work=args.total_work, total_seconds=args.total_seconds)
    with args.output.open('x') as f:
        json.dump(report, f, indent=2)
    print(f"Complete options: {report['assessment_summary']['assessed_complete_options']}")
    print(f"Selected sites: {len(report['recommendations'])}")
    for s in report['recommendations']:
        print(f"  {s['rank']}. {s['site_id']} at {s['height_m']:g}m: "
              f"{s['weighted_marginal_area_m2_equivalent']/1e6:.2f} weighted km2-eq")
        for a in s.get('omni_antenna_options', []):
            print(f"     {a['gain_dbi']:g} dBi: {a['screened_path_count']} theoretical screened paths")
    print('Saved:', args.output)


if __name__ == '__main__':
    main()
