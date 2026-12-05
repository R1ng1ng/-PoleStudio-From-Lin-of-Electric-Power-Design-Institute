"""Paired baseline transfer trial with one frozen local dataset and a precision gate."""
import hashlib
import json
import os
import time
from pathlib import Path

import yaml
from catalog import pack
from chip_storage import link_copy
from fit import training_options
from holdouts import evaluate_pool
from imagery import area_of, overlaps
from jobs import jobdir
from local_tools import evaluate, predict, save_table
from settings import CFG, ROOT, load, write_json

KIND='基线学习率对照'
ARMS=(('对照组',.00015),('保守组',.00005))
THRESHOLDS=tuple(i/100 for i in range(12,96))


def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def freeze_data(c,root):
    source=jobdir(c['dataset_job'])
    manifest=load(source/'dataset_manifest.json')
    src=source/'dataset'
    dest=root/'dataset'
    files=[Path(s) for s in (src/'train.txt').read_text(encoding='utf8').splitlines()]
    areas={Path(r['tif']) for r in manifest['reviews']}
    held=[area_of(p) for p in [*[h['path'] for h in c['holdouts']],manifest['validation'],manifest.get('test')] if p]
    for path in areas:
        footprint=area_of(path)
        if any(overlaps(footprint,h) for h in held):raise ValueError(f'训练范围与留出区域重叠：{path}')
    if len(files)!=len(set(files)) or len(files)!=manifest['fresh']+manifest['historical']:
        raise ValueError('冻结清单数量不一致')
    train=[]
    for split,items in [('train',files),('val',sorted((src/'images/val').glob('*')))]:
        for group in ('images','labels'):(dest/group/split).mkdir(parents=True,exist_ok=True)
        for image in items:
            if image.parent!=src/'images'/split:raise ValueError(f'清单路径不符：{image}')
            label=src/'labels'/split/(image.stem+'.txt')
            for old in (image,label):
                new=dest/old.relative_to(src)
                if not new.exists():link_copy(old,new)
                elif not os.path.samefile(old,new) and sha(old)!=sha(new):raise ValueError(f'冻结切片冲突：{new}')
            if split=='train':train.append((dest/image.relative_to(src)).as_posix())
    listing=dest/'train.txt'
    listing.write_text('\n'.join(train)+'\n',encoding='utf8')
    spec=dest/'data.yaml'
    spec.write_text(yaml.safe_dump(dict(path=dest.as_posix(),train=listing.as_posix(),val='images/val',nc=1,names={0:'pole'}),allow_unicode=True),encoding='utf8')
    write_json(root/'dataset_manifest.json',dict(source=str(source/'dataset_manifest.json'),source_sha256=sha(source/'dataset_manifest.json'),
        train_list_sha256=sha(listing),reviews=manifest['reviews'],holdouts=c['holdouts'],train=len(train),
        validation=manifest['validation'],validation_truth=manifest['validation_truth'],parameters=c))
    return spec


def fit_arm(c,arm,lr,spec,root,active):
    import torch
    from ultralytics import YOLO
    arm.mkdir(exist_ok=True)
    record=arm/'trained.json'
    if record.exists():return Path(load(record)['best'])
    last=arm/'finetune/weights/last.pt'
    best=last.with_name('best.pt')
    model=YOLO(str(last if last.exists() else c['weights']))
    options=training_options(spec,arm,6)
    options.update(lr0=lr,seed=42,deterministic=True,exist_ok=True)
    if last.exists():
        if model.ckpt.get('epoch',-1)<0:
            if not best.is_file():raise ValueError('缺少最佳权重')
            write_json(record,dict(best=str(best),lr0=lr))
            return best
        options=dict(resume=True,device=0)
    def saved(trainer):
        losses=trainer.tloss
        loss=sum(float(v) for v in losses.values()) if isinstance(losses,dict) else float(losses.sum())
        write_json(active/'progress.json',dict(arm=arm.name,epoch=trainer.epoch+1,total=trainer.epochs,
            loss=loss,checkpoint=str(trainer.last),gpu=torch.cuda.get_device_name(0)))
        if (active/'stop.request').exists() and trainer.epoch+1<trainer.epochs:
            raise InterruptedError('已保存当前组的检查点')
    model.add_callback('on_model_save',saved)
    print(f'{arm.name}　学习率 {lr}　GPU {torch.cuda.get_device_name(0)}',flush=True)
    model.train(**options)
    best=Path(model.trainer.best)
    if not best.is_file():raise FileNotFoundError(best)
    write_json(record,dict(best=str(best),lr0=lr))
    del model
    torch.cuda.empty_cache()
    return best


def run(db,c,active):
    from ultralytics import settings
    from imagery import Raster
    from selection import evidence
    settings.update({k:False for k in ('hub','wandb','comet','clearml','mlflow','neptune','dvc','raytune') if k in settings})
    root=jobdir(c.get('trial_origin',active.name))
    if sha(Path(c['weights']))!=c['weights_sha256']:raise ValueError('起始权重校验失败')
    spec=freeze_data(c,root)
    manifest=load(root/'dataset_manifest.json')
    candidates=[('项目基线',Path(c['weights']))]
    for name,lr in ARMS:
        if (active/'stop.request').exists():raise InterruptedError('已在组间停止')
        arm=root/name
        best=fit_arm(c,arm,lr,spec,root,active)
        candidates.append((name,best))
        fixed=arm/'固定验证';fixed.mkdir(exist_ok=True)
        val=Path(manifest['validation']);truth=Path(manifest['validation_truth'])
        if not (arm/'summary.json').exists():
            with Raster(val) as raster:g=raster.geo
            start=time.monotonic()
            predict(val,best,fixed,(g.a,g.d,g.b,g.e,g.c,g.f))
            results=evaluate(fixed/'predictions.csv',truth,fixed,val.stem,(.15,.5))
            m=dict(results['0.15'],validation=str(val),seconds=time.monotonic()-start,
                   training_selection=evidence(results,best,val,truth))
            write_json(arm/'summary.json',dict(best=str(best),metrics=m,data=str(root/'dataset_manifest.json'),fixed_validation=str(val)))
        with db.db:
            db.db.execute('insert or replace into model values(?,?,?,?,?)',(str(best),f'基线对照 {lr} {root.name}',
                pack(load(arm/'summary.json')['metrics']),str(arm/'summary.json'),time.time()))
    table=[]
    for name,weights in candidates:
        dest=root/'留出验证'/name
        counts=evaluate_pool(db,str(weights),c['holdouts'],dest,THRESHOLDS,cached=True)
        for t in THRESHOLDS:
            m=counts[str(t)]
            if m['references']!=159:raise ValueError('冻结验证集参考杆数量已改变')
            table.append(dict(name=name,weights=str(weights),threshold=t,**m,qualified=m['tp']>=97 and m['fp']<=5))
    base=next(r for r in table if r['name']=='项目基线' and r['threshold']==.15)
    if (base['tp'],base['fp'])!=(97,3):raise ValueError('基线未复现，请核查验证版本')
    winner=min((r for r in table if r['qualified']),key=lambda r:(-r['tp'],r['fp'],r['name']!='项目基线',abs(r['threshold']-.15)))
    save_table(root/'两组与基线对比.csv',list(table[0]),table)
    write_json(root/'summary.json',dict(baseline=base,recommended=winner,holdouts=c['holdouts'],
        min_tp=97,max_fp=5,thresholds=THRESHOLDS,results=table))
    print(f"推荐 {winner['name']}　阈值 {winner['threshold']}　圈对 {winner['tp']}　圈错 {winner['fp']}　漏掉 {winner['fn']}",flush=True)
