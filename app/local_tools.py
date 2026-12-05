import csv,json,time
from pathlib import Path
from settings import ROOT
SOURCE=ROOT

def rows(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def dump(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding='utf8')

def save_table(path,fields,data):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=fields);wr.writeheader();wr.writerows(data)

def predict(tif,weights,folder,affine=None):
    import torch,numpy as np
    from PIL import Image
    from sahi import AutoDetectionModel
    from sahi.predict import get_sliced_prediction
    from infer_and_export_cad import global_nms_utm
    if not torch.cuda.is_available():raise RuntimeError('CUDA unavailable')
    a,d,b,e,c,f=affine if affine is not None else map(float,tif.with_suffix('.tfw').read_text().split())
    detector=AutoDetectionModel.from_pretrained(model_type='ultralytics',model_path=str(weights),confidence_threshold=.12,image_size=1024,device='cuda:0')
    if list(detector.model.names)!=[0]:raise ValueError('Expected single-class pole checkpoint')
    Image.MAX_IMAGE_PIXELS=None
    with Image.open(tif) as im: rgb=np.asarray(im.convert('RGB'))
    result=get_sliced_prediction(rgb,detector,slice_height=1024,slice_width=1024,overlap_height_ratio=.25,overlap_width_ratio=.25,postprocess_type='NMS',postprocess_match_metric='IOS',postprocess_match_threshold=.45,verbose=0)
    raw=[]
    for pred in result.object_prediction_list:
        if pred.category.id!=0:continue
        x1,y1,x2,y2=pred.bbox.to_xyxy();x=(x1+x2)/2;y=(y1+y2)/2
        raw.append(dict(tile=tif.stem,score=float(pred.score.value),utm_x=c+a*x+b*y,utm_y=f+d*x+e*y,px_cx=x,px_cy=y))
    data=global_nms_utm(raw,2.8)
    save_table(folder/'predictions.csv',['tile','score','utm_x','utm_y','px_cx','px_cy'],data)
    dump(folder/'source.json',dict(tif=str(tif),weights=str(weights),threshold_floor=.12,source_class=0,n=len(data)))
    return data

def evaluate(pred_path,truth_path,folder,tile=None,thresholds=(.2,.5)):
    import numpy as np
    from infer_and_export_cad import match_predictions,compute_metrics
    pred=rows(pred_path);gt=rows(truth_path)
    if tile:pred=[r for r in pred if r.get('tile',tile)==tile]
    gt=[r for r in gt if r.get('status','confirmed')!='rejected' and (not tile or r.get('tile',tile) in (tile,tile.removeprefix('A_')))]
    if not gt:raise ValueError('No matching reference points')
    def coords(r):
        return dict(utm_x=float(r['E'] if 'E' in r else r['utm_x']),utm_y=float(r['N'] if 'N' in r else r['utm_y']))
    report={}
    for threshold in thresholds:
        chosen=[coords(r) for r in pred if float(r['score'])>=threshold]
        tp,fp,fn=match_predictions(chosen,[coords(r) for r in gt],max_dist_m=2.0)
        m=compute_metrics(tp,fp,fn)
        if not tp:
            m['mean_err_m']=None
        report[str(threshold)]=dict(**m,candidates=len(chosen),references=len(gt))
        events=[dict(type='unmatched_prediction',**p) for p in fp]+[dict(type='missed_reference',**g) for g in fn]
        save_table(folder/f'errors_{threshold}.csv',['type','utm_x','utm_y'],events)
    dump(folder/'metrics_2m.json',report)
    return report
