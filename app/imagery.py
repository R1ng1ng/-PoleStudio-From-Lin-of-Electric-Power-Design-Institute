from settings import APP
import math
import numpy as np
import rasterio
from rasterio.enums import Resampling, ColorInterp
from rasterio.windows import Window
from affine import Affine
from PIL import Image
from pathlib import Path

def area_of(path):
    with Raster(path) as raster:
        return raster.crs,raster.footprint()

def overlaps(a,b):
    from shapely.geometry import shape
    from rasterio.warp import transform_geom
    ac,ap=a;bc,bp=b
    if ac!=bc:bp=shape(transform_geom(bc,ac,bp.__geo_interface__))
    return ap.intersection(bp).area>.01

class Raster:
    """Map integer pixel centres to WCS; read only the requested window."""
    def __init__(self, path):
        self.path = Path(path)
        self.ds = rasterio.open(path)
        self.w, self.h = self.ds.width, self.ds.height
        self.crs = self.ds.crs
        prj = self.path.with_suffix('.prj')
        if self.crs is None and prj.exists():
            self.crs = rasterio.crs.CRS.from_wkt(prj.read_text())
        if not self.crs or not self.crs.is_projected or abs(self.crs.linear_units_factor[1]-1) > 1e-7:
            self.ds.close()
            raise ValueError('需要以米为单位的投影坐标系，请检查 GeoTIFF 或同名 PRJ。')
        geo = self.ds.transform * Affine.translation(.5, .5)
        tfw = self.path.with_suffix('.tfw')
        if tfw.exists():
            a,d,b,e,c,f = map(float, tfw.read_text().split())
            side = Affine(a,b,c,d,e,f)
            if self.ds.transform != Affine.identity():
                for xy in [(0,0),(self.w-1,self.h-1),(0,self.h-1)]:
                    if math.dist(side*xy,geo*xy) > .06:
                        self.ds.close()
                        raise ValueError('TIFF 与 TFW 的空间位置不一致。')
            geo = side
        elif self.ds.transform == Affine.identity():
            self.ds.close()
            raise ValueError('缺少地理变换信息。')
        self.geo = geo
        self.inv = ~geo
        self.palette = None
        if self.ds.colorinterp[0] == ColorInterp.palette:
            colors=self.ds.colormap(1)
            self.palette=np.zeros((max(colors)+1,3),np.uint8)
            for i,c in colors.items():
                self.palette[i]=c[:3]
    def __enter__(self): return self
    def __exit__(self,*exc): self.ds.close()
    def contains(self,x,y):
        u,v=self.inv*(x,y)
        return -.5<=u<self.w-.5 and -.5<=v<self.h-.5
    def footprint(self):
        from shapely.geometry import Polygon
        return Polygon([self.geo*p for p in [(-.5,-.5),(self.w-.5,-.5),(self.w-.5,self.h-.5),(-.5,self.h-.5)]])
    def read(self, left,top,width,height,ow,oh, boundless=False):
        bands=[1,2,3] if self.ds.count>=3 else [1]
        arr=self.ds.read(bands,window=Window(left,top,width,height),out_shape=(len(bands),oh,ow),
                         boundless=boundless, resampling=Resampling.nearest if self.palette is not None else Resampling.bilinear)
        if self.palette is not None:
            rgb=self.palette[arr[0]]
        elif len(bands)==3:
            rgb=arr.transpose(1,2,0)
        else:
            rgb=np.repeat(arr[0,:,:,None],3,axis=2)
        if rgb.dtype!=np.uint8:
            rgb=np.clip(rgb.astype(float)*255/max(1,np.iinfo(rgb.dtype).max),0,255).astype(np.uint8) if np.issubdtype(rgb.dtype,np.integer) else np.uint8(np.clip(rgb,0,1)*255)
        return Image.fromarray(rgb)

