"""Split a Windows archive for GitHub Releases or restore it with SHA-256 checks."""
import argparse
import hashlib
import json
from pathlib import Path


def split(archive, output, part_bytes=1800*1024*1024):
    output.mkdir(exist_ok=False)
    whole=hashlib.sha256()
    parts=[]
    with archive.open('rb') as src:
        while data:=src.read(4*1024*1024):
            name=f'PoleStudio-Windows.zip.part{len(parts)+1:03}'
            digest=hashlib.sha256()
            size=0
            with (output/name).open('xb') as dest:
                while data:
                    dest.write(data)
                    digest.update(data)
                    whole.update(data)
                    size+=len(data)
                    if size>=part_bytes:break
                    data=src.read(min(4*1024*1024,part_bytes-size))
            parts.append(dict(name=name,size=size,sha256=digest.hexdigest()))
    (output/'parts.json').write_text(json.dumps(dict(sha256=whole.hexdigest(),parts=parts),indent=2),encoding='utf8')


def join(folder, target):
    manifest=json.loads((folder/'parts.json').read_text(encoding='utf8'))
    if target.exists():raise FileExistsError(target)
    stage=target.with_suffix('.partial')
    whole=hashlib.sha256()
    with stage.open('xb') as dest:
        try:
            for i,item in enumerate(manifest['parts'],1):
                name=f'PoleStudio-Windows.zip.part{i:03}'
                if item['name']!=name:raise ValueError('Unexpected filename')
                source=folder/name
                if source.stat().st_size!=item['size']:raise ValueError(name)
                digest=hashlib.sha256()
                with source.open('rb') as src:
                    while data:=src.read(4*1024*1024):
                        dest.write(data)
                        whole.update(data)
                        digest.update(data)
                if digest.hexdigest()!=item['sha256']:raise ValueError(name)
            if not manifest['parts'] or whole.hexdigest()!=manifest['sha256']:raise ValueError('Archive checksum mismatch')
        except BaseException:
            dest.close()
            stage.unlink()
            raise
    stage.rename(target)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('split','join'))
    parser.add_argument('source',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    (split if args.mode=='split' else join)(args.source,args.destination)
