"""Prepare a bounded, immutable terrain snapshot before starting workers."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile


def fingerprint(files):
    result = {}
    for path in files:
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        result[path.name] = digest.hexdigest()
    return result


def prepare(source, target):
    import rasterio
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or source in target.parents or target in source.parents:
        raise ValueError('Terrain directories must be separate')
    files = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in ('.tif', '.tiff'))
    if not files or len(files) > 16:
        raise ValueError('Expected 1 to 16 original GeoTIFFs')
    manifest = {'version': 'wgs25-nearest-v1', 'source': fingerprint(files)}
    if target.exists():
        marker = target / 'manifest.json'
        if marker.is_file() and json.loads(marker.read_text()) == manifest and all((target / p.name).is_file() for p in files):
            print('Prepared terrain already current', flush=True)
            return
        raise ValueError('Prepared terrain exists but differs; stop service and move it aside before retrying')
    plans = []
    total = 0
    for p in files:
        with rasterio.open(p) as s:
            if s.crs is None or s.nodata is None or s.count != 1:
                raise ValueError('Single-band DEM with CRS and NoData required: ' + p.name)
            t, w, h = calculate_default_transform(s.crs, 'EPSG:4326', s.width, s.height, *s.bounds, resolution=(.000225, .000225))
            total += w*h
            plans.append((p,t,w,h))
    if total > 100_000_000:
        raise ValueError('Prepared terrain exceeds 100 million pixel limit')
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target.parent).free < total*4 + 64*1024*1024:
        raise ValueError('Insufficient free disk space for terrain preparation')
    temp = Path(tempfile.mkdtemp(prefix='.crc-prepare-', dir=target.parent))
    try:
        with rasterio.Env(GDAL_CACHEMAX=64*1024*1024):
            for p,t,w,h in plans:
                with rasterio.open(p) as s, rasterio.open(temp/p.name, 'w', driver='GTiff', width=w, height=h, count=1, dtype='float32', crs='EPSG:4326', transform=t, nodata=-9999., compress='deflate', tiled=True, blockxsize=256, blockysize=256) as d:
                    reproject(rasterio.band(s,1), rasterio.band(d,1), src_nodata=s.nodata, dst_nodata=-9999., resampling=Resampling.nearest, num_threads=1, warp_mem_limit=64)
        if fingerprint(files) != manifest['source']:
            raise ValueError('Original terrain changed during preparation')
        (temp/'manifest.json').write_text(json.dumps(manifest, sort_keys=True))
        if target.exists():
            raise ValueError('Prepared terrain destination appeared during conversion')
        temp.rename(target)
        print('Prepared terrain ready:', target, flush=True)
    finally:
        if temp.exists():
            shutil.rmtree(temp)


if __name__ == '__main__':
    prepare(os.environ['DEM_DATA_DIR'], os.environ['RF_CRC_TERRAIN_DIR'])
