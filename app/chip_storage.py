"""Immutable generated training files. Publish links without overwriting an inode in place."""
from collections import defaultdict
import hashlib
import os
from pathlib import Path
import shutil
import uuid
import json


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def link_copy(source, dest):
    try:
        os.link(source, dest)
    except FileExistsError:
        raise
    except OSError:
        shutil.copy2(source, dest)
    return dest


def tile_cache(root,raster,review_hash,box_size):
    from PIL import __version__ as pillow_version
    import rasterio
    import imagery
    import build_dataset
    # Include raster dependencies and processing versions so edits invalidate old pixels.
    sources = sorted({Path(f).resolve() for f in raster.ds.files} | {raster.path.resolve()})
    signature = ['native-1024-v1',review_hash,box_size,list(raster.geo),raster.crs.to_string(),
                 pillow_version,rasterio.__version__,rasterio.__gdal_version__,
                 sha256(Path(imagery.__file__)),sha256(Path(build_dataset.__file__)),
                 [(str(p),sha256(p)) for p in sources]]
    folder = root/hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    folder.mkdir(parents=True,exist_ok=True)
    return folder


def publish_sample(folder,stem,patch,labels,save):
    tmp=folder/uuid.uuid4().hex
    jpg,txt=tmp.with_suffix('.jpg'),tmp.with_suffix('.txt')
    try:
        save(patch,labels,jpg,txt)
        os.replace(txt,folder/(stem+'.txt'))
        os.replace(jpg,folder/(stem+'.jpg'))
    finally:
        jpg.unlink(missing_ok=True)
        txt.unlink(missing_ok=True)


def copy_fixed(source,dest,root):
    folder=root/'fixed'
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(sha256(source)+source.suffix)
    if not target.exists():
        tmp=folder/uuid.uuid4().hex
        try:
            shutil.copyfile(source,tmp)
            if sha256(tmp)!=target.stem:
                raise ValueError(f'复制过程中源切片有变化：{source}')
            os.replace(tmp,target)
        finally:
            tmp.unlink(missing_ok=True)
    return link_copy(target,dest)


def consolidate(datasets, cache):
    groups = defaultdict(list)
    for dataset in datasets:
        for kind, suffixes in [('images',{'.jpg','.jpeg','.png'}),('labels',{'.txt'})]:
            for part in ('train','val','test'):
                folder = dataset/kind/part
                if folder.is_dir() and not folder.is_junction():
                    for path in folder.iterdir():
                        if path.suffix.lower() in suffixes and path.is_file() and not path.is_symlink():
                            groups[(path.suffix.lower(),path.stat().st_size)].append(path)
    if cache.exists():
        for path in cache.glob('*/*'):
            if path.suffix in ('.jpg','.txt'):
                groups[(path.suffix,path.stat().st_size)].append(path)
    count = released = 0
    for (_,size), paths in groups.items():
        if len(paths)<2:
            continue
        canonical = {}
        known = {}
        for path in paths:
            stat = path.stat()
            identity = (stat.st_dev,stat.st_ino)
            if identity in known:
                checksum = known[identity]
            else:
                checksum = sha256(path)
                known[identity] = checksum
            source = canonical.setdefault(checksum,path)
            if source==path or source.samefile(path):
                continue
            if source.stat().st_nlink>=1000:
                canonical[checksum]=path
                continue
            tmp = path.with_name('.link-'+uuid.uuid4().hex)
            try:
                os.link(source,tmp)
                os.replace(tmp,path)
            finally:
                tmp.unlink(missing_ok=True)
            if not source.samefile(path):
                raise RuntimeError(f'硬链接校验失败 {path}')
            if stat.st_nlink==1:
                released += size
            count += 1
    return count,released
