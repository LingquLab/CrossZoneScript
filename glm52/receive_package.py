# Copyright (c) 2026 TileXR Project.
# Publish one verified inference dependency under the authorized shared GLM directory.
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys

entry = json.loads(sys.argv[1])
relative = PurePosixPath(entry['path'])
assert not relative.is_absolute() and '..' not in relative.parts
root = Path('/home/ma-user/work/GLM')
target = root / str(relative)
target.parent.mkdir(parents=True, exist_ok=True)
if target.is_file():
    assert target.stat().st_size == entry['bytes'] and hashlib.sha256(target.read_bytes()).hexdigest() == entry['sha256']
else:
    partial = target.with_name(target.name + '.stage-f0e03742.partial')
    digest = hashlib.sha256()
    size = 0
    with partial.open('xb') as handle:
        while size < entry['bytes']:
            block = sys.stdin.buffer.read(min(1048576, entry['bytes'] - size))
            assert block, 'truncated package'
            size += len(block)
            digest.update(block)
            handle.write(block)
        assert not sys.stdin.buffer.read(1), 'excess package data'
    assert size == entry['bytes'] and digest.hexdigest() == entry['sha256']
    partial.replace(target)
print(json.dumps({'path': str(target), 'bytes': entry['bytes'], 'sha256': entry['sha256'], 'verified': True}))
