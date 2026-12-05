import json
import os
import sys
import time
import uuid
import subprocess
from pathlib import Path
from settings import CFG, APP, HOME_DIR, load, write_json
from catalog import Catalog, pack

def jobdir(key):
    return HOME_DIR/'任务'/key

def checkpoint(origin,attempt=None):
    root=jobdir(origin).resolve()
    for key in (attempt,origin):
        if not key:continue
        progress=jobdir(key)/'progress.json'
        if progress.exists():
            path=Path(load(progress)['checkpoint']).resolve()
            if path.is_relative_to(root) and path.name=='last.pt' and path.is_file():return path
    found=list(root.glob('*/weights/last.pt'))
    if len(found)==1:return found[0]
    raise ValueError('此任务没有可定位的完整检查点，请检查任务目录')

def recover(db):
    import psutil
    for r in db.query("select * from job where state in ('排队','运行中')"):
        if time.time()-r['created']<45: continue
        try:
            proc=psutil.Process(r['pid']) if r['pid'] else None
            if proc and r['id'] in proc.cmdline():continue
        except psutil.AccessDenied:continue
        except psutil.NoSuchProcess:pass
        with db.db:
            db.db.execute("update job set state='中断',message='后台进程已结束，请查看日志或恢复检查点' where id=? and state in ('排队','运行中')",(r['id'],))

def submit(db,kind,conf):
    recover(db)
    key=time.strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:8]
    folder=jobdir(key)
    with db.db:
        db.db.execute('begin immediate')
        active=db.query("select kind from job where state in ('排队','运行中')")
        cad_jobs={'导出','导出黄线','CAD导入'}
        # Yellow-line export reads a frozen set of vectors and can run alongside GPU work.
        if any((row['kind'] in cad_jobs and kind in cad_jobs) or
               (row['kind']!='导出黄线' and kind!='导出黄线') for row in active):
            raise ValueError('已有任务在运行，请在任务页查看。')
        conf=dict(conf)
        if kind=='导出黄线':
            project=db.image(conf['tile'])['project']
            info=db.one('select name,template from project where id=?',project)
            ids=[r[0] for r in db.query('select id from yellow_line where project=? and active=1 order by id',project)]
            if not ids:raise ValueError('本项目还没有黄线。请先画一条线并收笔。')
            paths=[r[0] for r in db.query('select path from tile where project=? order by id',project)]
            conf.update(project=project,project_name=info['name'],template=info['template'] or '',images=paths,line_ids=ids)
        elif kind=='训练':
            from holdouts import prepare
            prepare(db,conf,key)
        elif kind=='多图选模':
            from holdouts import choose,members,signature
            if len(members(db))<2:
                reviews=[dict(tile=r['id'],version=r['version']) for r in db.query(
                    "select id,version from tile where state='已完成审核' and id not in (select tile from holdout) order by id")]
                candidate=choose(db,reviews)
                if candidate:
                    db.db.execute('insert into holdout values(?,?,?,?)',
                                  (candidate['tile'],candidate['version'],key,signature([r for r in reviews if r!=candidate])))
            conf['holdouts']=members(db)
            if len(conf['holdouts'])<2:raise ValueError('还需新的独立审核图幅才能比较。')
        elif kind=='恢复' or (kind=='评估' and conf.get('split')=='独立验证图像区'):
            from holdouts import members
            conf['holdouts']=members(db)
        folder.mkdir(parents=True)
        db.db.execute('insert into job values(?,?,?,?,?,?,?)',(key,kind,'排队',pack(conf),'',None,time.time()))
    env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUTF8='1',YOLO_OFFLINE='true')
    try:
        with (folder/'运行.log').open('wb') as out:
            p=subprocess.Popen([CFG['python'],'-u',str(APP/'worker.py'),key],cwd=APP,env=env,
                stdin=subprocess.DEVNULL,stdout=out,stderr=out,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
        with db.db:
            db.db.execute('update job set pid=? where id=?',(p.pid,key))
    except Exception as exc:
        with db.db: db.db.execute("update job set state='失败',message=? where id=?",(str(exc),key))
        raise
    return key

