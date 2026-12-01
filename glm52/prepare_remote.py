# Copyright (c) 2026 TileXR Project.
# Create the task-owned isolated Python environment and probe a bounded weight range.
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = Path('/home/ma-user/work/GLM')
MODEL = ROOT / 'models/GLM-5.2-w4a4c8-mxfp4'
manifest = (MODEL / 'deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(manifest).hexdigest() == '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
entries = [e for e in json.loads(manifest)['Data']['Files'] if e.get('Type') == 'blob']
entry = min((e for e in entries if e['Path'].endswith('.safetensors') and e['Size'] > 16777216), key=lambda e: e['Size'])
report = {'kernel_launch_requested': False, 'status': 'FAIL', 'range_file': entry['Path'], 'file_bytes': entry['Size']}
env = ROOT / 'envs/glm52-v030'
receipt = ROOT / '.deployment-f0e03742/prepare-2-receipt.json'
assert not receipt.exists(), 'inspect the existing setup attempt before replay'
receipt.write_text(json.dumps({'pid': __import__('os').getpid(), 'started_unix': time.time(), 'kernel_launch_requested': False}))
if not env.exists():
    env.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, '-m', 'venv', str(env)], check=True, capture_output=True, timeout=90)
assert (env / 'pyvenv.cfg').is_file() and 'include-system-site-packages = false' in (env / 'pyvenv.cfg').read_text()
report['isolated_environment'] = str(env)
report['python_version'] = subprocess.check_output([str(env / 'bin/python'), '--version'], text=True, timeout=10).strip()
url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + entry['Revision'] + '/' + urllib.parse.quote(entry['Path'])
opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': 'http://proxyuk.huawei.com:8080', 'https': 'http://proxyuk.huawei.com:8080'}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
started = time.monotonic()
try:
    request = urllib.request.Request(url, headers={'Range': 'bytes=0-16777215'})
    with opener.open(request, timeout=25) as response:
        report.update({'http_status': response.status, 'content_range': response.headers.get('Content-Range')})
        body = response.read(16777217)
    assert len(body) == 16777216 and report['http_status'] == 206 and report['content_range'] == 'bytes 0-16777215/' + str(entry['Size'])
    target = ROOT / '.deployment-f0e03742/native-weight-range-2.bin'
    target.write_bytes(body)
    report.update({'native_range_status': 'PASS', 'range_sha256': hashlib.sha256(body).hexdigest(), 'download_seconds': round(time.monotonic() - started, 3)})
except Exception as error:
    report.update({'native_range_status': 'FAIL', 'error_class': type(error).__name__, 'http_status': getattr(error, 'code', report.get('http_status'))})
report['status'] = 'PREPARED'
(ROOT / '.deployment-f0e03742/prepare-result-2.json').write_text(json.dumps(report))
print(json.dumps(report))
