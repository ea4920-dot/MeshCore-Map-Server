"""Offline, bounded terrain alternatives; never overwrite existing data."""
import argparse
from pathlib import Path
import math
import rasterio
from rasterio.warp import calculate_default_transform, reproject, Resampling

VARIANTS = {'wgs40-nearest': ('EPSG:4326', (0.00036, 0.00036), Resampling.nearest),
            'wgs25-nearest': ('EPSG:4326', (0.000225, 0.000225), Resampling.nearest),
            'wgs25-bilinear': ('EPSG:4326', (0.000225, 0.000225), Resampling.bilinear),
            'utm50-nearest': ('EPSG:32630', (50, 50), Resampling.nearest)}

def main():
    p = argparse.ArgumentParser(); p.add_argument('original'); p.add_argument('output'); p.add_argument('variant', choices=VARIANTS); a=p.parse_args()
    srcdir=Path(a.original).resolve(); out=Path(a.output).resolve()
    if out == srcdir or out.exists(): raise SystemExit('Output must be a new directory')
    files=sorted(srcdir.glob('*.tif'))
    if not files: raise SystemExit('No input TIFFs')
    crs,res,method=VARIANTS[a.variant]; plans=[]; total=0
    for f in files:
        with rasterio.open(f) as s:
            if s.crs is None or s.nodata is None: raise ValueError('CRS and NoData required: '+str(f))
            t,w,h=calculate_default_transform(s.crs,crs,s.width,s.height,*s.bounds,resolution=res)
            total+=w*h; plans.append((f,t,w,h))
    if total>100_000_000: raise SystemExit('Variant exceeds 100 million pixel safety limit')
    out.mkdir(parents=True)
    with rasterio.Env(GDAL_CACHEMAX=64*1024*1024):
        for f,t,w,h in plans:
            with rasterio.open(f) as s:
                profile=dict(driver='GTiff',width=w,height=h,count=1,dtype='float32',crs=crs,transform=t,nodata=-9999.,compress='deflate',tiled=True,blockxsize=256,blockysize=256)
                with rasterio.open(out/f.name,'w',**profile) as d:
                    reproject(rasterio.band(s,1),rasterio.band(d,1),src_nodata=s.nodata,dst_nodata=-9999.,resampling=method,num_threads=1,warp_mem_limit=64)
            print(f.name,w,h,flush=True)
    print('Bytes:',sum(f.stat().st_size for f in out.glob('*.tif')))
if __name__=='__main__': main()
