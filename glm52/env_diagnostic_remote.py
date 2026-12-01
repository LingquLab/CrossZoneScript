# Copyright (c) 2026 TileXR Project.
# Inspect the failed GLM venv preparation without installing packages or changing it.
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

root = Path('/home/ma-user/work/GLM')
env = root / 'envs/glm52-v030'
work = root / '.deployment-f0e03742'
result = {'read_only': True, 'kernel_launch_requested': False, 'env_exists': env.exists(),
          'base_python': sys.executable, 'records': {}, 'interpreter_checks': []}
config = env / 'pyvenv.cfg'
if config.is_file():
    result['venv_config'] = {}
    for line in config.read_text().splitlines():
        key, delimiter, value = line.partition('=')
        if delimiter and key.strip() in ('home', 'include-system-site-packages', 'version', 'executable'):
            result['venv_config'][key.strip()] = value.strip()
for name in ['prepare-2-receipt.json', 'prepare-result-2.json', 'framework-base-1-receipt.json', 'framework-base-1.json']:
    p = work / name
    item = {'exists': p.is_file()}
    if p.is_file():
        assert p.stat().st_size < 20000
        item['saved_result'] = json.loads(p.read_text())
    result['records'][name] = item
result['stdlib_modules'] = {name: importlib.util.find_spec(name) is not None for name in ['venv', 'ensurepip']}
for name in ['python', 'python3', 'python3.11']:
    p = env / 'bin' / name
    item = {'name': name, 'exists': p.exists(), 'is_symlink': p.is_symlink()}
    if p.is_symlink():
        item['link_target'] = os.readlink(p)
    if p.exists():
        process = subprocess.run([str(p), '--version'], capture_output=True, text=True, timeout=10)
        item['exit_code'] = process.returncode
        item['version'] = process.stdout.strip()[:80]
        errors = [line for line in process.stderr.splitlines() if any(word in line.lower() for word in ['error', 'not found', 'cannot', 'failed'])]
        item['selected_errors'] = [re.sub(r'https?://\S+', '<url>', line)[:300] for line in errors[:3]]
    result['interpreter_checks'].append(item)
print(json.dumps(result))
