"""Fresh read-only ownership check for the previous scoped runs."""
import json
from pathlib import Path

runs = {b'ep16-4abdd6b8-mapping-v1', b'ep32-4abdd6b8-urma-v1', b'ep32-4abdd6b8-urma-v2'}
owned = []
for path in Path('/proc').iterdir():
    if not path.name.isdigit():
        continue
    try:
        env = dict(v.split(b'=', 1) for v in (path / 'environ').read_bytes().split(b'\0') if b'=' in v)
    except OSError:
        continue
    if env.get(b'TILEXR_TEST_RUN_ID') in runs:
        owned.append(int(path.name))
assert not owned, 'Previous scoped processes remain'
print(json.dumps(dict(owned_remaining=0)))
