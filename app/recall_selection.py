"""Compare deployment thresholds on the same permanently held-out, reviewed maps."""
import hashlib
import json
from pathlib import Path

from catalog import pack
from holdouts import evaluate_pool, members
from local_tools import predict, rows, save_table
from settings import HOME_DIR, write_json, load
from validation_results import project_scores

THRESHOLDS=(.15,.20,.25)
MISS_MARGIN_PER_100=3


def cached_predictions(path, weights, affine):
    def stamp(p):
        s=p.stat()
        return [str(p.resolve()),s.st_size,s.st_mtime_ns]
    from infer_and_export_cad import __file__ as infer_file
    import local_tools
    key=pack([stamp(path),stamp(weights),affine,stamp(Path(local_tools.__file__)),stamp(Path(infer_file))])
    dest=HOME_DIR/'选模推理缓存'/hashlib.sha256(key.encode()).hexdigest()
    dest.mkdir(parents=True,exist_ok=True)
    marker=dest/'complete.json'
    if marker.exists() and (dest/'predictions.csv').is_file() and load(marker)==key:
        return [{k:(v if k=='tile' else float(v)) for k,v in row.items()} for row in rows(dest/'predictions.csv')]
    predictions=predict(path,weights,dest,affine)
    write_json(marker,key)
    return predictions


def select_result(results):
    references=results[0]['references']
    if not references or any(r['references']!=references for r in results):
        raise ValueError('需要用同一组有人工真杆标注的图幅比较。')
    minimum=min(r['fn'] for r in results)
    near=[r for r in results if (r['fn']-minimum)*100<=references*MISS_MARGIN_PER_100]
    return min(near,key=lambda r:(r['fp'],r['fn'],r['weights'],r['threshold']))


def compare(db,weights,pool,folder):
    if len(pool)<2:raise ValueError('至少需要两幅永久留出的已审核图幅。')
    folder.mkdir(parents=True,exist_ok=True)
    table=[]
    projects=[]
    for i,path in enumerate(dict.fromkeys(weights)):
        model=db.one('select name from model where path=?',path)
        if not model or not Path(path).is_file():raise ValueError(f'参评模型不可用：{path}')
        print(f'比较 {model["name"]}',flush=True)
        dest=folder/f'模型{i+1}'
        totals=evaluate_pool(db,path,pool,dest,THRESHOLDS,cached=True)
        projects.extend(dict(name=model['name'],weights=path,**r) for r in project_scores(load(dest/'report.json')))
        for threshold in THRESHOLDS:
            table.append(dict(name=model['name'],weights=path,threshold=threshold,**totals[str(threshold)]))
    winner=select_result(table)
    report=folder/'report.json'
    decision=dict(**winner,tiles=len(pool),report=str(report),weight_stamp=Path(winner['weights']).stat().st_mtime_ns)
    write_json(report,dict(pool=pool,within_misses_per_100=MISS_MARGIN_PER_100,results=table,projects=projects,winner=decision))
    save_table(folder/'逐项目阈值对比.csv',list(projects[0]),projects)
    save_table(folder/'模型阈值对比.csv',list(table[0]),table)
    with db.db:
        if members(db)!=pool:raise ValueError('独立验证区已变化，请重新比较。')
        preferences=[('recall_candidates',pack(list(dict.fromkeys(weights)))),('recall_winner',pack(decision))]
        if not db.one("select 1 from pref where key='fixed_parent'"):
            preferences.append(('default',winner['weights']))
        for key,value in preferences:
            db.db.execute('insert or replace into pref values(?,?)',(key,value))
    return decision
