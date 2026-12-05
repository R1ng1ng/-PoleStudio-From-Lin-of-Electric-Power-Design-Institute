"""Recover reviewed circles by persistent entity identity in model-space WCS."""
from math import dist
from ezdxf.disassemble import recursive_decompose

def changes(doc, original):
    m=doc.modelspace()
    direct={e.dxf.handle:e for e in m.query('CIRCLE')}
    tile=original[0]['id'].rsplit('-Y',1)[0].removeprefix('A_') if original else 'CAD'
    used=set()
    consumed_virtual=set()
    events=[]
    def ident(e):
        return str(e.get_xdata('POLE_REVIEW')[0].value) if e.has_xdata('POLE_REVIEW') else ''
    groups={}
    circles=[e for e in recursive_decompose(m) if e.dxftype()=='CIRCLE']
    for e in circles:
        groups.setdefault(ident(e),[]).append(e)
    for r in original:
        key=r['id']
        ent=direct.get(r.get('circle_handle'))
        if ent is not None and ident(ent) not in ('',key):raise ValueError('Candidate handle and ID disagree: '+key)
        if ent is None and not r.get('circle_handle'):
            found=groups.get(key,[])
            if len(found)>1:raise ValueError('Ambiguous copied candidate: '+key)
            ent=next(iter(found),None)
        if ent is None:
            virtual=[e for e in groups.get(key,[]) if e.dxf.handle is None]
            if len(virtual)==1:ent=virtual[0]
        before=(float(r['E_m']),float(r['N_m']))
        keep=ent is not None and ent.dxf.layer!='HUMAN_REJECTED'
        if ent is not None:
            if ent.dxf.handle:used.add(ent.dxf.handle)
            else:consumed_virtual.add(id(ent))
        xy=tuple(ent.dxf.center)[:2] if keep else before
        events.append(dict(id=key,status='confirmed' if keep else 'rejected',E=xy[0],N=xy[1],
                           pred_E=before[0],pred_N=before[1],shift_m=dist(xy,before) if keep else None,
                           handle=r.get('circle_handle','')))
    for idx,e in enumerate(circles):
        if id(e) in consumed_virtual or e.dxf.handle in used or e.dxf.layer=='HUMAN_REJECTED':continue
        layer=doc.layers.get(e.dxf.layer)
        color=layer.dxf.color if e.dxf.color==256 else e.dxf.color
        red=e.dxf.true_color==16711680 if e.dxf.hasattr('true_color') else color==1
        if red or e.dxf.layer in ('0','HUMAN_ADDED','HUMAN_CONFIRMED','AI_HIGH_CONFIDENCE','AI_LOW_CONFIDENCE') or ident(e):
            handle=e.dxf.handle or f'B{idx}'
            xy=tuple(e.dxf.center)[:2]
            if any(q['status']!='rejected' and dist(xy,(q['E'],q['N']))<.01 for q in events):
                continue  # A coincident red overlay confirms the same point.
            replaced=[q for q in events if q['status']=='rejected' and q['handle'] not in used and dist(xy,(q['E'],q['N']))<.01]
            if len(replaced)==1:
                q=replaced[0];q.update(status='confirmed',E=xy[0],N=xy[1],shift_m=dist(xy,(q['pred_E'],q['pred_N'])))
                continue
            events.append(dict(id=tile+'-H-'+handle,status='added',E=xy[0],N=xy[1],handle=handle))
    return events

