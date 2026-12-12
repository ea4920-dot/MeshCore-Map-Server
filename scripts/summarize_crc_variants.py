import json,sys,math
from pathlib import Path
for name in sys.argv[1:]:
    rows=[json.loads(x) for x in Path(name).read_text().splitlines() if x.startswith('{')]
    summaries=[r['summary'] for r in rows if 'summary' in r]
    if len(summaries)!=1: raise SystemExit('Incomplete report: '+name)
    s=summaries[0]; paths=[r for r in rows if 'km' in r]
    if len(paths)!=40: raise SystemExit('Expected 40 scenarios: '+name)
    paired=[(r['native_loss']-r['original_legacy'],r) for r in paths if r.get('native_loss') is not None and r.get('original_legacy') is not None]
    if not paired: raise SystemExit('No paired paths: '+name)
    mismatch=sum((r['original_missing']==0)!=(r.get('native_loss') is not None) for r in paths)
    print(name, json.dumps(s), 'path availability mismatches:',mismatch)
    for delta,r in sorted(paired,key=lambda x:abs(x[0]),reverse=True)[:4]:
        print('  worst:',r['km'],r['bearing'],r['height'],round(delta,4),'dB')
