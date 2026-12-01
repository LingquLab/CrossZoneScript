# Copyright (c) 2026 TileXR Project.
# Stream only a verified public Triton wheel within green; stdout is an internal SSH pipe.
import hashlib
from pathlib import Path
import sys
path = Path('/home/ma-user/.cache/glm52-prefill-f0e03742/packages/triton_ascend-3.6.0.post2-cp311-cp311-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl')
assert path.stat().st_size == 322883964
digest = hashlib.sha256()
with path.open('rb') as handle:
    for block in iter(lambda:handle.read(8388608), b''):
        digest.update(block)
assert digest.hexdigest() == '97dc8bfeefae48583c09b13e0d7ee67fd398b1e956ccce0680c566fcf652bbf5'
with path.open('rb') as handle:
    for block in iter(lambda:handle.read(1048576), b''):
        sys.stdout.buffer.write(block)
sys.stdout.buffer.flush()
