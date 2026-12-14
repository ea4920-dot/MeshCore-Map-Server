"""Benchmark real site endpoints with deterministic synthetic repeater directory."""
import json, os, resource, time, math
from pathlib import Path
from collections import Counter


def main():
    import app as server
    import rf.crc_engine_config as config
    from rf.crc_full_adapter import FullCRC
    import rf.coverage_assessment as coverage_assessment
    key = 'ab' * 32
    with server.connect() as db:
        db.execute('INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)', (key,'Benchmark existing',51.58,-1.80))
    mode = os.environ['BENCH_MODE']
    span = float(os.environ['SPAN_KM'])
    lat, lon = 51.56692, -1.77841
    dy = span / 222.39
    dx = dy / math.cos(math.radians(lat))
    radio = dict(transmit_power_dbm=22, transmit_antenna_gain_dbi=3, receive_antenna_gain_dbi=3, transmit_system_loss_db=0.5, receive_system_loss_db=0.5, receiver_sensitivity_dbm=-125)
    payload = dict(boundary=dict(west=lon-dx,east=lon+dx,south=lat-dy,north=lat+dy),cell_size_m=1000,active_repeater_ids=[key],existing_antenna_height_m=10,existing_radio_profiles={key:radio},proposed_repeater=dict(coordinates=[lat,lon],antenna_height_m=12,radio_profile=radio),receiver_radio_profile=radio,receiver_antenna_height_m=2,radio_frequency_mhz=869.618,fresnel_clearance_fraction=0.6,required_link_margin_db=0,direction='bidirectional')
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
    response=server.app.test_client().post('/api/lab/coverage-assessment',json=payload)
    elapsed=time.monotonic()-start
    report=response.get_json() or {}
    cells=report.get('cells',[])
    def cgroup(name):
        p=Path('/sys/fs/cgroup')/name
        return p.read_text().strip() if p.exists() else None
    result=dict(mode=mode,span_km=span,http_status=response.status_code,seconds=elapsed,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,memory_peak_bytes=cgroup('memory.peak'),memory_max=cgroup('memory.max'),cpu_max=cgroup('cpu.max'),cell_count=len(cells),proposed_states=dict(Counter(c['proposed_local_state'] for c in cells)),existing_states=dict(Counter(c['existing_state'] for c in cells)),limits=report.get('computation_limits'),areas={k:v for k,v in report.items() if k.endswith('_area_m2')},timings=timings,report=report)
    print('BENCH_RESULT '+json.dumps(result,allow_nan=False),flush=True)
    if response.status_code!=200 or not cells: raise SystemExit(2)

if __name__=='__main__': main()
