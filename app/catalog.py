import json
import math
import sqlite3
import time
import uuid
from pathlib import Path
from collections import Counter

from settings import CFG, ROOT, HOME_DIR, load
from local_tools import rows

def pack(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False)

def pole(key,x,y,score=None,model='',handle='',added=False,source=None):
    x,y=float(x),float(y)
    return dict(id=key,x=x,y=y,ox=None if added else x,oy=None if added else y,
                score=None if score in (None,'') else float(score),model=str(model),handle=handle,
                added=added,rejected=False,source=source or {})

def status(p):
    if p['rejected']: return '排除'
    if p['added']: return '新增'
    if math.hypot(p['x']-p['ox'],p['y']-p['oy'])>.01: return '移动'
    return '保留'

def stats(points):
    c=Counter(status(p) for p in points)
    return '　'.join(f'{k} {c[k]}' for k in ('保留','移动','新增','排除'))+f"　有效 {len(points)-c['排除']}"

def from_csv(path,model=''):
    return [pole(r['id'],r['E_m'],r['N_m'],r.get('score'),model,r.get('circle_handle',''),
                 source={k:r[k] for k in ('model_source','original_score','updated_score') if k in r}) for r in rows(path)]

def apply_feedback(original,feedback):
    by_id={p['id']:dict(p) for p in original}
    for r in feedback:
        key=r['id']
        if r['status']=='added':
            if key in by_id: raise ValueError('新增点编号冲突')
            by_id[key]=pole(key,r['E'],r['N'],added=True,handle=r.get('handle',''))
        else:
            p=by_id[key]
            p.update(x=float(r['E']),y=float(r['N']),rejected=r['status']=='rejected')
    return list(by_id.values())

SCHEMA="""
CREATE TABLE IF NOT EXISTS project(id INTEGER PRIMARY KEY,name TEXT UNIQUE,template TEXT);
CREATE TABLE IF NOT EXISTS yellow_line(id INTEGER PRIMARY KEY,project INTEGER NOT NULL REFERENCES project(id),
 crs TEXT NOT NULL,vertices TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));
CREATE INDEX IF NOT EXISTS yellow_line_project ON yellow_line(project,active,id);
CREATE TABLE IF NOT EXISTS model(path TEXT PRIMARY KEY,name TEXT,metrics TEXT,source TEXT,created REAL);
CREATE TABLE IF NOT EXISTS pref(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tile(id INTEGER PRIMARY KEY,project INTEGER REFERENCES project,path TEXT UNIQUE,
 state TEXT DEFAULT '未识别',points TEXT DEFAULT '[]',stamp INTEGER DEFAULT 0,version INTEGER DEFAULT 0,
 cursor INTEGER DEFAULT 0,model TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS edit(tile INTEGER,seq INTEGER,data TEXT,PRIMARY KEY(tile,seq));
CREATE TABLE IF NOT EXISTS review(tile INTEGER,version INTEGER,data TEXT,created REAL,model TEXT,PRIMARY KEY(tile,version));
CREATE TABLE IF NOT EXISTS holdout(tile INTEGER PRIMARY KEY,version INTEGER NOT NULL,job TEXT NOT NULL,remaining TEXT NOT NULL,
 FOREIGN KEY(tile,version) REFERENCES review(tile,version));
CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY,kind TEXT,state TEXT,config TEXT,message TEXT,pid INTEGER,created REAL);
PRAGMA user_version=1;
"""
class Catalog:
    def __init__(self,path=None):
        self.path=Path(path or HOME_DIR/'catalog.sqlite')
        self.db=sqlite3.connect(self.path,timeout=20)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA foreign_keys=ON')
        if self.db.execute('PRAGMA user_version').fetchone()[0]>1: raise ValueError('需要新版应用读取此数据库')
        self.db.executescript(SCHEMA)
    def query(self,sql,*args):
        return list(self.db.execute(sql,args))
    def one(self,sql,*args):
        return self.db.execute(sql,args).fetchone()
    def yellow_lines(self,project):
        return self.query('select id,crs,vertices from yellow_line where project=? and active=1 order by id',project)
    def add_yellow_line(self,project,crs,vertices):
        if len(vertices)<2 or len(set(map(tuple,vertices)))<2:
            raise ValueError('一条黄线至少需要两个不同的顶点。')
        data=pack(vertices)
        with self.db:
            return self.db.execute('insert into yellow_line(project,crs,vertices) values(?,?,?)',
                                   (project,crs,data)).lastrowid
    def set_yellow_line_active(self,project,key,active):
        # Retain immutable geometry so a queued export can finish from its original selection.
        with self.db:
            result=self.db.execute('update yellow_line set active=? where project=? and id=? and active<>?',
                                   (int(active),project,key,int(active)))
            if result.rowcount!=1:raise ValueError('黄线已变化，请重新打开当前图幅。')
    def seed(self):
        from settings import ROOT
        files=sorted((ROOT/'models').glob('*.pt'))
        default=next((p for p in files if p.name=='default.pt'),files[0] if files else None)
        existing=self.one("select value from pref where key='default'")
        with self.db:
            self.db.execute("insert into pref values('default',?) on conflict(key) do update set value=excluded.value where pref.value=''",(str(default or ''),))
            if default and (not existing or not existing[0]):self.db.execute("insert or ignore into pref values('fixed_parent',?)",(str(default),))
            for p in files:
                self.db.execute('insert or ignore into model values(?,?,?,?,?)',(str(p),'默认杆塔模型' if p==default else p.stem,'{}','',0))
    def default(self):
        return self.one("select value from pref where key='default'")[0]
    def image(self,i):
        row=self.one('select * from tile where id=?',i)
        if row is None: raise ValueError('图幅不存在')
        return row
    def update(self,i,stamp,points,state='复核中',model=None):
        data=pack(points)
        ids=[p['id'] for p in points]
        if len(set(ids))!=len(ids): raise ValueError('重复编号')
        with self.db:
            self.db.execute('begin immediate')
            row=self.image(i)
            if data==row['points'] and model is None: return
            new=row['cursor']+1
            cur=self.db.execute('update tile set stamp=stamp+1,points=?,state=?,cursor=?,model=? where id=? and stamp=?',
                (data,state,new,model if model is not None else row['model'],i,stamp))
            if cur.rowcount!=1: raise RuntimeError('图幅已在另一窗口更新，请重新加载')
            self.db.execute('delete from edit where tile=? and seq>?',(i,row['cursor']))
            self.db.execute('insert or ignore into edit values(?,?,?)',(i,row['cursor'],row['points']))
            self.db.execute('insert into edit values(?,?,?)',(i,new,data))
            if model is not None:
                self.db.execute('delete from edit where tile=? and seq<?',(i,new))
    def undo(self,i,step,stamp=None):
        with self.db:
            self.db.execute('begin immediate')
            row=self.image(i)
            if stamp is not None and row['stamp']!=stamp:
                raise RuntimeError('图幅已在另一窗口更新，请重新检查草稿。')
            seq=row['cursor']+step
            action=self.one('select data from edit where tile=? and seq=?',i,seq)
            if action:
                self.db.execute("update tile set points=?,cursor=?,stamp=stamp+1,state='复核中' where id=?",(action[0],seq,i))
            return action is not None
    def finish(self,i,stamp):
        from imagery import Raster
        with self.db:
            self.db.execute('begin immediate')
            row=self.image(i)
            if row['stamp']!=stamp: raise RuntimeError('图幅已改变，请重新确认')
            if row['state'] in ('已完成审核','已纳入训练'):return row['version']
            points=json.loads(row['points'])
            seen=set()
            with Raster(row['path']) as r:
                for p in points:
                    if not r.contains(p['x'],p['y']): raise ValueError(f"点在影像之外：{p['id']}")
                    if not p['rejected']:
                        key=round(p['x'],3),round(p['y'],3)
                        if key in seen: raise ValueError(f"重复点：{p['id']}")
                        seen.add(key)
            v=row['version']
            prev=self.one('select data from review where tile=? and version=?',i,v)
            if not prev or prev['data']!=row['points']:
                v+=1
                self.db.execute('insert into review values(?,?,?,?,?)',(i,v,row['points'],time.time(),row['model']))
            self.db.execute("update tile set state='已完成审核',version=?,stamp=stamp+1 where id=? and stamp=?",(v,i,stamp))
            return v
    def backup(self):
        out=HOME_DIR/('备份_'+uuid.uuid4().hex[:10]+'.sqlite')
        dest=sqlite3.connect(out)
        try: self.db.backup(dest)
        finally: dest.close()
        return out

