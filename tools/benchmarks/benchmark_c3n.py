"""Read-only C3-N comparison using a completed C3-M --with-backhaul JSON report."""
import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from stage_c3_antenna_gain import compare_gain


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--gains', type=float, nargs='+', default=[3, 6])
    parser.add_argument('--feeder-loss', type=float, default=0.5)
    args = parser.parse_args()
    if not args.input.is_file():
        parser.error('input file does not exist')
    if args.output.exists():
        parser.error('refusing to overwrite existing output')
    result = compare_gain(json.loads(args.input.read_text(encoding='utf-8')),
                          gains=args.gains, feeder_loss_db=args.feeder_loss)
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(result, file, indent=2)
    for site in result['sites']:
        print(f"{site['site_id']} at {site['height_m']}m")
        for option in site['options']:
            print(f"  {option['gain_dbi']:g} dBi: {option['screened_path_count']} screened paths (unverified)")
    print('Saved:', args.output)


if __name__ == '__main__':
    main()
