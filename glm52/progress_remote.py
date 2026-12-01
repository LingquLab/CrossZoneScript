# Copyright (c) 2026 TileXR Project.
# Read only task-owned GLM receipts and model file metadata; do not import inference runtimes.
import hashlib
import json
import os
from pathlib import Path
import time

root = Path('/home/ma-user/work/GLM')
work = root / '.deployment-f0e03742'
model = root / 'models/GLM-5.2-w4a4c8-mxfp4'
result = {'kernel_launch_requested': False, 'observed_unix': time.time(),
          'venv_config_exists': (root / 'envs/glm52-v030/pyvenv.cfg').is_file(), 'records': {}}
for name in ['prepare-result-1.json', 'framework-base-1-receipt.json', 'framework-base-1.json']:
    path = work / name
    item = {'exists': path.is_file()}
    if path.is_file():
        try:
            assert path.stat().st_size < 30000
            record = json.loads(path.read_text())
            item['saved_result'] = record
            if record.get('pid') and record.get('started_unix'):
                proc = Path('/proc') / str(int(record['pid']))
                try:
                    fields = (proc / 'stat').read_text().rpartition(') ')[2].split()
                    boot = int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
                    birth = boot + int(fields[19]) / os.sysconf('SC_CLK_TCK')
                    item['recorded_pid_live_and_creation_matches'] = fields[0] != 'Z' and abs(birth - record['started_unix']) < 10
                except FileNotFoundError:
                    item['recorded_pid_present'] = False
        except (ValueError, OSError):
            item['read_status'] = 'INCOMPLETE'
    result['records'][name] = item
manifest = model / 'deployment-source-manifest.json'
if manifest.is_file():
    data = manifest.read_bytes()
    assert hashlib.sha256(data).hexdigest() == '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
    entries = [entry for entry in json.loads(data)['Data']['Files'] if entry.get('Type') == 'blob']
    present = [entry for entry in entries if (model / entry['Path']).is_file() and (model / entry['Path']).stat().st_size == entry['Size']]
    partials = list(model.rglob('*.download-f0e03742.partial'))
    result.update({'model_files_with_expected_size': len(present),
                   'model_bytes_with_expected_size': sum(entry['Size'] for entry in present),
                   'sha256_not_rechecked_by_status_probe': True,
                   'retained_partial_files': len(partials),
                   'retained_partial_bytes': sum(path.stat().st_size for path in partials)})
log = work / 'framework-base-1.log'
result['framework_log_bytes'] = log.stat().st_size if log.is_file() else None
print(json.dumps(result))
