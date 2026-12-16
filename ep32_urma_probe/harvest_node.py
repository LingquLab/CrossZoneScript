"""Read only the completed EP32 URMA probe's allowlisted result artifacts."""
import json
from pathlib import Path
import sys

node = int(sys.argv[1])
assert node in range(4)
root = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v1-node' + str(node))
output = root / 'urmaprobe32-run-v1'
state = json.loads((root / 'urmaprobe32-run-v1-state.json').read_text())
assert state['status'] == 'EXITED' and state['exit'] == 0
files = {}
for rank in range(node * 8, node * 8 + 8):
    folder = output / ('rank%02d' % rank)
    for name in ['manifest.json', 'summary.json', 'rounds.jsonl', 'progress.json']:
        files[str(folder.relative_to(output) / name)] = (folder / name).read_text()
    if rank == 0:
        for peer in [8, 12, 16, 20, 24, 28]:
            for lane in [0, 1]:
                for suffix in ['.perfetto.json', '-profile.json']:
                    name = 'peer%02d-lane%d' % (peer, lane) + suffix
                    files[str(folder.relative_to(output) / name)] = (folder / name).read_text()
assert sum(len(value.encode()) for value in files.values()) < 8 * 1024 * 1024
print(json.dumps(dict(node=node, state=state, files=files)))
