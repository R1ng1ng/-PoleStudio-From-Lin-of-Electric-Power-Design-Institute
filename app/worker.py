import sys
import time
import json
import math
import traceback
from pathlib import Path
from settings import CFG, HOME_DIR, load, write_json
from catalog import Catalog, from_csv, apply_feedback, pack, pole
from jobs import jobdir
from imagery import Raster
from local_tools import rows, save_table, predict
import cad_io

def transform(r):
    t=r.geo
    return t.a,t.d,t.b,t.e,t.c,t.f

def before_prediction(row):
    """Manual points made before the first AI pass, including older unsourced UI drafts."""
    points=json.loads(row['points'])
    return [p for p in points if p['added'] and (p.get('source',{}).get('before_prediction') or
            (not row['model'] and p['id'].startswith('H-')))]

def check_prediction_stamp(row,stamp):
    if row['stamp']==stamp:return
    # A first pass may safely pick up new manual edits made while inference was queued.
    if (not row['model'] and row['version']==0 and row['state']=='复核中'
            and len(before_prediction(row))==len(json.loads(row['points']))):
        return
    raise ValueError('图幅已更新，请重新启动识别。已保存的修改保留在原图幅。')

def merge_manual_points(row,candidates,job):
    manual=before_prediction(row)
    if not manual:return candidates
    from infer_and_export_cad import match_predictions
    remaining=[dict(utm_x=p['x'],utm_y=p['y'],point=p) for p in candidates]
    for p in manual:
        p.setdefault('source',{})['before_prediction']=True
        p['source'].pop('matched_candidate',None)
    # Where a user removed one manual point and placed a replacement nearby,
    # the retained point has first claim on the new candidate.
    for rejected in (False,True):
        targets=[dict(utm_x=p['x'],utm_y=p['y'],point=p) for p in manual if p['rejected']==rejected]
        pairs,remaining,_=match_predictions(remaining,targets,max_dist_m=2)
        for hit,target,distance in pairs:
            target['point']['source']['matched_candidate']=dict(job=job,distance_m=distance,point=hit['point'])
    return [hit['point'] for hit in remaining]+manual

def prediction(db,c,out):
    floor=float(c['threshold'])
    if not .12<=floor<=1: raise ValueError('置信度范围 0.12 至 1')
    models=c['models']
    for n,item in enumerate(c['images']):
        row=db.image(item['id'])
        check_prediction_stamp(row,item['stamp'])
        tif=Path(row['path'])
        folder=out/str(row['id'])
        folder.mkdir()
        raw=[]
        started=time.monotonic()
        with Raster(tif) as raster: affine=transform(raster)
        for i,path in enumerate(models):
            sub=folder/str(i);sub.mkdir()
            print(f'图幅 {n+1}/{len(c["images"])}　{tif.name}　模型 {i+1}/{len(models)}',flush=True)
            raw.append([r for r in predict(tif,Path(path),sub,affine) if r['score']>=floor])
        if len(models)==2:
            from infer_and_export_cad import match_predictions
            pairs,first,second=match_predictions(*raw,max_dist_m=2)
            candidates=[(a,{'models':models,'scores':[a['score'],b['score']]}) for a,b,_ in pairs]
            candidates.extend((r,{'models':[m],'scores':[r['score']]}) for m,grp in zip(models,[first,second]) for r in grp)
        else:
            candidates=[(r,{'models':models,'scores':[r['score']]}) for r in raw[0]]
        points=[]
        for idx,(r,source) in enumerate(sorted(candidates,key=lambda x:-x[0]['score']),1):
            points.append(pole(f'{tif.stem}-Y{idx:03}',r['utm_x'],r['utm_y'],r['score'],source['models'][0],source=source))
        write_json(folder/'候选.json',points)
        row=db.image(item['id'])
        check_prediction_stamp(row,item['stamp'])
        draft=merge_manual_points(row,points,out.name)
        state='复核中' if any(p['added'] for p in draft) else '已识别'
        db.update(row['id'],row['stamp'],draft,state,pack(models))
        print(f'{len(points)} 个候选，推理用时 {time.monotonic()-started:.1f} 秒',flush=True)

def template_for(c,out):
    path=Path(c['template'])
    if not path.is_file(): raise ValueError('请选择含同图幅影像参照的原工程 DWG 或 DXF。')
    if path.suffix.lower()=='.dwg':
        sub=out/'template';sub.mkdir()
        cad_io.decoded(path,sub)
        return sub/'readback.dxf'
    return path

def export_points(db,c,out):
    t=db.image(c['tile'])
    if t['stamp']!=c['stamp']:raise ValueError('图幅在任务启动后发生修改')
    tif=Path(t['path'])
    points=json.loads(t['points'])
    final=t['state'] in ('已完成审核','已纳入训练')
    if not final and t['state']!='已识别': raise ValueError('请先完成本图幅审核，再导出正式成果。')
    byid={p['id']:p for p in points if not p['rejected']}
    data=[dict(id=p['id'],utm_x=p['x'],utm_y=p['y'],score=p['score'] if p['score'] is not None else 0) for p in byid.values()]
    target=out/'CAD'
    with Raster(tif) as r: affine=transform(r)
    cad_io.export(tif,data,target,minimum=0,high=.5,template=template_for(c,out),
        mark_lineweight=int(c['lineweight']),radius=float(c['radius']),show_ids=c['ids'],attach=c['attach'],
        final_layer=c['layer'] if final else None,color=int(c['color']),affine=affine)
    columns=['id','E_m','N_m','score','circle_handle','layer','model','source','original_E','original_N','status','review_version']
    from catalog import status
    records=rows(target/'candidates.csv')
    for rec in records:
        p=byid[rec['id']]
        rec.update(score=p['score'],model=p['model'],source=pack(p['source']),original_E=p['ox'],original_N=p['oy'],
                   status=status(p) if final else '待复核',review_version=t['version'] if final else '')
    save_table(target/'candidates.csv',columns,records)
    write_json(target/'export.json',dict(image=str(tif),tile=t['id'],stamp=t['stamp'],mode='final' if final else 'candidates',config=c))
    print(target/'review.dwg')

def import_cad(db,c,out):
    import ezdxf
    from review_entities import changes
    t=db.image(c['tile'])
    tif=Path(t['path'])
    if Path(c['dwg']).suffix.lower()=='.dwg':
        doc=cad_io.decoded(Path(c['dwg']),out)
    else: doc=ezdxf.readfile(c['dwg'])
    orig=ezdxf.readfile(template_for(c,out))
    ref,=[e for e in orig.modelspace().query('IMAGE') if Path(e.image_def.dxf.filename).name.lower()==tif.name.lower()]
    im=list(doc.modelspace().query('IMAGE'))
    meta=Path(c['csv']).with_name('export.json')
    ticket=load(meta) if meta.is_file() else {}
    same=Path(ticket.get('image','')).resolve()==tif.resolve() and ticket.get('tile')==t['id']
    if im:
        if len(im)!=1 or Path(im[0].image_def.dxf.filename).name.lower()!=tif.name.lower():raise ValueError('复核底图与所选图幅不匹配。')
    elif not same or ticket['config']['attach']:raise ValueError('无底图复核图需要同一次无底图导出的 CSV 和 export.json')
    if doc.units!=orig.units or doc.header['$INSBASE']!=orig.header['$INSBASE'] or (im and max(a.distance(b) for a,b in zip(ref.boundary_path_wcs(),im[0].boundary_path_wcs()))>1e-6):
        raise ValueError('复核图单位、基点或影像位置与原工程不一致。')
    base=rows(c['csv'])
    if same and ticket.get('mode')=='final':
        old={p['id']:p for p in json.loads(t['points'])}
        if set(r['id'] for r in base)!={k for k,p in old.items() if not p['rejected']}:
            raise ValueError('正式出图版本与工作稿内容不一致')
        for rec in base:
            p=old[rec['id']]
            if math.dist((p['x'],p['y']),(float(rec['E_m']),float(rec['N_m'])))>.001:
                raise ValueError('正式出图坐标与当前版本不一致')
        events=changes(doc,base)
        for e in events:
            if e['status']=='added':
                key=e['id']
                if key in old:key+='-CAD'
                old[key]=pole(key,e['E'],e['N'],added=True,handle=e['handle'])
            else:
                old[e['id']].update(x=e['E'],y=e['N'],rejected=e['status']=='rejected')
        with Raster(tif) as raster:
            if not all(raster.contains(p['x'],p['y']) for p in old.values()):raise ValueError('杆位超出图幅')
        write_json(out/'preview.json',list(old.values()))
        return
    if any(not r['id'].startswith(tif.stem+'-') for r in base):raise ValueError('候选表与图幅编号不一致')
    if len(base)!=len({r['id'] for r in base}):raise ValueError('候选编号重复')
    known={p['id']:p for p in json.loads(t['points']) if not p['added']}
    for row in base:
        p=known.get(row['id'])
        if p and math.dist((p['ox'],p['oy']),(float(row['E_m']),float(row['N_m'])))>.001:
            raise ValueError('候选表与当前图幅的识别批次不符')
    if known and set(known)!={r['id'] for r in base}:raise ValueError('候选表编号与当前识别批次不符')
    events=changes(doc,base)
    orig_points=from_csv(c['csv'],t['model'] or str(c['csv']))
    for p in orig_points:
        if p['id'] in known: p.update(model=known[p['id']]['model'],source=known[p['id']]['source'])
    result=apply_feedback(orig_points,events)
    with Raster(tif) as r:
        if not all(r.contains(p['x'],p['y']) for p in result):raise ValueError('发现超出图幅范围的杆位')
    write_json(out/'preview.json',result)

def main():
    key=sys.argv[1];db=Catalog();out=jobdir(key)
    job=db.one('select * from job where id=?',key)
    c=json.loads(job['config'])
    try:
        with db.db: db.db.execute("update job set state='运行中' where id=?",(key,))
        cad_io.CORE=Path(CFG['core'])
        if job['kind'] in ('导出','导出黄线','CAD导入') and not cad_io.CORE.is_file():
            raise FileNotFoundError('未找到 AutoCAD 核心控制台，请在设置中定位 accoreconsole.exe')
        if job['kind']=='识别':prediction(db,c,out)
        elif job['kind']=='基线学习率对照':
            from precision_trial import run
            run(db,c,out)
        elif job['kind']=='多图选模':
            from recall_selection import compare
            compare(db,c['models'],c['holdouts'],out/'选模')
        elif job['kind']=='导出':export_points(db,c,out)
        elif job['kind']=='导出黄线':
            import ezdxf
            from yellow_cad import export_lines
            reference=ezdxf.readfile(template_for(c,out)) if c['template'] else None
            export_lines(db,c,out/'CAD',reference)
        elif job['kind']=='CAD导入':import_cad(db,c,out)
        elif job['kind']=='评估' and c['split']=='独立验证图像区':
            from holdouts import evaluate_pool
            evaluate_pool(db,c['weights'],c['holdouts'],out/'独立验证')
        elif job['kind']=='评估':
            from local_tools import evaluate
            independent=c['split']=='独立测试'
            val=Path(c['val']);gt=Path(c['truth'])
            if independent:
                from imagery import area_of,overlaps
                tested=area_of(val)
                known={Path(CFG['val'])} if CFG['val'] else set()
                from holdouts import members
                known.update(Path(item['path']) for item in members(db))
                for f in (HOME_DIR/'任务').glob('*/dataset_manifest.json'):
                    known.update(Path(r['tif']) for r in load(f).get('reviews',[]))
                if any(overlaps(tested,area_of(path)) for path in known):
                    raise ValueError('所选独立测试区域与已知训练或验证范围重叠。')
            with Raster(val) as raster: affine=transform(raster)
            start=time.monotonic()
            predict(val,Path(c['weights']),out,affine)
            seconds=time.monotonic()-start
            results=evaluate(out/'predictions.csv',gt,out,val.stem,(.15,.5))
            metrics=results['0.15']
            if not independent:
                from selection import evidence
                metrics['training_selection']=evidence(results,c['weights'],val,gt)
            metrics['seconds']=seconds
            write_json(out/'summary.json',dict(split=c['split'],val=str(val),gt=str(gt),metrics=metrics))
            if not independent:
                with db.db:db.db.execute('update model set metrics=? where path=?',(pack(dict(**metrics,validation=str(val))),c['weights']))
        else:
            from fit import train
            train(db,c,out)
        state,msg='完成',''
        if job['kind'] in ('训练','恢复') and c.get('holdouts'):
            report=load(out/'summary.json')
            if not load(report['data'])['parameters'].get('smoke'):
                try:
                    from holdouts import evaluate_pool
                    evaluate_pool(db,report['best'],c['holdouts'],out/'独立验证',cached=True)
                    candidates=db.one("select value from pref where key='recall_candidates'")
                    if candidates and len(c['holdouts'])>=2:
                        from recall_selection import compare
                        compare(db,json.loads(candidates['value'])+[report['best']],c['holdouts'],out/'选模')
                except Exception as exc:
                    traceback.print_exc()
                    msg=f'模型已保存；独立验证或选模未完成：{exc}'
    except BaseException as exc:
        traceback.print_exc()
        state,msg=('已停止' if isinstance(exc,InterruptedError) else '失败'),str(exc)
    with db.db:db.db.execute('update job set state=?,message=? where id=?',(state,msg,key))
    return 0 if state=='完成' else 1
if __name__=='__main__':sys.exit(main())

