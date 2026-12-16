"""Read only completed, allowlisted TileXR foundation result artifacts."""
import json
from pathlib import Path
import sys

node = int(sys.argv[1])
assert node in (0, 1)
root = Path('/dev/shm/ep-tilexr-foundation-4abdd6b8-v1-node' + str(node))
output = root / 'foundation-run-v1'
state = json.loads((root / 'foundation-run-v1-state.json').read_text())
assert state['status'] == 'EXITED' and state['exit'] == 0
files = {}
for rank in range(node * 8, node * 8 + 8):
    folder = output / ('rank%02d' % rank)
    names = ['manifest.json', 'summary.json', 'rounds.jsonl', 'progress.json', 'layouts.json']
    if rank == 0:
        names += [mode + '-peer%02d' % peer + suffix
                  for mode in ['hccl_exact', 'tilexr_domain'] for peer in [8, 12]
                  for suffix in ['.perfetto.json', '-profile.json']]
    for name in names:
        files[str(folder.relative_to(output) / name)] = (folder / name).read_text()
assert sum(len(value.encode()) for value in files.values()) < 4 * 1024 * 1024
print(json.dumps(dict(node=node, state=state, files=files)))
