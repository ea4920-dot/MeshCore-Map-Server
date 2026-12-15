"""Standalone native CRC area/point parity probe; not a production RF adapter."""
import argparse
import json
import math
import resource
import time


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('terrain'); p.add_argument('--lat', type=float, required=True); p.add_argument('--lon', type=float, required=True)
    p.add_argument('--span-km', type=float, default=20); p.add_argument('--spacing-m', type=float, default=1000)
    p.add_argument('--terrain-step-m', type=float, required=True)
    a = p.parse_args()
    if not (0 < a.span_km <= 240 and 100 <= a.spacing_m <= 24000 and 1 <= a.terrain_step_m <= 100 and abs(a.lat) < 79):
        p.error('Invalid benchmark geometry')
    n = math.ceil(a.span_km*1000/a.spacing_m)+1
    if n*n > 10000: p.error('Benchmark capped at 10000 points')
    from crc_covlib import simulation as c
    s = c.Simulation()
    try:
        s.SetPropagationModel(c.PropagationModel.ITU_R_P_1812)
        s.SetTransmitterLocation(a.lat,a.lon); s.SetTransmitterHeight(12); s.SetReceiverHeightAboveGround(2)
        s.SetTransmitterFrequency(869.618); s.SetTransmitterPolarization(c.Polarization.VERTICAL_POL)
        s.SetITURP1812TimePercentage(50); s.SetITURP1812LocationPercentage(50)
        s.SetITURP1812AverageRadioRefractivityLapseRate(40); s.SetITURP1812SeaLevelSurfaceRefractivity(320)
        for cat in c.P1812ClutterCategory: s.SetITURP1812RepresentativeClutterHeight(cat,0)
        source=c.TerrainElevDataSource.TERR_ELEV_GEOTIFF
        s.SetPrimaryTerrainElevDataSource(source); s.SetTerrainElevDataSourceDirectory(source,a.terrain)
        s.SetTerrainElevDataSourceSamplingMethod(source,c.SamplingMethod.NEAREST_NEIGHBOR)
        s.SetTerrainElevDataSamplingResolution(a.terrain_step_m)
        s.SetResultType(c.ResultType.PATH_LOSS_DB)
        dy=a.span_km/222.39; dx=dy/math.cos(math.radians(a.lat))
        s.SetReceptionAreaCorners(a.lat-dy,a.lon-dx,a.lat+dy,a.lon+dx)
        s.SetReceptionAreaNumHorizontalPoints(n); s.SetReceptionAreaNumVerticalPoints(n)
        t=time.monotonic(); s.GenerateReceptionAreaResults(); elapsed=time.monotonic()-t
        status=s.GetGenerateStatus(); errors=[]; missing=0
        for y in sorted({0,n//2,n-1}):
            for x in sorted({0,n//2,n-1}):
                lat=s.GetReceptionAreaResultLatitude(x,y); lon=s.GetReceptionAreaResultLongitude(x,y)
                if math.hypot(lat-a.lat,lon-a.lon)<.003: continue
                v=s.GetReceptionAreaResultValue(x,y); point=s.GenerateReceptionPointResult(lat,lon)
                if s.GetGenerateStatus() & 3 or not all(map(math.isfinite,(v,point))): missing+=1
                else: errors.append(abs(v-point))
        print(json.dumps(dict(points=n*n, seconds=elapsed, area_status=status, terrain_missing=bool(status&3), probe_missing=missing, parity_max_db=max(errors,default=None), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),indent=2))
    finally: s.Release()

if __name__=='__main__': main()
