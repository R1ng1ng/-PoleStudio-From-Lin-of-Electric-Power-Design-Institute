"""Build a versioned list around the frozen historical chips and reviewed point labels."""
import hashlib
import json
import math
import random
import time
from pathlib import Path
from shapely.geometry import Polygon
import numpy as np
import yaml
from settings import CFG,ROOT,HOME_DIR,load,write_json
from imagery import Raster,area_of,overlaps
from catalog import pack
from local_tools import predict,evaluate,rows
from build_dataset import boxes_in_crop,save_sample,is_valid_background
from chip_storage import tile_cache, publish_sample, link_copy, copy_fixed

OFFICIAL_TRANSFER = 'official_yolov8l_transfer'

def digest(data):
    return hashlib.sha256(data.encode('utf8')).hexdigest()

def review_box(raster):
    """Label width in native pixels. Keep the historical 4 cm configuration exact."""
    geo=raster.geo
    xres=math.hypot(geo.a,geo.d)
    yres=math.hypot(geo.b,geo.e)
    if abs(xres-.04)<=.001 and abs(yres-.04)<=.001:
        size=144
    elif abs(xres-.05)<=.001 and math.isclose(xres,yres,rel_tol=1e-6):
        size=5.76/xres
    else:
        raise ValueError(f'{raster.path.name} 的像素尺寸为 {xres*100:.3f} × {yres*100:.3f} 厘米；'
                         '当前训练配置支持约 4 厘米像素或约 5 厘米的正方形像素。')
    return xres,yres,size

def build(db,c,out):
    rng=random.Random(42)
    selected={}
    held=[]
    from holdouts import members
    held.extend(area_of(r['path']) for r in members(db))
    for path in (CFG['val'],CFG.get('test')):
        if path: held.append(area_of(path))
    selected_areas=[]
    training_overlaps=[]
    all_reviews_transfer=c.get('profile')==OFFICIAL_TRANSFER
    requested={item['tile'] for item in c['reviews']}
    inputs=list(c['reviews'])
    replay=set()
    # Carry forward only reviews used by successful, non-smoke application runs.
    for run in db.query("select id from job where state='完成' and kind in ('训练','恢复') order by created"):
        report=HOME_DIR/'任务'/run['id']/'summary.json'
        if not report.is_file():continue
        manifest=Path(load(report)['data'])
        previous=load(manifest)
        if not previous['parameters'].get('smoke'):
            replay.update(r['tile'] for r in previous['reviews'])
    stale=set()
    for tile in db.query('select id,path,state,version from tile order by id'):
        if tile['version']>1 or (tile['version'] and tile['state']=='复核中'):
            stale.add(Path(tile['path']).resolve())
        if tile['id'] in replay-requested and tile['state'] in ('已完成审核','已纳入训练'):
            inputs.append(dict(tile=tile['id'],version=tile['version']))
    pictures=out/'dataset/images/train'
    labels=out/'dataset/labels/train'
    pictures.mkdir(parents=True);labels.mkdir(parents=True)
    fresh=[];records=[]
    cache_root=HOME_DIR/'切片缓存'
    hits=misses=0
    from shutil import disk_usage
    if disk_usage(out).free<2*1024**3:raise ValueError('训练磁盘可用空间少于 2 GB')
    for item in inputs:
        row=db.image(item['tile'])
        review=db.one('select * from review where tile=? and version=?',row['id'],item['version'])
        if not review or row['state'] not in ('已完成审核','已纳入训练') or row['version']!=item['version']:
            raise ValueError('审核状态已更新，请重新选择图幅。')
        path=Path(row['path']).resolve()
        if path in selected:raise ValueError('重复图幅')
        area=area_of(path)
        if any(overlaps(area,g) for g in held):raise ValueError(f'训练范围与保留区域重叠：{path.name}')
        excluded_areas=[]
        skipped_overlap=0
        for other,g in zip(selected,selected_areas):
            if overlaps(area,g):
                if not all_reviews_transfer:
                    if item['tile'] in requested:
                        raise ValueError(f'本批选中的图幅地理重叠：{other} 与 {path}。请核对跨图标注。')
                    # Selected reviews are processed first. Replay only contributes
                    # windows outside the footprints already represented in this run.
                    excluded_areas.append(g)
                training_overlaps.append([str(other),str(path)])
        selected[path]=row['id'];selected_areas.append(area)
        pts=json.loads(review['data'])
        first=len(fresh)
        with Raster(path) as r:
            xres,yres,box_px=review_box(r)
            cache=tile_cache(cache_root,r,digest(review['data']),box_px)
            margin=box_px/2
            pos=[];neg=[]
            for p in pts:
                x,y=r.inv*(p['x'],p['y'])
                if p['rejected']:
                    if not p['added']:neg.append((x,y))
                else:pos.append({'px_x':x,'px_y':y})
            windows=[]
            for q in pos:
                x,y=q.values()
                windows.extend([(x-512,y-512,False),(x-512+rng.randint(-180,180),y-512+rng.randint(-180,180),False)])
            windows.extend((x-512,y-512,True) for x,y in neg)
            if not pos and not neg:
                windows.extend((x,y,True) for y in range(0,r.h,2048) for x in range(0,r.w,2048))
            used=set()
            for x,y,background in windows:
                x,y=int(x),int(y)
                if (x,y) in used:continue
                used.add((x,y))
                if excluded_areas:
                    left,top=max(0,x)-.5,max(0,y)-.5
                    right,bottom=min(r.w,x+1024)-.5,min(r.h,y+1024)-.5
                    if left>=right or top>=bottom:continue
                    footprint=Polygon([r.geo*corner for corner in
                                       ((left,top),(right,top),(right,bottom),(left,bottom))])
                    if any(overlaps((r.crs,footprint),g) for g in excluded_areas):
                        skipped_overlap+=1
                        continue
                lab=boxes_in_crop(pos,x,y,1024,box_px)
                if not lab and (not background or any(x-margin<=q['px_x']<=x+1024+margin and y-margin<=q['px_y']<=y+1024+margin for q in pos)):continue
                stem=f"t{row['id']}_v{row['version']}_{x}_{y}"
                image=pictures/(stem+'.jpg')
                if (cache/image.name).is_file() and (cache/(stem+'.txt')).is_file():
                    hits+=1
                else:
                    patch=np.asarray(r.read(x,y,1024,1024,1024,1024,True))
                    if not lab and (not is_valid_background(patch) or np.all(patch==255)):continue
                    publish_sample(cache,stem,patch,lab,save_sample)
                    misses+=1
                fresh.append(image)
        if row['id'] not in requested and len(fresh)-first>80:
            fresh[first:]=rng.sample(fresh[first:],80)
        for image in fresh[first:]:
            label=image.with_suffix('.txt').name
            link_copy(cache/image.name,image)
            link_copy(cache/label,labels/label)
        print(f'准备图幅 {len(records)+1}/{len(inputs)}  {path.stem}  累计复用 {hits}，新制 {misses}',flush=True)
        records.append(dict(tile=row['id'],tif=str(path),version=item['version'],sha256=digest(review['data']),poles=pts,
                            pixel_size_m=[xres,yres],box_px=box_px,skipped_overlap_windows=skipped_overlap,
                            role='selected' if row['id'] in requested else 'historical_review'))
    historical=[]
    if c.get('smoke'):
        rng.shuffle(fresh);rng.shuffle(historical)
        fresh=fresh[:8];historical=historical[:8]
    if not fresh:raise ValueError('还没有可用的审核训练切片。请先选择完整审核的图幅。')
    items=fresh+historical
    rng.shuffle(items)
    listing=out/'dataset/train.txt'
    listing.write_text('\n'.join(p.as_posix() for p in items)+'\n',encoding='utf8')
    # Use a new validation list and local links so Ultralytics never writes caches into history.
    from new_validation import prepare_validation
    val,truth=prepare_validation(db,c,out)
    spec=out/'dataset/data.yaml'
    spec.write_text(yaml.safe_dump(dict(path=(out/'dataset').as_posix(),train=listing.as_posix(),val='images/val',nc=1,names={0:'pole'}),allow_unicode=True),encoding='utf8')
    write_json(out/'dataset_manifest.json',dict(reviews=records,holdouts=c.get('holdouts',[]),history=None,historical=len(historical),
               fresh=len(fresh),images=[str(p) for p in items],weights=c['weights'],parameters=c,validation=str(val),
               validation_truth=str(truth),test=CFG.get('test'),review_training_overlaps=training_overlaps))
    return spec

def training_options(spec,out,epochs,smoke=False):
    return dict(data=str(spec),project=str(out),name='finetune',device=0,imgsz=1024,batch=2,nbs=32,
            workers=0 if smoke else 2,amp=True,freeze=10,epochs=epochs,patience=3,optimizer='AdamW',
            lr0=.00015,lrf=.12,warmup_epochs=1,cos_lr=True,weight_decay=.0005,hsv_h=.015,hsv_s=.5,hsv_v=.35,
            degrees=10,translate=.1,scale=.25,fliplr=.5,flipud=.5,mosaic=.25,close_mosaic=0,single_cls=True,
            plots=True,save=True,save_period=1)

def train(db,c,out):
    import torch
    from ultralytics import YOLO,settings
    from jobs import jobdir,checkpoint
    if not torch.cuda.is_available():raise RuntimeError('未检测到 PyTorch CUDA')
    settings.update({k:False for k in ('hub','wandb','comet','clearml','mlflow','neptune','dvc','raytune') if k in settings})
    if 'resume' in c:
        origin=jobdir(c['resume'])
        config=load(origin/'dataset_manifest.json')['parameters']
        model=YOLO(checkpoint(c['resume'],c.get('attempt')))
        if not model.ckpt or model.ckpt.get('optimizer') is None or model.ckpt.get('epoch',-1)<0:
            raise ValueError('检查点不含完整优化器状态，无法原样恢复')
        options=dict(resume=True,device=0)
    else:
        origin=out;config=c
        if 'frozen_control' in c:
            from shutil import copytree,ignore_patterns,copy2
            control=jobdir(c['frozen_control'])
            manifest=load(control/'dataset_manifest.json')
            if manifest['weights']!=c['weights'] or manifest['parameters']['epochs']!=c['epochs']:
                raise ValueError('对照的起点和计划轮数必须与原任务相同。')
            source=control/'dataset'
            dataset=out/'dataset'
            def frozen_copy(src,dst):
                parts=Path(src).relative_to(source).parts
                if len(parts)==3 and parts[0] in ('images','labels') and parts[1] in ('train','val','test'):
                    return link_copy(src,dst)
                return copy2(src,dst)
            copytree(source,dataset,ignore=ignore_patterns('*.cache'),copy_function=frozen_copy)
            listing=dataset/'train.txt'
            paths=[dataset/Path(p).relative_to(source) for p in listing.read_text(encoding='utf8').splitlines()]
            if not paths or not all(p.is_file() for p in paths):raise ValueError('对照训练切片不完整')
            listing.write_text('\n'.join(p.as_posix() for p in paths)+'\n',encoding='utf8')
            spec=dataset/'data.yaml'
            data=yaml.safe_load(spec.read_text(encoding='utf8'))
            data.update(path=dataset.as_posix(),train=listing.as_posix())
            spec.write_text(yaml.safe_dump(data,allow_unicode=True),encoding='utf8')
            write_json(out/'dataset_manifest.json',dict(manifest,parameters=c))
        else:
            spec=build(db,c,out)
        model=YOLO(c['weights'])
        options=training_options(spec,out,c['epochs'],c.get('smoke',False))
        if 'frozen_control' in c:options['warmup_bias_lr']=c['warmup_bias_lr']
        if c.get('profile')==OFFICIAL_TRANSFER:
            options.update(freeze=0,patience=8)
    def saved(trainer):
        losses=trainer.tloss
        loss=sum(float(v) for v in losses.values()) if isinstance(losses,dict) else float(losses.sum())
        write_json(out/'progress.json',dict(epoch=trainer.epoch+1,total=trainer.epochs,loss=loss,
                    metrics={k:float(v) for k,v in trainer.metrics.items()},checkpoint=str(trainer.last),gpu=torch.cuda.get_device_name(0)))
        if (out/'stop.request').exists() and trainer.epoch+1<trainer.epochs:
            raise InterruptedError('已在本轮检查点保存后停止')
    model.add_callback('on_model_save',saved)
    print('GPU',torch.cuda.get_device_name(0),flush=True)
    model.train(**options)
    best=Path(model.trainer.best)
    del model
    torch.cuda.empty_cache()
    folder=out/'固定验证';folder.mkdir()
    manifest=load(origin/'dataset_manifest.json')
    val=Path(manifest['validation'])
    start=time.monotonic()
    with Raster(val) as raster:
        t=raster.geo
    predict(val,best,folder,(t.a,t.d,t.b,t.e,t.c,t.f))
    seconds=time.monotonic()-start
    from selection import evidence
    truth=Path(manifest.get('validation_truth',CFG['truth']))
    results=evaluate(folder/'predictions.csv',truth,folder,val.stem,(.15,.5))
    metrics=results['0.15']
    metrics['training_selection']=evidence(results,best,val,truth)
    metrics['seconds']=seconds
    metrics['validation']=str(val)
    write_json(out/'summary.json',dict(best=str(best),metrics=metrics,data=str(origin/'dataset_manifest.json'),fixed_validation=str(val),threshold=.15,tolerance_m=2))
    with db.db:
        prefix='YOLOv8l 官方权重迁移 ' if config.get('profile')==OFFICIAL_TRANSFER else '联合微调 '
        db.db.execute('insert or replace into model values(?,?,?,?,?)',(str(best),('冒烟测试 ' if config.get('smoke') else prefix)+out.name,pack(metrics),str(out/'summary.json'),time.time()))
        if not config.get('smoke') and 'frozen_control' not in config:
            for item in config['reviews']:
                db.db.execute("update tile set state='已纳入训练' where id=? and version=? and state='已完成审核'",(item['tile'],item['version']))

