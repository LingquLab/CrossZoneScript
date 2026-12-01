# Copyright (c) 2026 TileXR Project.
# Read retained framework attempt 4 evidence without repeating installation.
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/ma-user/work/GLM')
WORK = ROOT / '.deployment-f0e03742'
ENV = ROOT / 'envs/glm52-v030'
result = {'read_only': True, 'kernel_launch_requested': False, 'records': {}, 'logs': []}
for name in ['framework-base-4-receipt.json', 'framework-base-4.json']:
    path = WORK / name
    item = {'exists': path.is_file()}
    if path.is_file():
        assert path.stat().st_size < 20000
        item['saved_result'] = json.loads(path.read_text())
    result['records'][name] = item
for name in ['pip-probe-4.log', 'framework-base-4.log']:
    path = WORK / name
    item = {'name': name, 'exists': path.is_file()}
    if path.is_file():
        item['bytes'] = path.stat().st_size
        with path.open('rb') as handle:
            handle.seek(max(0, item['bytes'] - 24000))
            tail = handle.read(24000).decode(errors='replace')
        item['markers'] = {word: word in tail for word in ['TimeoutExpired', 'Permission denied', 'No space left', 'No module named pip', 'ERROR:', 'Successfully installed', '407', '503', 'No matching distribution', 'THESE PACKAGES DO NOT MATCH', 'ReadTimeoutError']}
        errors = []
        for line in tail.splitlines():
            if len(line) < 600 and any(word in line for word in ['ERROR:', 'No module named pip', 'No matching distribution', 'Could not find a version', 'Permission denied', 'TimeoutError', 'ReadTimeoutError', 'Successfully installed']):
                line = re.sub(r'https?://\S+', '<url>', line)
                line = re.sub(r'(?i)(token|password|authorization|secret)\s*[=:]\s*\S+', '<redacted>', line)
                errors.append(line[:300])
        item['selected_errors'] = errors[-8:]
        if name == 'pip-probe-4.log':
            trace = []
            for line in tail.splitlines():
                match = re.fullmatch(r'import time:\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([A-Za-z0-9_.]+)', line)
                if match:
                    trace.append({'self_us': int(match[1]), 'cumulative_us': int(match[2]), 'module': match[3]})
            item['last_imports'] = trace[-12:]
            item['slowest_retained_imports'] = sorted(trace, key=lambda x:x['self_us'], reverse=True)[:5]

    result['logs'].append(item)
probe = 'import importlib.metadata,json; names=["pip","torch","torch-npu","torchvision","torchaudio"]; d={};\nfor n in names:\n try: d[n]=importlib.metadata.version(n)\n except importlib.metadata.PackageNotFoundError: d[n]=None\nprint(json.dumps(d))'
process = subprocess.run([str(ENV / 'bin/python'), '-c', probe], capture_output=True, text=True, timeout=30)
result['metadata_exit_code'] = process.returncode
if process.returncode == 0:
    result['installed_packages'] = json.loads(process.stdout)
receipt = result['records']['framework-base-4-receipt.json'].get('saved_result', {})
pid = receipt.get('pid')
result['recorded_pid_present'] = bool(pid and Path('/proc', str(pid)).exists())
print(json.dumps(result))
