"""Compare actual C3 endpoint in fresh processes; no production calls."""
import argparse
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time


def normalize(value):
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items() if k != 'elapsed_seconds'}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def child(args):
    import app as server
    import _meshcore_rf_native as native
    assert hasattr(native, "affine_pixels"), "Rebuild Rust extension"
    payload = json.loads(Path(args.input).read_text())
    start = time.perf_counter()
    response = server.app.test_client().post('/api/lab/plan/c3', json=payload)
    elapsed = time.perf_counter() - start
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss /= 1048576 if sys.platform == 'darwin' else 1024
    if response.status_code != 200:
        raise RuntimeError(f'HTTP {response.status_code}: {response.get_data(as_text=True)[:500]}')
    print(json.dumps({'seconds': elapsed, 'rss_mib': rss, 'response': response.get_json()}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default='benchmarks/c3_swindon.json')
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--child', action='store_true')
    args = parser.parse_args()
    if args.child:
        return child(args)
    if args.runs < 1:
        parser.error('runs must be positive')
    results = {'1': [], '2': []}
    for i in range(args.runs):
        for mode in ('1', '2') if i % 2 == 0 else ('2', '1'):
            env = dict(os.environ, RF_C3_PROFILE_CACHE="1", RF_NATIVE_GEOMETRY="1", RF_GEOMETRY_SIMD="0", RF_C3_WORKERS=mode)
            env.setdefault('DATA_DIR', str(Path('data').resolve()))
            env.setdefault('DEM_DATA_DIR', str(Path('dem-data').resolve()))
            out = subprocess.check_output([sys.executable, '-m', 'scripts.benchmark_c3_workers', '--child', '--input', args.input], env=env, text=True)
            result = json.loads(out.strip().splitlines()[-1])
            results[mode].append(result)
            print(f"workers={mode} time={result['seconds']:.3f}s peak RSS={result['rss_mib']:.1f} MiB", flush=True)
    reference = normalize(results['1'][0]['response'])
    equal = all(normalize(r['response']) == reference for group in results.values() for r in group)
    a, b = (statistics.median(r['seconds'] for r in results[m]) for m in ('1','2'))
    Path('benchmarks/c3_workers_results.json').write_text(json.dumps(results, indent=2))
    print(f'Baseline={a:.3f}s workers={b:.3f}s speedup={a/b:.2f}x; outputs equal (excluding elapsed_seconds): {equal}')
    print('CPU and memory quotas NOT enforced by this script.')
    if not equal:
        sys.exit(1)

if __name__ == '__main__':
    main()
