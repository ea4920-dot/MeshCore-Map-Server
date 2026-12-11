"""Read-only D2 evidence summary. Never prints locations or public keys."""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage_d2_repeater_evidence import assess_repeater_evidence


def main():
    parser = argparse.ArgumentParser(description='Read-only passive repeater evidence audit')
    parser.add_argument('--db', type=Path, default=Path('data/wardriver.sqlite'))
    parser.add_argument('--max-packet-rows', type=int, default=250_000)
    args = parser.parse_args()
    db = args.db.resolve()
    if not db.is_file():
        parser.error(f'Database not found: {db}')
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as con:
        con.execute('PRAGMA query_only=ON')
        try:
            report = assess_repeater_evidence(con, max_packet_rows=args.max_packet_rows)
        except ValueError as error:
            parser.error(str(error))
    print('D2 passive repeater evidence (read-only)')
    print('Scan:', report['status'])
    for label, value in report['summary'].items():
        print(f'  {label}: {value}')
    for label in ('scanned_packet_rows', 'legacy_or_missing_survey_rows',
                  'ambiguous_route_rows', 'likely_route_rows'):
        print(f'  {label}: {report["scan"][label]}')
    if report['scan']['warning']:
        print('WARNING:', report['scan']['warning'])
    print('Eligibility is NOT proof of direct reception or confirmed location.')


if __name__ == '__main__':
    main()
