"""Print an entirely synthetic D3.5 evidence/model comparison (no database access)."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests/network'))
sys.path.insert(0, str(ROOT))

from test_d3_synthetic_comparison import scenario, evidence_rows, assess, selected


def main():
    grid, model, cells = scenario()
    result = assess(grid, model, evidence_rows(cells))
    labels = ('Observed + modelled', 'Observed only',
              'Modelled only', 'Insufficient evidence')
    print('D3.5 synthetic coverage comparison')
    print('All locations and packet data are synthetic; no real coverage is verified.')
    print('Scenario: hypothetical repeater; fixed 1000 m RF cells.')
    for label, cell in zip(labels, cells):
        record = selected(result, cell)
        print(f'{label}: {record["classification"]}; '
              f'packets={record["observed_packet_count"]}; '
              f'recent_surveys={record["recent_distinct_d1_surveys"]}; '
              f'quality={record["evidence_quality"]}')
    print('Observation scan:', result['summary']['scan_completeness'])
    print('Unassigned rows:', result['summary']['spatial_join']['rows_scanned']
          - result['summary']['spatial_join']['assigned_packets'])
    print('No missing packets interpreted as failed reception.')


if __name__ == '__main__':
    main()
