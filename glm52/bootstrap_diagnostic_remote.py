# Copyright (c) 2026 TileXR Project.
# Inspect only task-owned bootstrap candidates and one bounded native model route.
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import time
import urllib.parse
import urllib.request

ROOT = Path('/home/ma-user/work/GLM')
ENV = str(ROOT / 'envs/glm52-v030')
result = {'read_only': True, 'kernel_launch_requested': False, 'bootstrap_processes': []}
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit() or int(proc.name) == os.getpid():
        continue
    try:
        argv = (proc / 'cmdline').read_bytes().split(b'\0')
        args = [a.decode(errors='replace') for a in argv if a]
        if not any(ENV in a for a in args) or not any(any(w in a for w in ['pip', 'venv']) for a in args):
            continue
        stat = (proc / 'stat').read_text().rpartition(') ')[2].split()
        item = {'pid': int(proc.name), 'state': stat[0], 'ppid': int(stat[1]), 'uid_matches': proc.stat().st_uid == os.getuid(), 'executable_name': Path(os.readlink(proc / 'exe')).name, 'wchan': (proc / 'wchan').read_text().strip()[:80], 'start_ticks': int(stat[19]), 'argv_count': len(args), 'environment_path_argument': ENV in args, 'venv_module': '-m' in args and 'venv' in args, 'ensurepip_module': '-m' in args and 'ensurepip' in args, 'pip_module': '-m' in args and 'pip' in args, 'inline_python': '-c' in args, 'pip_install_arguments': 'install' in args, 'age_seconds': round(float(Path('/proc/uptime').read_text().split()[0]) - int(stat[19])/os.sysconf('SC_CLK_TCK'), 1)}
        result['bootstrap_processes'].append(item)
    except (OSError, ValueError, IndexError):
        continue
manifest = (ROOT / 'models/GLM-5.2-w4a4c8-mxfp4/deployment-source-manifest.json').read_bytes()
assert hashlib.sha256(manifest).hexdigest() == '59a7f5081d976ade82d339b288acdd25047c37e8f5406c0266e13efdaf3ce4f3'
entry = next(e for e in json.loads(manifest)['Data']['Files'] if e.get('Path') == 'rot.safetensors')
url = 'https://modelscope.cn/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/resolve/' + entry['Revision'] + '/' + urllib.parse.quote(entry['Path'])
opener = urllib.request.build_opener(urllib.request.ProxyHandler({'http': 'http://proxyuk.huawei.com:8080', 'https': 'http://proxyuk.huawei.com:8080'}), urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
probe = {'tls_verification': False, 'scope': 'this request only', 'range_bytes': 1048576}
started = time.monotonic()
try:
    with opener.open(urllib.request.Request(url, headers={'Range': 'bytes=0-1048575'}), timeout=20) as response:
        probe.update({'http_status': response.status, 'content_range': response.headers.get('Content-Range'), 'bytes_read': len(response.read(1048577))})
except Exception as error:
    match = re.search(r'Tunnel connection failed:\s*(\d{3})', str(getattr(error, 'reason', error)), re.I)
    probe.update({'error_class': type(error).__name__, 'http_status': getattr(error, 'code', None), 'tunnel_status': int(match[1]) if match else None})
probe['seconds'] = round(time.monotonic() - started, 3)
result['native_download_route'] = probe
print(json.dumps(result))
