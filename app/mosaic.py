"""Display project TIFFs in one map. Saved pole coordinates stay in each TIFF's CRS."""
import math
import queue
import threading
from collections import OrderedDict
from contextlib import ExitStack

from imagery import Raster
from affine import Affine
from PIL import Image
from rasterio.enums import ColorInterp, MaskFlags, Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform
from rasterio.windows import Window


BACKGROUND = '#182E49'


class MapTile:
    def __init__(self, key, raster, map_crs, map_transform):
        self.id = key
        self.path = raster.path
        self.w, self.h = raster.w, raster.h
        self.geo, self.inv = raster.geo, raster.inv
        self.crs, self.map_crs = raster.crs, map_crs
        self.map_transform = map_transform  # map pixels at the upper-left pixel edge
        self.map_inverse = ~map_transform
        self.corner = self.geo * Affine.translation(-.5, -.5)
        corners = [(0, 0), (self.w, 0), (self.w, self.h), (0, self.h)]
        # A straight source edge can curve when projected into another CRS.
        samples = 16 if self.crs != map_crs else 1
        self.outline = []
        for (x, y), (end_x, end_y) in zip(corners, corners[1:] + corners[:1]):
            for n in range(samples):
                pixel = (x + (end_x-x)*n/samples, y + (end_y-y)*n/samples)
                self.outline.append(self.to_map(*(self.corner * pixel)))
        xs, ys = zip(*self.outline)
        self.bounds = (min(xs), min(ys), max(xs), max(ys))
        relative = self.map_inverse * self.corner
        self.warped = (self.crs != map_crs or relative.a <= 0 or relative.e <= 0
                       or abs(relative.b)*self.h > 1e-6 or abs(relative.d)*self.w > 1e-6)
        if self.warped:
            l, t, r, b = self.bounds
            self.bounds = (math.floor(l), math.floor(t), math.ceil(r), math.ceil(b))
            cx, cy = self.w/2, self.h/2
            center = self.to_map(*(self.corner * (cx, cy)))
            step = min(math.dist(center, self.to_map(*(self.corner * (cx+dx, cy+dy))))
                       for dx, dy in ((1, 0), (0, 1)))
            l, t, r, b = self.bounds
            self.warp_size = math.ceil((r-l)/step), math.ceil((b-t)/step)

    def to_map(self, east, north):
        if self.crs != self.map_crs:
            xs, ys = transform(self.crs, self.map_crs, [east], [north])
            east, north = xs[0], ys[0]
        return self.map_inverse * (east, north)

    def from_map(self, x, y):
        east, north = self.map_transform * (x, y)
        if self.crs != self.map_crs:
            xs, ys = transform(self.map_crs, self.crs, [east], [north])
            return xs[0], ys[0]
        return east, north

    def contains(self, east, north):
        u, v = self.inv * (east, north)
        return -.5 <= u < self.w-.5 and -.5 <= v < self.h-.5


class ProjectMap:
    def __init__(self, paths, active):
        self.paths = paths
        self.tiles = {}
        self.errors = {}
        with Raster(paths[active]) as first:
            self.transform = first.geo * Affine.translation(-.5, -.5)
            crs = first.crs
            self.tiles[active] = MapTile(active, first, crs, self.transform)
        for key, path in paths.items():
            if key == active:
                continue
            try:
                with Raster(path) as raster:
                    self.tiles[key] = MapTile(key, raster, crs, self.transform)
            except Exception as exc:
                self.errors[key] = str(exc)
        left, top, right, bottom = zip(*(tile.bounds for tile in self.tiles.values()))
        self.bounds = min(left), min(top), max(right), max(bottom)
        # The preview budget is shared across the project. Detailed windows use native pixels.
        self.preview_size = max(128, min(1200, int(math.sqrt(16_000_000/len(self.tiles)))))


def screen_crop(bounds, origin, scale, size, source_size):
    """Corresponding screen rectangle and source pixel-edge box for a visible window."""
    x0, y0, x1, y1 = bounds
    left, top = origin[0] + x0*scale, origin[1] + y0*scale
    right, bottom = origin[0] + x1*scale, origin[1] + y1*scale
    # Use a common rounding convention for the two sides of a shared map edge.
    l = max(0, math.floor(left + .5000001))
    t = max(0, math.floor(top + .5000001))
    r = min(size[0], math.floor(right + .5000001))
    b = min(size[1], math.floor(bottom + .5000001))
    if l >= r or t >= b:
        return None
    w, h = source_size
    sx, sy = w/(right-left), h/(bottom-top)
    box = (max(0., (l-left)*sx), max(0., (t-top)*sy),
           min(float(w), (r-left)*sx), min(float(h), (b-top)*sy))
    return (l, t, r, b), box


def paste_frame(canvas, bounds, image, origin, scale):
    crop = screen_crop(bounds, origin, scale, canvas.size, image.size)
    if crop:
        (l, t, r, b), box = crop
        patch = image.resize((r-l, b-t), Image.Resampling.BILINEAR, box=box)
        canvas.paste(patch, (l, t), patch if patch.mode == 'RGBA' else None)


class DisplaySource:
    """Open only on the reader thread. Native and warped reads share the RGB/palette decoder."""
    def __init__(self, tile):
        with ExitStack() as resources:
            raster = Raster(tile.path)
            src = raster.ds
            resources.callback(src.close)
            if tile.warped:
                l, t, r, b = tile.bounds
                w, h = tile.warp_size
                raster.ds = resources.enter_context(WarpedVRT(
                    src, src_crs=raster.crs, src_transform=tile.corner, crs=tile.map_crs,
                    transform=tile.map_transform * Affine.translation(l, t) * Affine.scale((r-l)/w, (b-t)/h),
                    width=w, height=h,
                    add_alpha=ColorInterp.alpha not in src.colorinterp,
                    resampling=Resampling.nearest if raster.palette is not None else Resampling.bilinear))
            self.raster = raster
            self.size = raster.ds.width, raster.ds.height
            self.mask = any(MaskFlags.all_valid not in flags for flags in raster.ds.mask_flag_enums)
            self.alpha = next((i for i, band in enumerate(raster.ds.colorinterp, 1)
                               if band == ColorInterp.alpha), None)
            self.resources = resources.pop_all()

    def read(self, box, size):
        l, t, r, b = box
        image = self.raster.read(l, t, r-l, b-t, *size)
        if self.alpha or self.mask:
            window = Window(l, t, r-l, b-t)
            if self.alpha:
                mask = self.raster.ds.read(self.alpha, window=window, out_shape=size[::-1],
                                           out_dtype='uint8')
            else:
                mask = self.raster.ds.dataset_mask(window=window, out_shape=size[::-1])
            image.putalpha(Image.fromarray(mask))
        return image


class RasterThread(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.requests = queue.Queue()
        self.results = queue.Queue()
        self.sources = OrderedDict()
        self.previews = {}

    def clear(self):
        for source in self.sources.values():
            source.resources.close()
        self.sources.clear()
        self.previews.clear()

    def source(self, tile):
        if tile.id not in self.sources:
            if len(self.sources) == 4:
                self.sources.popitem(last=False)[1].resources.close()
            self.sources[tile.id] = DisplaySource(tile)
        self.sources.move_to_end(tile.id)
        return self.sources[tile.id]

    def preview(self, layout, tile):
        if tile.id not in self.previews:
            source = self.source(tile)
            w, h = source.size
            ratio = min(1, layout.preview_size/max(w, h))
            image = source.read((0, 0, w, h), (max(1, round(w*ratio)), max(1, round(h*ratio))))
            self.previews[tile.id] = image
            self.results.put((layout, None, tile.id, image, {}))
        return self.previews[tile.id]

    def render(self, layout, seq, order, origin, scale, size):
        canvas = Image.new('RGB', size, BACKGROUND)
        errors = {}
        for key in order:
            if not self.requests.empty():
                return
            tile = layout.tiles[key]
            crop = screen_crop(tile.bounds, origin, scale, size, (1, 1))
            if crop is None:
                continue
            try:
                thumb = self.preview(layout, tile)
                l, t, r, b = tile.bounds
                if (r-l)*scale <= thumb.width and (b-t)*scale <= thumb.height:
                    paste_frame(canvas, tile.bounds, thumb, origin, scale)
                    continue
                source = self.source(tile)
                (l, t, r, b), box = screen_crop(tile.bounds, origin, scale, size, source.size)
                patch = source.read(box, (r-l, b-t))
                canvas.paste(patch, (l, t), patch if patch.mode == 'RGBA' else None)
            except Exception as exc:
                errors[key] = str(exc)
        bounds = (-origin[0]/scale, -origin[1]/scale,
                  (size[0]-origin[0])/scale, (size[1]-origin[1])/scale)
        self.results.put((layout, seq, bounds, canvas, errors))
        # Prepare low-resolution neighbours during idle time for a continuous pan across a seam.
        w, h = size
        for tile in layout.tiles.values():
            if not self.requests.empty():
                return
            if tile.id not in self.previews and screen_crop(
                    tile.bounds, (origin[0]+w, origin[1]+h), scale, (3*w, 3*h), (1, 1)):
                try:
                    self.preview(layout, tile)
                except Exception:
                    # Visible reads report file errors to the user.
                    pass

    def run(self):
        previous = None
        try:
            while True:
                req = self.requests.get()
                while not self.requests.empty():
                    req = self.requests.get()
                if req is None:
                    return
                layout, seq = req[:2]
                if layout is not previous:
                    self.clear()
                    previous = layout
                try:
                    self.render(*req)
                except Exception as exc:
                    self.results.put((layout, seq, None, None, {None: str(exc)}))
        finally:
            self.clear()
