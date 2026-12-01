# Copyright (c) 2026 TileXR Project.
# Preserve the failed partial and accept only the verified public Triton wheel.
import hashlib
import json
from pathlib import Path
import sys
root = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
previous = json.loads((root / 'engine-prepare-1.json').read_text())
assert previous['status'] == 'FAIL' and previous['phase'] == 'download-triton_ascend'
target = root / 'packages/triton_ascend-3.6.0.post2-cp311-cp311-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl'
partial = target.with_name(target.name + '.relay-1.partial')
assert not target.exists() and not partial.exists(), 'inspect previous relay before replay'
old_partial = target.with_name(target.name + '.engine-1.partial')
report = {'kernel_launch_requested': False, 'retained_previous_partial_bytes': old_partial.stat().st_size if old_partial.is_file() else None}
digest = hashlib.sha256()
count = 0
with partial.open('xb') as handle:
    while count < 322883964:
        block = sys.stdin.buffer.read(min(1048576, 322883964 - count))
        assert block
        count += len(block)
        digest.update(block)
        handle.write(block)
    assert not sys.stdin.buffer.read(1)
assert count == 322883964 and digest.hexdigest() == '97dc8bfeefae48583c09b13e0d7ee67fd398b1e956ccce0680c566fcf652bbf5'
partial.replace(target)
report.update({'verified': True, 'bytes': count, 'sha256': digest.hexdigest()})
(root / 'triton-relay-1.json').write_text(json.dumps(report))
print(json.dumps(report))
