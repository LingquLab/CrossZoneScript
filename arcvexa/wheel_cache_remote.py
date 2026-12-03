"""只读查找本项目缓存中可复用的完整 wheel 或已验证前缀。"""
import hashlib
import json
import os
from pathlib import Path


def inspect(target):
    root=Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid()==0 and (root/'REVISION').read_text().strip()=='7c19daf1cc1719ca898e1dc11a54f6450142b35c'
    roots=[root/'.arcvexa/cache/pip',root/'.arcvexa/tmp/shared-mc2']
    matches=[]
    inspected=0
    limited=False
    for directory in roots:
        if not directory.is_dir():
            continue
        for path in directory.rglob('*'):
            inspected+=1
            if inspected>5000:
                limited=True
                break
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size=path.stat().st_size
                if not 65536<=size<=target['size']:
                    continue
                assert path.resolve().is_relative_to(directory.resolve())
                with path.open('rb') as stream:
                    prefix=stream.read(65536)
                if hashlib.sha256(prefix).hexdigest()!=target['prefix_sha256']:
                    continue
                complete=size==target['size']
                if complete:
                    with path.open('rb') as stream:
                        if hashlib.file_digest(stream,'sha256').hexdigest()!=target['digests']['sha256']:
                            continue
                matches.append(dict(path=str(path),size=size,complete=complete))
            except OSError:
                continue
        if limited:
            break
    matches.sort(key=lambda item:item['size'],reverse=True)
    print(json.dumps(dict(inspected_entries=min(inspected,5000),matches=matches[:2],scan_limited=limited,read_only=True)))
