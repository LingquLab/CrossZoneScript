# Copyright (c) 2026 TileXR Project.
# Receive only the pinned source archive into the task-owned local runtime.
import hashlib
import json
from pathlib import Path
import sys
entry = json.loads(sys.argv[1])
assert entry['path'] == 'sources/vllm-ced6857afa0ea7b2e3f0846a62e1394e90f15607.tar.gz'
assert entry['sha256'] == '5309f930285a26629e3e49a8d022f81c0f99b2490e24fa86dddbd2cd4986dfee'
root = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
target = root / entry['path']
target.parent.mkdir(exist_ok=True)
if target.is_file():
    assert target.stat().st_size == entry['bytes'] and hashlib.sha256(target.read_bytes()).hexdigest() == entry['sha256']
else:
    temporary = target.with_name(target.name + '.stage-engine-1.partial')
    digest = hashlib.sha256()
    count = 0
    with temporary.open('xb') as handle:
        while count < entry['bytes']:
            block = sys.stdin.buffer.read(min(1048576, entry['bytes'] - count))
            assert block
            handle.write(block)
            count += len(block)
            digest.update(block)
        assert not sys.stdin.buffer.read(1)
    assert count == entry['bytes'] and digest.hexdigest() == entry['sha256']
    temporary.replace(target)
print(json.dumps({'verified': True, 'bytes': entry['bytes'], 'sha256': entry['sha256']}))
