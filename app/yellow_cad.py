"""Write the project's saved review lines as editable WCS polylines."""
import json
import math
from pathlib import Path

import ezdxf

import cad_io
from imagery import Raster
from settings import write_json
from yellow_lines import projected_vertices


LAYER = 'REVIEW_YELLOW'
APPID = 'POLE_REVIEW_LINE'


def drawing_crs(paths, reference):
    """Find the engineering grid from a placed project TIFF, or use the first project TIFF."""
    by_name = {}
    for image in paths:
        by_name.setdefault(Path(image).name.casefold(), []).append(image)
    matches = []
    if reference is not None:
        for entity in reference.modelspace().query('IMAGE'):
            filename = Path(entity.image_def.dxf.filename)
            candidates = by_name.get(filename.name.casefold(), [])
            if len(candidates) > 1:
                candidates = [p for p in candidates if Path(p).resolve() == filename.resolve()]
                if len(candidates) != 1:
                    raise ValueError(f'参照图中的影像名 {filename.name} 对应多个图幅，无法确定坐标。')
            if candidates:
                matches.append((candidates[0], entity))
    if not matches:
        reference_image = next((p for p in paths if Path(p).is_file()), paths[0])
        with Raster(reference_image) as raster:
            return raster.crs, 0, None

    grids = []
    for path, image in matches:
        with Raster(path) as raster:
            w, h = raster.w, raster.h
            pixels = [(0, 0), (w, 0), (w, h), (0, h)]
            u, v = image.dxf.u_pixel, image.dxf.v_pixel
            iw, ih = image.dxf.image_size.x, image.dxf.image_size.y
            # The referenced raster may be a differently sampled copy of the same footprint.
            placed = [image.dxf.insert + u*x + v*y for x,y in ((0,ih),(iw,ih),(iw,0),(0,0))]
            limit = max(.085, 1.6*max(u.magnitude, v.magnitude))
            grids.append((raster.crs, [raster.geo*xy for xy in pixels], [(p.x,p.y) for p in placed], limit))
    # Projects may contain TIFFs with different projections. The DWG uses one WCS.
    for target in dict.fromkeys(grid[0] for grid in grids):
        errors = [max(math.dist(a,b) for a,b in zip(projected_vertices(corners, source, target), placed))
                  for source,corners,placed,_ in grids]
        if all(error<=grid[3] for error,grid in zip(errors,grids)):
            return target, len(grids), max(errors)
    raise ValueError('工程参照图的影像位置与项目 TIFF 的投影坐标不一致，请检查工程参照图。')


def verify(document, expected, units, base):
    if document.units != units or math.dist(document.header['$INSBASE'], base)>1e-8:
        raise ValueError('黄线 DWG 回读的单位或插入基点不一致。')
    if document.layers.get(LAYER).dxf.color != 2:
        raise ValueError('黄线 DWG 回读图层颜色不正确。')
    found = set()
    maximum = 0.0
    for line in document.modelspace():
        if line.dxftype()!='LWPOLYLINE' or line.dxf.layer!=LAYER or line.dxf.color!=256:
            raise ValueError('黄线 DWG 出现意外的实体、颜色或图层。')
        key = int(line.get_xdata(APPID)[0].value)
        if key in found or key not in expected:
            raise ValueError('黄线 DWG 回读编号不一致。')
        found.add(key)
        actual = list(line.vertices_in_wcs())
        if len(actual)!=len(expected[key]):
            raise ValueError(f'黄线 {key} 的顶点数不一致。')
        maximum = max(maximum, max(math.dist(point,(x,y,0)) for point,(x,y) in zip(actual,expected[key])))
    if found!=expected.keys() or maximum>1e-6:
        raise ValueError('黄线 DWG 回读的线数或绝对坐标不一致。')
    return maximum


def export_lines(db, config, folder, reference):
    target, image_count, corner_error = drawing_crs(config['images'], reference)
    document = ezdxf.new('R2018')
    document.units = reference.units if reference is not None else 6
    base = reference.header['$INSBASE'] if reference is not None else (0,0,0)
    document.header['$INSBASE'] = base
    document.layers.new(LAYER, dxfattribs=dict(color=2, lineweight=30))
    document.appids.new(APPID)
    expected = {}
    xmin = ymin = math.inf
    xmax = ymax = -math.inf
    for key in config['line_ids']:
        # Membership was frozen when the user clicked export, before any later undo or drawing.
        row = db.one('select crs,vertices from yellow_line where project=? and id=?', config['project'], key)
        if row is None:
            raise ValueError(f'找不到导出时选定的黄线 {key}。')
        points = projected_vertices(json.loads(row['vertices']), row['crs'], target)
        if not all(math.isfinite(x) and math.isfinite(y) for x,y in points):
            raise ValueError(f'黄线 {key} 含无效坐标。')
        line = document.modelspace().add_lwpolyline(points, dxfattribs={'layer': LAYER})
        line.set_xdata(APPID, [(1000, str(key))])
        expected[key] = points
        xs,ys = zip(*points)
        xmin,xmax = min(xmin,min(xs)),max(xmax,max(xs))
        ymin,ymax = min(ymin,min(ys)),max(ymax,max(ys))
    document.set_modelspace_vport(height=1.1*max(xmax-xmin,ymax-ymin,1), center=((xmin+xmax)/2,(ymin+ymax)/2))
    work = folder.parent/'dwg_check'
    work.mkdir()
    dxf = work/'yellow_lines.dxf'
    dwg = work/'yellow_lines.dwg'
    document.saveas(dxf)
    cad_io.core(dxf, work, 'encode', '_SAVEAS\n2018\nyellow_lines.dwg\n_QUIT')
    restored = cad_io.decoded(dwg, work)
    maximum = verify(restored, expected, document.units, base)
    report = dict(lines=len(expected), vertices=sum(map(len,expected.values())), max_vertex_error_m=maximum,
                  crs=target.to_string(), insunits=restored.units, insbase=list(base), layer=LAYER,
                  reference_images_checked=image_count, max_reference_corner_difference_m=corner_error)
    write_json(folder.parent/'verification.json', report)
    write_json(folder.parent/'export.json', dict(mode='yellow_lines', project=config['project_name'], config=config, **report))
    folder.mkdir()
    deliverable = dwg.rename(folder/dwg.name)
    print(f"{report['lines']} 条黄线，{report['vertices']} 个顶点，DWG 最大坐标回读误差 {maximum:.9f} 米。\n{deliverable}")
