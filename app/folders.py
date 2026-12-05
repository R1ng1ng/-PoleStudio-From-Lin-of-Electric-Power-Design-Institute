"""Register one directory as one project, keeping imagery and sidecars in place."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from imagery import Raster
from settings import HOME_DIR

INBOX = HOME_DIR / '台区项目'


@dataclass
class FolderResult:
    name: str
    added: int = 0
    existing: int = 0
    messages: list = field(default_factory=list)

    def summary(self):
        return f'{self.name}　新增 {self.added} 幅，已登记 {self.existing} 幅'


def scan_project(db, directory):
    folder = Path(directory).resolve(strict=True)
    if not folder.is_dir() or folder == INBOX.resolve():
        raise ValueError('请选择具体台区文件夹。')
    result = FolderResult(folder.name)
    rasters, drawings = [], []
    def scan_error(exc):
        result.messages.append(str(exc))
    for parent, dirs, files in os.walk(folder, onerror=scan_error):
        parent = Path(parent)
        dirs[:] = sorted(d for d in dirs if not (parent/d).is_symlink() and not (parent/d).is_junction())
        for name in sorted(files):
            path = parent/name
            if path.is_symlink():
                continue
            if path.suffix.lower() in ('.tif', '.tiff'):
                rasters.append(path)
            elif path.suffix.lower() in ('.dwg', '.dxf'):
                drawings.append(path)
    if not rasters:
        result.messages.append('未找到 .tif 或 .tiff 影像。')
        return result

    owners = {Path(r['path']):r['project'] for r in db.query('select path,project from tile')}
    valid = []
    for path in rasters:
        if path not in owners:
            try:
                with Raster(path):
                    pass
            except Exception as exc:
                result.messages.append(f'{path.relative_to(folder)}　{exc}')
                continue
        valid.append(path)
    if not valid:
        return result

    with db.db:
        db.db.execute('begin immediate')
        owners = {Path(r['path']):r['project'] for r in db.query('select path,project from tile')}
        # Created lazily so restored libraries from earlier versions can also import.
        db.db.execute('create table if not exists project_folder(root text primary key, project integer unique references project)')
        root = os.path.normcase(str(folder))
        mapped = db.one('select p.* from project_folder f join project p on p.id=f.project where root=?',root)
        if mapped is None:
            name = folder.name
            number = 1
            while True:
                project = db.one('select * from project where name=? collate nocase',name)
                if project is None:
                    break
                registered = db.one('select root from project_folder where project=?',project['id'])
                old = db.query('select path from tile where project=?',project['id'])
                if not registered and all(Path(r['path']).is_relative_to(folder) for r in old):
                    break
                number += 1
                name = f'{folder.name}（{number}）'
            if project is None:
                if all(path in owners for path in valid):
                    result.messages.append('所选图幅均已归入其他项目。')
                    return result
                pid = db.db.execute("insert into project(name,template) values(?,'')",(name,)).lastrowid
                project = db.one('select * from project where id=?',pid)
            db.db.execute('insert into project_folder values(?,?)',(root,project['id']))
            mapped=project
        result.name=mapped['name']
        for path in valid:
            owner = owners.get(path)
            if owner is None:
                db.db.execute('insert into tile(project,path) values(?,?)',(mapped['id'],str(path)))
                result.added += 1
            elif owner == mapped['id']:
                result.existing += 1
            else:
                result.messages.append(f'{path.relative_to(folder)} 已属于其他项目。')
        if not mapped['template']:
            if len(drawings)==1:
                db.db.execute('update project set template=? where id=?',(str(drawings[0]),mapped['id']))
            elif len(drawings)>1:
                result.messages.append('发现多张 CAD 图，请用「工程参照图」指定原工程图。')
    return result
