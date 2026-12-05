"""Select the training parent from comparable fixed-validation runs."""
import hashlib
import json
import math
from pathlib import Path

from settings import CFG, ROOT, load


def file_stamp(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns]


def validation_key(val, truth):
    val, truth = Path(val).resolve(), Path(truth).resolve()
    return dict(image=str(val), image_stamp=file_stamp(val), truth=str(truth),
                truth_sha256=hashlib.sha256(truth.read_bytes()).hexdigest(),
                threshold=.5, tolerance_m=2)


def evidence(results, weights, val, truth):
    counts = results['0.5']
    return dict(context=validation_key(val, truth), weight_stamp=file_stamp(weights),
                tp=counts['tp'], fp=counts['fp'], fn=counts['fn'])


def historical(row, context):
    source = Path(row['source'])
    if not source.is_file():
        return None
    report = load(source)
    weights = Path(row['path'])
    if report.get('best') and weights == Path(report['best']):
        manifest = load(report['data'])
        val = Path(report['fixed_validation'])
        truth = Path(manifest.get('validation_truth', CFG['truth']))
        scores = load(source.parent / '固定验证/metrics_2m.json')
    else:
        return None
    if (val.resolve() != Path(context['image']) or truth.resolve() != Path(context['truth'])
            or max(p.stat().st_mtime_ns for p in (weights,val,truth)) > source.stat().st_mtime_ns):
        return None
    return scores.get('0.5')


def rank(tp, fp, fn):
    # Lower 95% Wilson bound for precision discounts tiny samples with no mistakes.
    n = tp + fp
    z = 1.95996398454
    p = tp / n
    lower = (p + z*z/(2*n) - z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1+z*z/n)
    return lower, tp, -fp


def champion(db):
    saved=db.one("select value from pref where key='recall_winner'")
    if saved:
        choice=json.loads(saved['value'])
        weights=Path(choice['weights'])
        return choice if weights.is_file() and weights.stat().st_mtime_ns==choice['weight_stamp'] else None
    if not CFG['val'] or not CFG['truth']:return None
    context = validation_key(CFG['val'], CFG['truth'])
    winner = None
    top = None
    for row in db.query('select * from model order by created,path'):
        if row['name'].startswith('冒烟测试') or not Path(row['path']).is_file():
            continue
        origin = db.one('select state from job where id=?', Path(row['source']).parent.name)
        if origin and origin['state'] != '完成':
            continue
        try:
            saved = json.loads(row['metrics']).get('training_selection')
            if saved:
                scores = saved if (saved['context'] == context and saved['weight_stamp'] == file_stamp(row['path'])) else None
            else:
                scores = historical(row, context)
            if not scores:
                continue
            tp, fp, fn = (scores[k] for k in ('tp','fp','fn'))
            if any(type(v) is not int or v < 0 for v in (tp, fp, fn)) or tp == 0:
                continue
            order = rank(tp, fp, fn)
            if top is None or order > top:
                top = order
                winner = dict(name=row['name'], weights=row['path'], tp=tp, fp=fp, fn=fn,
                              precision_lower95=order[0], context=context)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return winner
