"""Offline diagnostic: isolate model, terrain conversion and sampling effects."""
import argparse
import json
import math
import resource
import time
from contextlib import ExitStack
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform
from rf.crc_propagation import basic_loss
from rf.crc_full_adapter import FullCRC, _distance
from crc_covlib import simulation as c

TX = (51.56692, -1.77841)
FREQ = 869.618

def sample(datasets, coords):
    result = np.full(len(coords), np.nan)
    for ds in datasets:
        ids = np.flatnonzero(~np.isfinite(result))
        if not len(ids): break
        xs, ys = transform('EPSG:4326', ds.crs, [coords[i][1] for i in ids], [coords[i][0] for i in ids])
        for i, x, y, value in zip(ids, xs, ys, ds.sample(zip(xs, ys), masked=True)):
            row, col = ds.index(x, y)
            if 0 <= row < ds.height and 0 <= col < ds.width and not np.ma.is_masked(value[0]) and np.isfinite(value[0]):
                result[i] = value[0]
    return result

def stats(a, b):
    valid = np.isfinite(a) & np.isfinite(b)
    d = np.asarray(b)[valid] - np.asarray(a)[valid]
    return dict(paired=int(valid.sum()), missing_mismatch=int(np.sum(np.isfinite(a) != np.isfinite(b))),
                mean=float(d.mean()) if len(d) else None, rmse=float(np.sqrt(np.mean(d*d))) if len(d) else None,
                max_abs=float(np.max(np.abs(d))) if len(d) else None)

def loss(v):
    return float(v) if v is not None and math.isfinite(v) and v > 0 else None

def main():
    p = argparse.ArgumentParser(); p.add_argument('original'); p.add_argument('prepared'); a = p.parse_args()
    start = time.monotonic(); engine = FullCRC(a.prepared)
    with ExitStack() as stack:
        def open_dem(folder):
            files = sorted(Path(folder).glob('*.tif'))
            if not files: raise ValueError('No GeoTIFFs in '+folder)
            return [stack.enter_context(rasterio.open(f)) for f in files]
        orig, prep = open_dem(a.original), open_dem(a.prepared)
        model_diffs = []; native_diffs = []; terrain_a = []; terrain_b = []; native_a = []; native_b = []
        for km in (1, 10, 30, 60, 100):
            for bearing in (0, 90, 180, 270):
                # Controlled linear geographic path, not the production adaptive sampler.
                angle = math.radians(bearing)
                rx = (TX[0]+km*math.cos(angle)/111.195, TX[1]+km*math.sin(angle)/(111.195*math.cos(math.radians(TX[0]))))
                n = max(3, math.ceil(_distance(TX, rx)/25)+1)
                f = np.linspace(0, 1, n); coords = [(TX[0]+t*(rx[0]-TX[0]), TX[1]+t*(rx[1]-TX[1])) for t in f]
                h1, h2 = sample(orig, coords), sample(prep, coords)
                terrain_a.extend(h1); terrain_b.extend(h2)
                for ht in (3, 12):
                    with engine._simulation(TX, ht, 2, FREQ) as s:
                        native = engine._point(s, TX, rx)
                        native_h = np.array([s.GetTerrainElevation(*q, float('nan')) for q in coords])
                        if ht == 3: native_a.extend(h2); native_b.extend(native_h)
                        row = dict(km=km, bearing=bearing, height=ht, rx=rx, samples=n, native_status=native.status, native_loss=native.loss_db, original_missing=int(np.sum(~np.isfinite(h1))), prepared_missing=int(np.sum(~np.isfinite(h2))))
                        for label, h in [('original', h1), ('prepared', h2)]:
                            if not np.all(np.isfinite(h)): continue
                            detail = s.GenerateProfileReceptionPointDetailedResult(*rx, n, h.tolist(), ituRadioClimaticZoneProfile=[c.ITURadioClimaticZone.ITU_INLAND.value]*n)
                            status = s.GetGenerateStatus()
                            full = loss(detail.result) if not status & 3 else None
                            legacy = loss(basic_loss(TX, rx, f.tolist(), h.tolist(), detail.pathLength_km*1000, ht, 2, FREQ))
                            row.update({label+'_full':full, label+'_legacy':legacy, label+'_profile_status':status})
                            if full is not None and legacy is not None: model_diffs.append(full-legacy)
                            if label == 'original' and legacy is not None and native.loss_db is not None: native_diffs.append(native.loss_db-legacy)
                        print(json.dumps(row, allow_nan=False), flush=True)
        def differences(d): return stats(np.zeros(len(d)), np.array(d))
        summary = dict(original_vs_prepared_elevation_m=stats(np.array(terrain_a), np.array(terrain_b)), prepared_vs_native_elevation_m=stats(np.array(native_a), np.array(native_b)), matched_profile_model_db=differences(model_diffs), controlled_original_vs_native_db=differences(native_diffs), seconds=time.monotonic()-start, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        print(json.dumps({'summary':summary}, allow_nan=False))
        if not model_diffs or not native_diffs: raise SystemExit('No valid paired RF results')

if __name__ == '__main__': main()
