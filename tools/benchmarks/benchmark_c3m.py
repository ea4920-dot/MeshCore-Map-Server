"""Run one C3-L fixed-pool RF experiment, compare pure-coverage vs practical-height choices,
and optionally attach separate C3-H2 backhaul diagnostics. No production changes.
"""
import argparse
import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from planning.practical_selection import select_practical_installations


def run(config, database, *, pool_size=6, heights=(5,8,12), max_height=12,
        retain_fraction=.95, with_backhaul=False, **budgets):
    import planning.report_runner as benchmark_c3l
    from planning.optimizer import choose_installations
    captured={}
    original=benchmark_c3l.choose_installations
    def capture(options,weights,**kwargs):
        captured['options']=options
        captured['weights']=weights
        return choose_installations(options,weights,**kwargs)
    benchmark_c3l.choose_installations=capture
    try:
        baseline=benchmark_c3l.run(config,database,pool_size=pool_size,heights=heights,max_height_m=max_height,**budgets)
    finally:
        benchmark_c3l.choose_installations=original
    practical=(select_practical_installations(captured['options'],captured['weights'],max_height_m=max_height,retain_fraction=retain_fraction)
               if captured else {'status':'no_complete_options','selected':[]})
    report={'experiment':'C3-M practical-height comparison','status':'experimental_only',
            'baseline':baseline['optimization'],'practical':practical,
            'assessment_summary':{k:baseline[k] for k in ('assessed_complete_options','incomplete','skipped','terrain_work_units_consumed','elapsed_seconds','evidence_diagnostics')},
            'limitations':['Height preference is a heuristic, not an installation cost model.',
                           'RF coverage and screened backhaul are predictions, not confirmed links.',
                           'Only selected sites are backhaul-screened; this is not a joint constrained optimiser.']}
    if with_backhaul and practical.get('selected'):
        from copy import deepcopy
        from benchmark_c3h2 import run as backhaul_run
        backhaul_sites=[]
        for selected in practical['selected']:
            per_site_config=deepcopy(config)
            per_site_config['planning']['candidate_height_m']=selected['height_m']
            single={'comparison':{'practical':{'selected':[
                {'id':selected['site_id'],'lat':selected['lat'],'lon':selected['lon']} ]}}}
            assessed=backhaul_run(single,per_site_config,database)
            site=assessed['comparison']['practical']['sites'][0]
            site['height_m']=selected['height_m']
            backhaul_sites.append(site)
        report['backhaul_diagnostics']={'status':'experimental_only', 'sites':backhaul_sites,
            'note':'Screened at each selected candidate height. Not verified network connectivity.'}
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--database',type=Path,required=True)
    p.add_argument('--dem-dir',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--pool-size',type=int,default=6)
    p.add_argument('--heights',type=float,nargs='+',default=[5,8,12])
    p.add_argument('--max-height',type=float,default=12)
    p.add_argument('--retain-fraction',type=float,default=.95)
    p.add_argument('--with-backhaul',action='store_true')
    p.add_argument('--work-per-option',type=int,default=800000)
    p.add_argument('--total-work',type=int,default=8000000)
    p.add_argument('--total-seconds',type=float,default=300)
    a=p.parse_args()
    for f in (a.input,a.database):
        if not f.is_file():p.error(f'missing input: {f}')
    if not a.dem_dir.is_dir():p.error('missing DEM directory')
    if a.output.exists():p.error('output already exists; refusing overwrite')
    os.environ['DEM_DATA_DIR']=str(a.dem_dir.resolve())
    os.environ.setdefault('DATA_DIR',str(a.database.resolve().parent))
    report=run(json.loads(a.input.read_text()),a.database,pool_size=a.pool_size,
               heights=a.heights,max_height=a.max_height,retain_fraction=a.retain_fraction,with_backhaul=a.with_backhaul,
               per_option_work=a.work_per_option,total_work=a.total_work,total_seconds=a.total_seconds)
    with a.output.open('x') as f:json.dump(report,f,indent=2)
    for name in ('baseline','practical'):
        arm=report[name]
        print(name,':',len(arm['selected']),'sites; weighted=',round(arm.get('total_weighted_area_m2_equivalent',0)/1e6,2))
        for s in arm['selected']:
            print(' ',s['site_id'],f"{s['height_m']:g}m",f"{s['weighted_marginal_area_m2_equivalent']/1e6:.2f} weighted km2-eq")
    print('Saved:',a.output)
if __name__=='__main__':main()
