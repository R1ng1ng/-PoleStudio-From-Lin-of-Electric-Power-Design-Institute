import csv, shutil, subprocess, os
from math import hypot
from pathlib import Path
import ezdxf
from PIL import Image
from ezdxf.disassemble import recursive_decompose
from local_tools import ROOT,SOURCE,dump,rows,save_table
CORE=Path('D:/CAD2024/AutoCAD 2024/accoreconsole.exe')
Image.MAX_IMAGE_PIXELS=None
def core(src,folder,stem,commands):
    script=folder/(stem+'.scr');script.write_text('FILEDIA\n0\n'+commands+'\n',encoding='ascii')
    with (folder/(stem+'.log')).open('wb') as log:
        subprocess.run([str(CORE),'/i',str(src.resolve()),'/s',str(script.resolve()),'/l','en-US'],cwd=folder,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
def decoded(src,folder):
    copy=folder/'readback.dwg';shutil.copyfile(src,copy)
    core(copy,folder,'decode','_DXFOUT\nreadback.dxf\n16\n_QUIT\n_N')
    return ezdxf.readfile(folder/'readback.dxf')
def export(tif,data,folder,minimum=.2,high=None,template=None,mark_lineweight=30,
           radius=1.05,show_ids=True,attach=True,final_layer=None,color=1,affine=None):
    folder.mkdir(parents=True,exist_ok=False)
    original=ezdxf.readfile(template)
    im,=[e for e in original.modelspace().query('IMAGE') if Path(e.image_def.dxf.filename).name.lower()==tif.name.lower()]
    size=(int(im.dxf.image_size.x),int(im.dxf.image_size.y));u=im.dxf.u_pixel;v=im.dxf.v_pixel
    with Image.open(tif) as src:assert tuple(src.size)==size
    a,d,b,e,c,f=affine if affine is not None else map(float,tif.with_suffix('.tfw').read_text().split())
    if radius<=0 or not (1<=color<=255):raise ValueError('Invalid circle radius or ACI color')
    for x,y in ((0,0),(size[0],0),(0,size[1]),size):
        px=im.dxf.insert+u*x+v*(size[1]-y)
        if hypot(px.x-(c+a*x+b*y),px.y-(f+d*x+e*y))>max(.085,1.6*max(u.magnitude,v.magnitude)):
            raise ValueError('TIFF transform and CAD raster placement disagree')
    doc=ezdxf.new('R2018');doc.units=original.units;doc.header['$INSBASE']=original.header['$INSBASE'];doc.header['$LWDISPLAY']=1
    doc.appids.new('POLE_REVIEW');m=doc.modelspace()
    for name,layer_color in [('IMAGERY',7),('AI_HIGH_CONFIDENCE',3),('AI_LOW_CONFIDENCE',2),('HUMAN_CONFIRMED',1),('HUMAN_ADDED',1),('HUMAN_REJECTED',8),('CANDIDATE_ID',7)]:
        doc.layers.new(name,dxfattribs=dict(color=layer_color,lineweight=mark_lineweight if name.startswith(('AI_','HUMAN_')) else -3))
    if final_layer:
        if final_layer not in doc.layers:doc.layers.new(final_layer)
        doc.layers.get(final_layer).dxf.color=color
        doc.layers.get(final_layer).dxf.lineweight=mark_lineweight
    ref=doc.add_image_def(str(tif.resolve()),size_in_pixel=size,name=tif.stem)
    new=m.add_image(ref,insert=im.dxf.insert,size_in_units=(size[0]*u.magnitude,size[1]*v.magnitude),dxfattribs=dict(layer='IMAGERY'))
    new.dxf.u_pixel=u;new.dxf.v_pixel=v
    items=[]
    if not attach:m.delete_entity(new)
    for r in sorted(data,key=lambda r:-float(r['score'])):
        s=float(r['score'])
        if s<minimum:continue
        x,y=map(float,(r['utm_x'],r['utm_y']))
        layer='AI_HIGH_CONFIDENCE' if high is not None and s>=high else 'AI_LOW_CONFIDENCE'
        layer=final_layer or layer
        ident=r.get('id') or f'{tif.stem}-Y{len(items)+1:03}'
        circle=m.add_circle((x,y),radius,dxfattribs=dict(layer=layer,lineweight=mark_lineweight))
        circle.set_xdata('POLE_REVIEW',[(1000,ident),(1040,s)])
        if show_ids:m.add_text(ident,dxfattribs=dict(layer='CANDIDATE_ID',height=.8,insert=(x+radius+.25,y+.6)))
        items.append(dict(id=ident,E_m=x,N_m=y,score=s,circle_handle=circle.dxf.handle,layer=layer))
    doc.set_modelspace_vport(height=size[1]*v.magnitude*1.1,center=(im.dxf.insert.x+size[0]*u.x/2,im.dxf.insert.y+size[1]*v.y/2))
    save_table(folder/'candidates.csv',['id','E_m','N_m','score','circle_handle','layer'],items)
    path=folder/'review.dxf';doc.saveas(path)
    core(path,folder,'encode','_SAVEAS\n2018\nreview.dwg\n_QUIT')
    restored=decoded(folder/'review.dwg',folder); cs=restored.modelspace().query('CIRCLE')
    actual={q.get_xdata('POLE_REVIEW')[0].value:q for q in cs}
    assert len(items)==len(actual)==len(cs)
    error=max((hypot(actual[r['id']].dxf.center.x-r['E_m'],actual[r['id']].dxf.center.y-r['N_m']) for r in items),default=0)
    native=restored.modelspace().query('IMAGE').first
    assert bool(native)==attach
    if native:assert Path(native.image_def.dxf.filename).resolve()==tif.resolve()
    corner=max(x.distance(y) for x,y in zip(native.boundary_path_wcs(),im.boundary_path_wcs())) if native else None
    assert error<1e-7 and (corner is None or corner<1e-7) and restored.header['$INSBASE']==original.header['$INSBASE']
    assert all(abs(q.dxf.radius-radius)<1e-9 for q in cs)
    assert all(q.dxf.lineweight==mark_lineweight for q in cs) and restored.units==original.units
    assert all(layer.dxf.lineweight==mark_lineweight for layer in restored.layers if layer.dxf.name.startswith(('AI_', 'HUMAN_')))
    dump(folder/'verification.json',dict(count=len(items),circle_error_m=error,corner_error_m=corner,source=str(tif),insunits=restored.units,insbase=list(restored.header['$INSBASE']),lineweight_mm=mark_lineweight/100))
def import_review(tif,review,original_csv,folder):
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    from scipy.spatial.distance import cdist
    doc=decoded(review,folder);m=doc.modelspace()
    original=rows(original_csv)
    if not any(Path(q.image_def.dxf.filename).name.lower()==tif.name.lower() for q in m.query('IMAGE')):raise ValueError('Review TIFF does not match')
    a,d,b,e,c,f=map(float,tif.with_suffix('.tfw').read_text().split())
    with Image.open(tif) as src:w,h=src.size
    rasters=[q for q in m.query('IMAGE') if Path(q.image_def.dxf.filename).name.lower()==tif.name.lower()]
    if len(rasters)!=1 or abs(rasters[0].dxf.insert.x-c)>.06 or abs(rasters[0].dxf.insert.y-(f+h*e))>.06:raise ValueError('Review WCS does not match TIFF')
    from review_entities import changes
    events=changes(doc,original)
    if any(not(c-.05<=r['E']<=c+a*w+.05 and f+e*h-.05<=r['N']<=f+.05) for r in events):
        raise ValueError('Reviewed point outside TIFF')
    for r in events:r.pop('handle',None)
    save_table(folder/'feedback.csv',['id','status','E','N','pred_E','pred_N','shift_m'],events)
    dump(folder/'review.json',dict(tif=str(tif.resolve()),dwg=str(review.resolve()),feedback=str((folder/'feedback.csv').resolve()),complete=True))
