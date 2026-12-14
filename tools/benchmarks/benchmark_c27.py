#!/usr/bin/env python3
"""Bounded, opt-in live Stage C2.7 resolution benchmark (stdlib only)."""
import argparse
import copy
import json
import statistics
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def benchmark(base_url, payload, modes, repeats, timeout):
    if not isinstance(payload, dict) or set(payload) != {'planning', 'assessment'}:
        raise ValueError('Input JSON must contain exactly planning and assessment objects')
    if not isinstance(payload['planning'], dict) or not isinstance(payload['assessment'], dict):
        raise ValueError('planning and assessment must be objects')
    results = []
    for mode in modes:
        for iteration in range(1, repeats + 1):
            request_payload = copy.deepcopy(payload)
            request_payload['verification_mode'] = mode
            body = json.dumps(request_payload, allow_nan=False).encode('utf-8')
            req = urllib.request.Request(
                base_url.rstrip('/') + '/api/lab/stage-b/explore',
                data=body, headers={'Content-Type': 'application/json'}, method='POST')
            started = time.perf_counter()
            status = None
            response = None
            error = None
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = resp.status
                    response = json.load(resp)
            except urllib.error.HTTPError as exc:
                status = exc.code
                try:
                    response = json.loads(exc.read().decode('utf-8'))
                except (ValueError, UnicodeDecodeError):
                    error = f'HTTP {exc.code}: non-JSON response'
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                error = f'{type(exc).__name__}: {exc}'
            elapsed = round(time.perf_counter() - started, 3)
            ranking = (response or {}).get('ranking') or {}
            limits = (response or {}).get('limits') or {}
            entries = ranking.get('ranked') or []
            excluded = ranking.get('excluded') or []
            entry = {
                'mode': mode, 'iteration': iteration, 'elapsed_seconds': elapsed,
                'http_status': status, 'error': error or ((response or {}).get('error')),
                'resolution_m': limits.get('screening_cell_size_m'),
                'assessed_candidates': ranking.get('assessed_candidate_count'),
                'ranked_candidates': len(entries), 'excluded_candidates': len(excluded),
                'limits': limits,
                'ranked': [{
                    'id': item.get('id'), 'lat': item.get('lat'), 'lon': item.get('lon'),
                    'local_pass_area_m2': item.get('local_pass_area_m2'),
                    'additional_local_area_m2': item.get('additional_local_area_m2'),
                    'backhaul_state': item.get('backhaul_state')
                } for item in entries],
                'excluded': excluded,
            }
            results.append(entry)
            print(f"{mode} run {iteration}: HTTP {status or '-'} | {elapsed:.2f}s | "
                  f"resolution={entry['resolution_m']}m | ranked={len(entries)} | excluded={len(excluded)}"
                  + (f" | ERROR: {entry['error']}" if entry['error'] else ''), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path, help='JSON with planning and assessment objects')
    parser.add_argument('--url', default='http://127.0.0.1:8080')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--timeout', type=int, default=240)
    parser.add_argument('--output', type=Path, default=Path('c27-benchmark-results.json'))
    parser.add_argument('--modes', nargs='+', choices=['preliminary', 'fine_1km'],
                        default=['preliminary', 'fine_1km'])
    args = parser.parse_args()
    if not 1 <= args.repeats <= 3 or not 10 <= args.timeout <= 600:
        parser.error('repeats must be 1..3 and timeout 10..600 seconds')
    payload = json.loads(args.input.read_text(encoding='utf-8'))
    print('Local endpoint only; no DB writes are requested. Modes may explore different candidate sites.')
    results = benchmark(args.url, payload, args.modes, args.repeats, args.timeout)
    report = {'timestamp_utc': datetime.now(timezone.utc).isoformat(),
              'source_input': str(args.input), 'url': args.url,
              'planning_recommendation_count': payload['planning'].get('recommendation_count'),
              'results': results,
              'warning': 'Different exploration resolutions may select different sites; area totals are not directly comparable. HTTP success does not imply completed RF assessment.'}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    print('Saved:', args.output)
    if any(r['http_status'] != 200 or r['error'] for r in results):
        raise SystemExit('One or more requests failed; inspect the JSON report.')


if __name__ == '__main__':
    main()
