# Copyright (c) 2026 TileXR Project.
# Resume a verified cancelled upload prefix; publish only after full manifest SHA256 succeeds.
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

def receive(root,entry,source,*,offset=0,prefix_sha256=None,old_partial=False):
    relative=PurePosixPath(entry['Path'])
    assert relative.parts and not relative.is_absolute() and '..' not in relative.parts
    assert re.fullmatch('[0-9a-fA-F]{64}',entry['Sha256']) and entry['Size']>0
    assert 0<=offset<=entry['Size']
    target=root/str(relative)
    target.parent.mkdir(parents=True,exist_ok=True)
    partial=target.with_name(target.name+('.ranges5-f0e03742.partial' if old_partial else '.ranges6-f0e03742.partial'))
    assert not target.exists(), 'inspect existing publication before replay'
    if old_partial:
        assert partial.is_file() and not partial.is_symlink() and partial.stat().st_size==offset
        assert prefix_sha256 is not None
    else:
        assert offset==0 and not partial.exists(), 'inspect existing upload before replay'
    digest=hashlib.sha256()
    count=0
    with partial.open('r+b' if old_partial else 'xb') as handle:
        if old_partial:
            assert os.fstat(handle.fileno()).st_size==offset
            while count<offset:
                block=handle.read(min(8388608,offset-count))
                assert block
                digest.update(block)
                count+=len(block)
            assert digest.hexdigest()==prefix_sha256, 'cancelled prefix changed; preserve it for inspection'
            assert not handle.read(1)
            handle.seek(offset)
        while count<entry['Size']:
            block=source.read(min(1048576,entry['Size']-count))
            assert block, 'truncated artifact stream'
            handle.write(block)
            count+=len(block)
            digest.update(block)
        assert not source.read(1), 'artifact exceeds pinned size'
        handle.flush()
        os.fsync(handle.fileno())
    assert count==entry['Size'] and digest.hexdigest()==entry['Sha256'].lower(), 'manifest hash mismatch'
    os.link(partial,target)
    partial.unlink()
    return {'name':str(relative),'bytes':count,'sha256':digest.hexdigest(),'verified':True,'resumed_bytes':offset}

if __name__=='__main__':
    config=json.loads(sys.argv[1])
    result=receive(Path('/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4'),config['entry'],
                   sys.stdin.buffer,**config.get('resume',{}))
    print(json.dumps(result))
