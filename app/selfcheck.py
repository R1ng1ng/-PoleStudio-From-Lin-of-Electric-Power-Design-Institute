"""Exercise the installed local worker with two synthetic, geographically separate images."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def run(work):
    os.environ['POLE_STUDIO_DATA']=str(work)
    os.environ['YOLO_CONFIG_DIR']=str(work/'ultralytics')
    os.environ['PYTHONDONTWRITEBYTECODE']='1'
    from catalog import Catalog,pole
    from imagery import Raster
    from jobs import submit,jobdir
    from settings import load
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    db=Catalog()
    db.seed()
    assert not db.query('select * from project')
    weight=db.default()
    assert Path(weight).is_file()
    assert db.one("select value from pref where key='fixed_parent'")[0]==weight
    def execute(kind,params):
        key=submit(db,kind,params)
        deadline=time.monotonic()+1800
        while time.monotonic()<deadline:
            task=db.one('select state,message from job where id=?',key)
            if task['state']=='完成' and not task['message']:return jobdir(key)
            if task['state'] not in ('运行中','排队'):
                raise RuntimeError(str(tuple(task))+' '+str(jobdir(key)/'运行.log'))
            time.sleep(2)
        raise TimeoutError(key)
    with db.db:project=db.db.execute("insert into project(name,template) values('Synthetic','')").lastrowid
    review=[]
    for i in range(2):
        path=work/f'synthetic_{i}.tif'
        data=np.full((3,1024,1024),100+10*i,dtype=np.uint8)
        data[:,500:525,500:525]=190
        with rasterio.open(path,'w',driver='GTiff',width=1024,height=1024,count=3,dtype='uint8',crs='EPSG:32630',transform=from_origin(500000+i*100,5000000,.04,.04),photometric='RGB') as ds:ds.write(data)
        with db.db:tile=db.db.execute('insert into tile(project,path) values(?,?)',(project,str(path))).lastrowid
        if i==0:
            folder=execute('识别',dict(images=[dict(id=tile,stamp=0)],threshold=.15,models=[weight]))
            assert (folder/str(tile)/'0'/'predictions.csv').is_file()
        with Raster(path) as r:x,y=r.geo*(512,512)
        db.update(tile,db.image(tile)['stamp'],[pole('H-001',x,y,added=True)])
        version=db.finish(tile,db.image(tile)['stamp'])
        review.append(dict(tile=tile,version=version))
    result=execute('训练',dict(weights=weight,epochs=1,smoke=False,reviews=review))
    report=load(result/'summary.json')
    assert Path(report['best']).is_file() and report['metrics']['references']==1
    assert db.one('select count(*) from holdout')[0]==1
    assert db.one("select count(*) from tile where state='已纳入训练'")[0]==1
    (work/'PASS.txt').write_text('Default prediction, reviewed holdout, CUDA training, saved weights and 2 m evaluation passed.',encoding='utf8')
    print('PASS',work,flush=True)


if __name__=='__main__':
    folder=Path(tempfile.mkdtemp(prefix='PoleStudio-check-'))
    print(folder,flush=True)
    try:run(folder)
    except Exception:
        import traceback
        (folder/'FAIL.txt').write_text(traceback.format_exc(),encoding='utf8')
        if '--quiet' not in sys.argv:input(f'验收失败，详情见 {folder}。按回车关闭。')
        raise
    if '--quiet' not in sys.argv:input(f'验收通过，记录见 {folder}。按回车关闭。')
