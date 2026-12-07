"""Locate green-local EP32 trace bundles and report paths without exporting trace events."""
import json
import os
from pathlib import Path
import re
import time


trace_root = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
state_root = Path.cwd().parent
bases = [trace_root]
for session in state_root.iterdir():
    if session.is_dir() and re.fullmatch(r'[0-9a-f-]{36}', session.name):
        for child in session.iterdir():
            if child.is_dir() and (child.name == 'artifacts' or
                    any(word in child.name.lower() for word in ('result', 'trace', 'baseline'))):
                bases.append(child)

groups = {}
started = time.monotonic()
visited = 0
limited = False
for base in bases:
    if not base.is_dir():
        continue
    for directory, dirs, files in os.walk(base, followlinks=False):
        visited += 1
        if visited > 20000 or time.monotonic() - started > 25:
            limited = True
            break
        current = Path(directory)
        relative = current.relative_to(base)
        dirs[:] = [d for d in dirs if d not in ('.git', 'runs', 'source', '__pycache__')
                   and not (current / d).is_symlink() and len(relative.parts) < 6]
        for name in files:
            if not name.endswith('.json') or 'trace' not in name.lower() or 'manifest' in name.lower():
                continue
            path = current / name
            if path.is_symlink():
                continue
            bs_ancestor = next((p for p in path.parents if re.fullmatch(r'bs(?:32|64|128|256)', p.name)), None)
            bundle = bs_ancestor.parent if bs_ancestor else base / relative.parts[0] if relative.parts else base
            key = str(bundle)
            row = groups.setdefault(key, {'path': key, 'trace_files': 0, 'bs': {}, 'revision': None, 'sample': path})
            row['trace_files'] += 1
            if bs_ancestor:
                row['bs'][bs_ancestor.name] = row['bs'].get(bs_ancestor.name, 0) + 1
    if limited:
        break

for row in groups.values():
    path = row.pop('sample')
    with path.open('rb') as stream:
        head = stream.read(65536)
        stream.seek(max(0, path.stat().st_size - 65536))
        tail = stream.read(65536)
    matches = re.findall(rb'"revision"\s*:\s*"([0-9a-f]{40})"', head + tail)
    if matches:
        row['revision'] = matches[-1].decode('ascii')

rows = sorted(groups.values(), key=lambda row: (
    not str(row['revision']).startswith(('e0dad77', 'a860371')),
    not ('single' not in row['path'].lower()), row['path']))
output = {'scan_limited': limited, 'bundle_count': len(rows), 'bundles': rows[:6]}
encoded = json.dumps(output, separators=(',', ':'))
assert len(encoded.encode('utf-8')) < 4096
print(encoded)
