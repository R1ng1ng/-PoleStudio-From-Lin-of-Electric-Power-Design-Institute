"""Build validation chips in the same map units as the newly imported project."""
import json
from pathlib import Path
import numpy as np
from imagery import Raster
from local_tools import rows,save_table
from build_dataset import boxes_in_crop,is_valid_background,save_sample
from settings import CFG


def prepare_validation(db,config,out):
    from fit import review_box
    if CFG['val'] and CFG['truth']:
        path,truth=Path(CFG['val']),Path(CFG['truth'])
        points=[(float(r['E'] if 'E' in r else r['utm_x']),float(r['N'] if 'N' in r else r['utm_y']))
                for r in rows(truth) if r.get('status')!='rejected' and r.get('tile',path.stem) in (path.stem,path.stem.removeprefix('A_'))]
    else:
        for item in config.get('holdouts',[]):
            row=db.one('select data from review where tile=? and version=?',item['tile'],item['version'])
            points=[(p['x'],p['y']) for p in json.loads(row['data']) if not p['rejected']]
            if points:
                path=Path(item['path'])
                break
        else:raise ValueError('需要独立验证数据。请同时选择至少两幅地理独立的完整审核图（留出图需含杆位），或在设置中指定固定验证 TIFF 和参考点 CSV。')
        truth=out/'validation_truth.csv'
        save_table(truth,['tile','E','N'],[dict(tile=path.stem,E=x,N=y) for x,y in points])
    if not points:raise ValueError('固定验证图缺少有效杆位。')
    dest=out/'dataset'
    for group in ('images','labels'):(dest/group/'val').mkdir(parents=True)
    with Raster(path) as raster:
        box=review_box(raster)[2]
        pixels=[dict(zip(('px_x','px_y'),raster.inv*p)) for p in points]
        windows={(int(p['px_x']-512),int(p['px_y']-512)) for p in pixels}
        windows.update((x,y) for x in range(0,raster.w,2048) for y in range(0,raster.h,2048))
        for i,(x,y) in enumerate(sorted(windows)):
            lab=boxes_in_crop(pixels,x,y,1024,box)
            chip=np.asarray(raster.read(x,y,1024,1024,1024,1024,True))
            if lab or is_valid_background(chip):
                save_sample(chip,lab,dest/f'images/val/v{i}.jpg',dest/f'labels/val/v{i}.txt')
    return path,truth
