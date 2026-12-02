# Copyright (c) 2026 TileXR Project.
# Deliver the exact user-requested ZIP to the explicitly named green Windows directory.
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import uuid
import zipfile

def main():
    assert os.name=='nt', 'this delivery targets the named green Windows host'
    package=json.loads(Path(__file__).with_name('share_download_zip.json').read_text(encoding='utf-8'))
    body=base64.b64decode(package['base64'],validate=True)
    assert len(body)==package['bytes'] and hashlib.sha256(body).hexdigest()==package['sha256']
    assert package['sha256']=='3ffe44bd4c3d0f69fb22e0f85d23f4fecf80056911586b0602e0cefd30e7fe06'
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        assert archive.testzip() is None and len(archive.namelist())==9
    directory=Path(r'C:\Users\l00654177\Desktop\拓扑信息')
    directory.mkdir(parents=True,exist_ok=True)
    target=directory/'glm52-three-person-download.zip'
    reused=False
    if target.exists():
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest()==package['sha256']:
            reused=True
        else:target=directory/('glm52-three-person-download-'+uuid.uuid4().hex[:8]+'.zip')
    if not reused:
        partial=directory/(target.name+'.incoming-'+uuid.uuid4().hex+'.partial')
        with partial.open('xb') as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        assert hashlib.sha256(partial.read_bytes()).hexdigest()==package['sha256']
        assert not target.exists(), 'destination appeared; no existing file was overwritten'
        os.rename(partial,target)
    assert target.is_file() and target.stat().st_size==package['bytes']
    assert hashlib.sha256(target.read_bytes()).hexdigest()==package['sha256']
    print(json.dumps({'task_id':'glm52-deliver-share-zip','status':'PASS','path':str(target),
                      'bytes':target.stat().st_size,'sha256':package['sha256'],'verified':True,
                      'reused':reused,'kernel_launch_requested':False},ensure_ascii=False))

if __name__=='__main__':main()
