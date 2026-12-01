# Copyright (c) 2026 TileXR Project.
# Observe only the previous source extraction, with exact worker command identity.
import hashlib
import json
import os
from pathlib import Path
import sys

expected = sys.argv[1]
root = Path('/home/ma-user/work/GLM')
target = root / 'sources/vllm-ced6857afa0ea7b2e3f0846a62e1394e90f15607'
partial = target.with_name(target.name + '.extract-f0e03742.partial')
result = {'read_only': True, 'kernel_launch_requested': False, 'source_exists': target.is_dir(), 'partial_exists': partial.is_dir(), 'matching_workers': []}
record = root / '.deployment-f0e03742/source-preparation-1.json'
result['saved_result_exists'] = record.is_file()
if record.is_file():
    assert record.stat().st_size < 16000
    result['saved_result'] = json.loads(record.read_text())
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit() or int(proc.name) == os.getpid():
        continue
    try:
        argv = (proc / 'cmdline').read_bytes().split(bytes([0]))
        if not any(hashlib.sha256(arg).hexdigest() == expected for arg in argv):
            continue
        stat = (proc / 'stat').read_text().rpartition(') ')[2].split()
        result['matching_workers'].append({'pid': int(proc.name), 'state': stat[0], 'ppid': int(stat[1]), 'start_ticks': int(stat[19]), 'wchan': (proc / 'wchan').read_text().strip()[:80], 'uid_matches': proc.stat().st_uid == os.getuid()})
    except (OSError, IndexError, ValueError):
        pass
for path in [target, partial]:
    if path.is_dir():
        result['target_top_level' if path == target else 'partial_top_level'] = sorted(p.name for p in path.iterdir())[:32]
print(json.dumps(result))
