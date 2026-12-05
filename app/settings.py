import shutil
"""Installation discovery. User data lives outside the application code."""
import os
import json
import sys
import uuid
from pathlib import Path

APP = Path(__file__).resolve().parent
ROOT = APP.parent
HOME_DIR = Path(os.environ.get('POLE_STUDIO_DATA', APP / '工作数据')).resolve()
HOME_DIR.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(APP / 'vendor'))
CONFIG = HOME_DIR / 'settings.json'

def write_json(path, obj):
    tmp = path.with_name(uuid.uuid4().hex[:16] + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')
    os.replace(tmp, path)

def read_json(path):
    return Path(path).read_text(encoding='utf-8-sig')

def load(path):
    return json.loads(read_json(path))


bundled = ROOT/'runtime'/'python.exe'
defaults = dict(engine=str(APP), base=str(ROOT/'models'/'default.pt'), history='', val='', truth='',
                core=shutil.which('accoreconsole.exe') or next((str(p) for parent in (Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Autodesk',Path('D:/CAD2024')) for p in parent.glob('AutoCAD */accoreconsole.exe')), ''),
                python=str(bundled if bundled.exists() else Path(sys.executable).with_name('python.exe')), template='', test='', test_truth='')
if not CONFIG.exists():write_json(CONFIG,defaults)
CFG={**defaults,**load(CONFIG)}
os.environ.setdefault('YOLO_CONFIG_DIR',str(HOME_DIR/'ultralytics'))
os.environ.setdefault('YOLO_OFFLINE','true')

