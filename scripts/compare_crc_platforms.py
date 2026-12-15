"""Run identical native area and point probes in three existing Docker images."""
import json
import math
import subprocess
from pathlib import Path

PROBE = '''
import json, math
from crc_covlib import simulation as c
s=c.Simulation()
try:
 s.SetPropagationModel(c.PropagationModel.ITU_R_P_1812)
 s.SetTransmitterLocation(51.56692,-1.77841)
 s.SetTransmitterHeight(12); s.SetReceiverHeightAboveGround(2)
 s.SetTransmitterFrequency(869.618); s.SetTransmitterPolarization(c.Polarization.VERTICAL_POL)
 s.SetITURP1812TimePercentage(50); s.SetITURP1812LocationPercentage(50)
 s.SetITURP1812AverageRadioRefractivityLapseRate(40); s.SetITURP1812SeaLevelSurfaceRefractivity(320)
 for cat in c.P1812ClutterCategory: s.SetITURP1812RepresentativeClutterHeight(cat,0)
 source=c.TerrainElevDataSource.TERR_ELEV_GEOTIFF
 s.SetPrimaryTerrainElevDataSource(source); s.SetTerrainElevDataSourceDirectory(source,'/terrain')
 s.SetTerrainElevDataSourceSamplingMethod(source,c.SamplingMethod.NEAREST_NEIGHBOR)
 s.SetTerrainElevDataSamplingResolution(50); s.SetResultType(c.ResultType.PATH_LOSS_DB)
 out=[]
 for span,n in [(20,41),(98,99),(180,91)]:
  dy=span/222.39; dx=dy/math.cos(math.radians(51.56692))
  s.SetReceptionAreaCorners(51.56692-dy,-1.77841-dx,51.56692+dy,-1.77841+dx)
  s.SetReceptionAreaNumHorizontalPoints(n); s.SetReceptionAreaNumVerticalPoints(n)
  s.GenerateReceptionAreaResults(); status=s.GetGenerateStatus()
  rows=[]
  for y in range(n):
   for x in range(n):
    lat=s.GetReceptionAreaResultLatitude(x,y); lon=s.GetReceptionAreaResultLongitude(x,y)
    if math.hypot(lat-51.56692,lon+1.77841)<.003: continue
    area=s.GetReceptionAreaResultValue(x,y); point=s.GenerateReceptionPointResult(lat,lon)
    flags=s.GetGenerateStatus()
    rows.append([x,y,flags,area if math.isfinite(area) else None,point if math.isfinite(point) else None])
  out.append(dict(span=span,status=status,rows=rows))
 print('CRC_JSON='+json.dumps(out,allow_nan=False))
finally: s.Release()
'''

def run(image, arch):
    cmd=['docker','run','--rm','--platform','linux/'+arch,'--cpus=2','--memory=1g','--memory-swap=1g','-v',str(Path('dem-data-crc').resolve())+':/terrain:ro','--entrypoint','python',image,'-c',PROBE]
    output=subprocess.check_output(cmd,text=True,timeout=180)
    return json.loads(next(line[9:] for line in output.splitlines() if line.startswith('CRC_JSON=')))

def compare(ref, candidate):
    failed=False
    for a,b in zip(ref,candidate,strict=True):
        mismatch=0; invalid=0; valid=0; maximum=0.; parity=0.
        for r,s in zip(a['rows'],b['rows'],strict=True):
            if r[:3]!=s[:3]: mismatch+=1; continue
            if r[2]&3: invalid+=1; continue
            if any(v is None for v in r[3:]+s[3:]): mismatch+=1; continue
            valid+=1
            maximum=max(maximum,abs(r[3]-s[3]),abs(r[4]-s[4]))
            parity=max(parity,abs(r[3]-r[4]),abs(s[3]-s[4]))
        ok=a['span']==b['span'] and a['status']==b['status'] and mismatch==0 and valid>0 and maximum<=.001 and parity<=.001
        print(json.dumps(dict(span=a['span'],valid=valid,missing=invalid,mismatches=mismatch,max_cross_db=maximum,max_parity_db=parity,passed=ok)))
        failed |= not ok
    return failed

if __name__=='__main__':
    results={}
    for name,image,arch in [('reference','meshcore-crc-benchmark','amd64'),('amd64','meshcore-crc-benchmark-unified:amd64','amd64'),('arm64','meshcore-crc-benchmark-unified:arm64','arm64')]:
        print('Running '+name,flush=True)
        results[name]=run(image,arch)
        Path('crc-platform-'+name+'.json').write_text(json.dumps(results[name]))
    failed=False
    for a,b in [('reference','amd64'),('amd64','arm64')]:
        print(a+' versus '+b)
        failed |= compare(results[a],results[b])
    raise SystemExit(int(failed))
