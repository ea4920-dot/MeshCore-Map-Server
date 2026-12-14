"""Benchmark real site endpoints with deterministic synthetic repeater directory."""
import json, os, resource, time, math
from pathlib import Path
from collections import Counter


def main():
    import app as server
    import rf.crc_engine_config as config
    from rf.crc_full_adapter import FullCRC
    import rf.coverage_assessment as coverage_assessment
    # The runner installs a private snapshot before importing app.
    with server.connect() as db:
        rows = db.execute('SELECT id, source FROM sessions').fetchall()
        if not rows or any(not (r['source'] or '').startswith('SYNTHETIC') for r in rows):
            raise RuntimeError('Expected synthetic sessions only')
        # Each synthetic drive represents a distinct survey in this fixture.
        db.execute('UPDATE sessions SET survey_id=id, segment_index=0, antenna_gain_dbi=3 WHERE survey_id IS NULL')
    mode = os.environ['BENCH_MODE']
    height = int(os.environ.get('SITE_HEIGHT','12'))
    payload = dict(lat=51.56692, lon=-1.77841, height=height, gain=3)
    timings = {}
    def instrument(owner,name):
        original=getattr(owner,name)
        def timed(*args,**kwargs):
            start=time.monotonic()
            result=None
            try:
                result=original(*args,**kwargs)
                return result
            finally:
                row=timings.setdefault(name,dict(calls=0,seconds=0.0,results=0))
                row['calls']+=1; row['seconds']+=time.monotonic()-start
                row['results']+=result is not None
        wrapper=staticmethod(timed) if isinstance(owner,type) and isinstance(owner.__dict__.get(name),staticmethod) else timed
        setattr(owner,name,wrapper)
        if getattr(coverage_assessment,name,None) is original: setattr(coverage_assessment,name,timed)
    for name in ('_point','_area_on_simulation'): instrument(FullCRC,name)
    for name in ('native_point_profile','prepare_native_area','site_cached_coverage_loss'): instrument(config,name)
    start=time.monotonic()
    response=server.app.test_client().post('/api/lab/site-assessment',json=payload)
    elapsed=time.monotonic()-start
    report=response.get_json() or {}
    def cgroup(name):
        p=Path('/sys/fs/cgroup')/name
        return p.read_text().strip() if p.exists() else None
    sections = []
    for name, item in [('local', report.get('local_coverage')), ('wide', report.get('coverage'))] + [('refinement', x) for x in report.get('refinements', [])]:
        if not isinstance(item, dict): continue
        cells=item.get('cells', [])
        sections.append(dict(name=name, cells=len(cells), proposed=dict(Counter(c.get('proposed_local_state') for c in cells)), existing=dict(Counter(c.get('existing_state') for c in cells)), limits=item.get('computation_limits')))
    result=dict(mode=mode,height=height,http_status=response.status_code,seconds=elapsed,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,memory_peak_bytes=cgroup('memory.peak'),memory_max=cgroup('memory.max'),cpu_max=cgroup('cpu.max'),heights=report.get('heights'),recommended_height=report.get('recommended_height'),terrain_work_units=report.get('terrain_work_units'),network=report.get('network'),sections=sections,timings=timings,report=report)
    print('BENCH_RESULT '+json.dumps(result,allow_nan=False),flush=True)
    if response.status_code!=200 or not sections: raise SystemExit(2)
    if not (report.get('network') or {}).get('selected_ids'):
        raise SystemExit('Fixture selected no eligible repeaters')
    if not report.get('links'):
        raise SystemExit('No backhaul links assessed')

if __name__=='__main__': main()
