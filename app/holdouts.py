"""Permanent geographic holdouts drawn from completed human reviews."""
import hashlib
import json
from collections import Counter
from pathlib import Path

from catalog import pack
from imagery import Raster, area_of, overlaps
from settings import CFG, HOME_DIR, ROOT, load, write_json


def members(db):
    return [dict(r) for r in db.query("""select h.tile,h.version,h.job,t.path,p.name as project
        from holdout h join tile t on h.tile=t.id join project p on p.id=t.project order by h.tile""")]


def signature(reviews):
    return pack(sorted((r['tile'],r['version']) for r in reviews))


def choose(db,reviews):
    if len(reviews)<2 or db.one('select 1 from holdout where remaining=?',signature(reviews)):
        return None
    known=set()
    pool=members(db)
    known.update(Path(r['path']) for r in pool)
    known.update(Path(p) for p in (CFG['val'],CFG.get('test')) if p)
    known.update(Path(r['path']) for r in db.query("select path from tile where state in ('历史训练点','已纳入训练')"))
    for manifest in (HOME_DIR/'任务').glob('*/dataset_manifest.json'):
        known.update(Path(r['tif']) for r in load(manifest)['reviews'])
    # Include training jobs with archived/missing manifests and interrupted runs.
    for job in db.query("select config from job where kind='训练' and state in ('完成','已停止','中断','失败')"):
        for item in json.loads(job['config']).get('reviews',[]):
            known.add(Path(db.image(item['tile'])['path']))
    areas=[area_of(p) for p in known]
    batch={r['tile']:Path(db.image(r['tile'])['path']) for r in reviews}
    other_areas={}
    coverage=Counter(r['project'] for r in pool)
    projects={r['id']:r['name'] for r in db.query('select t.id,p.name from tile t join project p on p.id=t.project')}
    ranked=sorted(reviews,key=lambda r:(coverage[projects[r['tile']]],
                  hashlib.sha256(f"{r['tile']}/{r['version']}".encode()).digest()))
    for item in ranked:
        row=db.image(item['tile'])
        if row['state']!='已完成审核' or row['version']!=item['version']:continue
        path=Path(row['path'])
        if path in known:continue
        footprint=area_of(path)
        if any(overlaps(footprint,a) for a in areas):continue
        for tile,other in batch.items():
            if tile==item['tile'] or other in known:continue
            if other not in other_areas:other_areas[other]=area_of(other)
            if overlaps(footprint,other_areas[other]):break
        else:return item
    return None


def prepare(db,config,key):
    """Run within the transaction which enqueues the training job."""
    reserved={r['tile'] for r in members(db)}
    reviews=[r for r in config['reviews'] if r['tile'] not in reserved]
    if config['reviews'] and not reviews:raise ValueError('所选图幅均已留作独立验证。')
    for item in reviews:
        row=db.image(item['tile'])
        if row['state'] not in ('已完成审核','已纳入训练') or row['version']!=item['version']:
            raise ValueError('图幅审核版本已改变，请重新选择。')
    candidate=None if config.get('smoke') else choose(db,reviews)
    if config.get('proposed_holdout',candidate)!=candidate:
        raise ValueError('独立验证图幅已改变，请重新确认训练。')
    if candidate:
        reviews=[r for r in reviews if r!=candidate]
        db.db.execute('insert into holdout values(?,?,?,?)',
                      (candidate['tile'],candidate['version'],key,signature(reviews)))
    config['reviews']=reviews
    config['holdouts']=members(db)


def evaluate_pool(db,weights,pool,folder,thresholds=(.15,.50),cached=False):
    from local_tools import predict,save_table
    from infer_and_export_cad import match_predictions,compute_metrics
    if not pool:raise ValueError('独立验证图像区为空。')
    folder.mkdir(parents=True,exist_ok=True)
    per_tile=[]
    totals={}
    for item in pool:
        review=db.one('select data from review where tile=? and version=?',item['tile'],item['version'])
        truth=[dict(utm_x=p['x'],utm_y=p['y']) for p in json.loads(review['data']) if not p['rejected']]
        path=Path(item['path'])
        dest=folder/str(item['tile']);dest.mkdir(exist_ok=True)
        print(f"独立验证　{item['project']} / {path.name}　审核 V{item['version']}",flush=True)
        with Raster(path) as raster:
            g=raster.geo
            affine=(g.a,g.d,g.b,g.e,g.c,g.f)
        if cached:
            from recall_selection import cached_predictions
            predictions=cached_predictions(path,Path(weights),affine)
        else:
            predictions=predict(path,Path(weights),dest,affine)
        scores={}
        for threshold in thresholds:
            picked=[p for p in predictions if p['score']>=threshold]
            matches,wrong,missed=match_predictions(picked,truth,max_dist_m=2)
            score=compute_metrics(matches,wrong,missed)
            if not matches:score['mean_err_m']=None
            scores[str(threshold)]=dict(score,candidates=len(picked),references=len(truth))
        per_tile.append(dict(**item,metrics=scores,truth_sha256=hashlib.sha256(review['data'].encode()).hexdigest()))
    for threshold in map(str,thresholds):
        rows=[r['metrics'][threshold] for r in per_tile]
        tp,fp,fn=(sum(r[k] for r in rows) for k in ('tp','fp','fn'))
        totals[threshold]=dict(tp=tp,fp=fp,fn=fn,candidates=tp+fp,references=tp+fn,
            precision=tp/(tp+fp) if tp+fp else 0,recall=tp/(tp+fn) if tp+fn else 0,
            mean_err_m=sum((r['mean_err_m'] or 0)*r['tp'] for r in rows)/tp if tp else None)
    report=dict(weights=str(weights),tolerance_m=2,tiles=per_tile,totals=totals)
    table=[]
    for threshold,counts in totals.items():
        for item in per_tile:
            table.append(dict(project=item['project'],tile=Path(item['path']).name,version=item['version'],
                              threshold=threshold,**item['metrics'][threshold]))
        table.append(dict(project='合计',tile='',version='',threshold=threshold,**counts))
    fields=['project','tile','version','threshold','references','candidates','tp','fn','fp','precision','recall','mean_err_m']
    save_table(folder/'逐幅与合计.csv',fields,[{k:r[k] for k in fields} for r in table])
    write_json(folder/'report.json',report)
    return totals
