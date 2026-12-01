# Copyright (c) 2026 TileXR Project.
# Receive one manifest-pinned file; incomplete streams never become model files.
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

entry = json.loads(sys.argv[1])
relative = PurePosixPath(entry['Path'])
assert not relative.is_absolute() and '..' not in relative.parts
assert re.fullmatch('[0-9a-fA-F]{64}', entry['Sha256']) and entry['Size'] > 0
root = Path('/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4')
target = root / str(relative)
target.parent.mkdir(parents=True, exist_ok=True)
partial = target.with_name(target.name + '.ranges4-f0e03742.partial')
assert not target.exists() and not partial.exists(), 'inspect existing artifact before replay'
digest = hashlib.sha256()
count = 0
with partial.open('xb') as handle:
    while count < entry['Size']:
        block = sys.stdin.buffer.read(min(1048576, entry['Size'] - count))
        assert block, 'truncated artifact stream'
        count += len(block)
        digest.update(block)
        handle.write(block)
    assert not sys.stdin.buffer.read(1), 'artifact exceeds pinned size'
    handle.flush()
    os.fsync(handle.fileno())
assert count == entry['Size'] and digest.hexdigest() == entry['Sha256'].lower()
assert not target.exists(), 'artifact appeared during transfer; inspect before publication'
# link() publishes without replacing an unexpectedly created destination.
os.link(partial, target)
partial.unlink()
print(json.dumps({'name':str(relative),'bytes':count,'sha256':digest.hexdigest(),'verified':True}))
