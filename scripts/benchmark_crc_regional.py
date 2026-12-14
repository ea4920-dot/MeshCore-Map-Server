"""Run the actual C3 Flask endpoint once, inside an isolated development container."""
import json
import os
from pathlib import Path
import resource
import shutil
import time


def cgroup(name):
    p = Path('/sys/fs/cgroup') / name
    return p.read_text().strip() if p.exists() else None


def main():
    shutil.copyfile('/fixture/wardriver.sqlite', '/data/wardriver.sqlite')
    payload = json.loads((Path('/fixture') / (os.environ['PLANNER_SPAN'] + '.json')).read_text())
    import rf.crc_engine_config as config
    import app
    calls = {'area_attempts': 0, 'area_results': 0}
    original = config.prepare_native_area

    def measured(*args, **kwargs):
        calls['area_attempts'] += 1
        result = original(*args, **kwargs)
        calls['area_results'] += result is not None
        return result

    # The coverage module may import the function directly or inside a call.
    import rf.coverage_assessment as coverage_assessment
    config.prepare_native_area = measured
    if getattr(coverage_assessment, 'prepare_native_area', None) is original:
        coverage_assessment.prepare_native_area = measured
    timings = {}
    from rf.crc_full_adapter import FullCRC
    def instrument(owner, name):
        original = getattr(owner, name)
        def timed(*args, **kwargs):
            start = time.monotonic()
            try:
                return original(*args, **kwargs)
            finally:
                row = timings.setdefault(name, {'calls': 0, 'seconds': 0.0})
                row['calls'] += 1
                row['seconds'] += time.monotonic() - start
        if isinstance(owner, type) and isinstance(owner.__dict__.get(name), staticmethod):
            timed = staticmethod(timed)
        setattr(owner, name, timed)
    for name in ('_point', '_area_on_simulation'):
        instrument(FullCRC, name)
    instrument(config, 'native_point_profile')
    start = time.monotonic()
    response = app.app.test_client().post('/api/lab/plan/c3', json=payload)
    elapsed = time.monotonic() - start
    report = response.get_json()
    summary = (report or {}).get('assessment_summary', {})
    output = dict(mode=os.environ['BENCH_MODE'], http_status=response.status_code,
                  seconds=elapsed, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  memory_peak_bytes=cgroup('memory.peak'), memory_max=cgroup('memory.max'),
                  cpu_max=cgroup('cpu.max'), area_calls=calls,
                  complete=summary.get('assessed_complete_options'),
                  incomplete=len(summary.get('incomplete', [])), skipped=len(summary.get('skipped', [])),
                  timings=timings, work=summary.get('terrain_work_units_consumed'), report=report)
    print('BENCH_RESULT ' + json.dumps(output, allow_nan=False), flush=True)
    if response.status_code != 200 or not output['complete']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
