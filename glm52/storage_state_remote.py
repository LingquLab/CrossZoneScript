# Copyright (c) 2026 TileXR Project.
# Read kernel filesystem metadata and the exact stalled task worker; no storage probes or NPU APIs.
import json
import os
from pathlib import Path

result = {'read_only': True, 'kernel_launch_requested': False, 'mounts': {}, 'source_worker': {}}
mounts = []
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    fields = line.split()
    separator = fields.index('-')
    mounts.append((fields[4], fields[separator + 1]))
for name, path in [('shared', '/home/ma-user/work/GLM'), ('local_cache', '/home/ma-user/.cache'), ('tmp', '/tmp')]:
    matches = [entry for entry in mounts if path == entry[0] or path.startswith(entry[0].rstrip('/') + '/')]
    selected = max(matches, key=lambda entry:len(entry[0]))
    result['mounts'][name] = {'mountpoint': selected[0], 'filesystem_type': selected[1]}
pressure = Path('/proc/pressure/io')
if pressure.is_file():
    result['io_pressure'] = pressure.read_text()[:500]
proc = Path('/proc/652170')
if proc.is_dir():
    try:
        stat = (proc / 'stat').read_text().rpartition(') ')[2].split()
        matched = int(stat[19]) == 81071589 and proc.stat().st_uid == os.getuid()
        result['source_worker'] = {'present': True, 'identity_matches': matched}
        if matched:
            result['source_worker'].update({'state': stat[0], 'wchan': (proc / 'wchan').read_text().strip()[:80]})
            fds = []
            for descriptor in (proc / 'fd').iterdir():
                try:
                    target = os.readlink(descriptor)
                    if target.startswith('/home/ma-user/work/GLM/sources/'):
                        fds.append({'fd': descriptor.name, 'task_path': target})
                except OSError:
                    pass
            result['source_worker']['task_file_descriptors'] = fds[:8]
    except (OSError, IndexError, ValueError):
        result['source_worker'] = {'present': True, 'state': 'UNKNOWN'}
else:
    result['source_worker'] = {'present': False}
print(json.dumps(result))
