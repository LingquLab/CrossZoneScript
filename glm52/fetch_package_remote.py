# Copyright (c) 2026 TileXR Project.
# Fetch the pinned A5 wheel through the command-local Huawei mirror proxy.
import hashlib
import json
from pathlib import Path
import ssl
import sys
import time
import urllib.request

entry = json.loads(sys.argv[1])
assert entry['path'] == 'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl'
assert entry['sha256'] == 'ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6'
assert entry['url'].startswith('https://mirrors.huaweicloud.com/ascend/repos/pypi/variant/vllm-ascend/')
target = Path('/home/ma-user/work/GLM') / entry['path']
result = {'kernel_launch_requested': False, 'status': 'FAIL'}
try:
    if target.is_file():
        body = target.read_bytes()
        result['reused'] = True
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({'https': 'http://proxyuk.huawei.com:8080', 'http': 'http://proxyuk.huawei.com:8080'}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        body = bytearray()
        deadline = time.monotonic() + 360
        with opener.open(entry['url'], timeout=45) as response:
            while len(body) <= entry['bytes']:
                assert time.monotonic() < deadline, 'package download deadline'
                block = response.read(min(1048576, entry['bytes'] + 1 - len(body)))
                if not block:
                    break
                body.extend(block)
    assert len(body) == entry['bytes'] and hashlib.sha256(body).hexdigest() == entry['sha256'], 'artifact integrity mismatch'
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + '.stage-f0e03742.partial')
        with partial.open('xb') as handle:
            handle.write(body)
        partial.replace(target)
    result.update({'status': 'PASS', 'path': str(target), 'bytes': len(body), 'sha256': entry['sha256'], 'verified': True, 'tls_verification': False})
except Exception as error:
    result.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None)})
print(json.dumps(result))
raise SystemExit(0 if result['status'] == 'PASS' else 1)
