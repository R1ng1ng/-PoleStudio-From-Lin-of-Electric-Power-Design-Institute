"""Project-level comparison from frozen per-tile evaluation counts."""
from pathlib import Path

from settings import load


def project_scores(model_report):
    grouped={}
    for tile in model_report['tiles']:
        for threshold,score in tile['metrics'].items():
            key=(tile['project'],float(threshold))
            group=grouped.setdefault(key,dict(project=key[0],threshold=key[1],tiles=0,tp=0,fp=0,fn=0))
            group['tiles']+=1
            for field in ('tp','fp','fn'):
                group[field]+=score[field]
    for group in grouped.values():
        tp,fp,fn=(group[k] for k in ('tp','fp','fn'))
        group.update(references=tp+fn,candidates=tp+fp,precision=tp/(tp+fp) if tp+fp else None,
                     recall=tp/(tp+fn) if tp+fn else None)
    return list(grouped.values())


def read_comparison(path):
    report=load(path)
    if 'projects' not in report:
        report['projects']=[]
        for child in Path(path).parent.glob('模型*/report.json'):
            model=load(child)
            report['projects'].extend(dict(weights=model['weights'],**r) for r in project_scores(model))
    return report
