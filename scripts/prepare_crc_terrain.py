"""Offline, one-file-at-a-time DEM conversion; original files are never modified."""
import argparse
from pathlib import Path
import rasterio
from rasterio.warp import calculate_default_transform, reproject, Resampling


def convert(src, dst):
    if dst.exists():
        raise FileExistsError(dst)
    temp = dst.with_suffix('.partial')
    try:
        with rasterio.open(src) as ds:
            if not ds.crs or ds.count != 1 or ds.nodata is None:
                raise ValueError(f'{src}: require single band, CRS and explicit NoData')
            transform, width, height = calculate_default_transform(ds.crs, 'EPSG:4326', ds.width, ds.height, *ds.bounds)
            if width * height > 100_000_000:
                raise ValueError('Tile too large; split before conversion')
            with rasterio.open(temp, 'w', driver='GTiff', width=width, height=height, count=1,
                               dtype='float32', crs='EPSG:4326', transform=transform,
                               nodata=-9999, compress='deflate', tiled=True) as out:
                reproject(rasterio.band(ds, 1), rasterio.band(out, 1), src_nodata=ds.nodata,
                          dst_nodata=-9999, resampling=Resampling.nearest, num_threads=1, warp_mem_limit=64)
        temp.rename(dst)
    finally:
        temp.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path); p.add_argument('destination', type=Path)
    a = p.parse_args()
    if a.source.resolve() == a.destination.resolve() or a.source.resolve() in a.destination.resolve().parents:
        p.error('Use a separate destination outside the source directory')
    files = sorted(x for x in a.source.rglob('*') if x.suffix.lower() in ('.tif', '.tiff'))
    if not files:
        p.error('No GeoTIFF files found')
    for src in files:
        dst = a.destination / src.relative_to(a.source)
        dst.parent.mkdir(parents=True, exist_ok=True)
        convert(src, dst)
        print(dst, flush=True)

if __name__ == '__main__':
    main()
