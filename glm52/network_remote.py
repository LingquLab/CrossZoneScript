# Copyright (c) 2026 TileXR Project.
# Collect sanitized network failures for the requested model and dependency endpoints.
import hashlib
import json
from pathlib import Path
import platform
import shutil
import ssl
import urllib.error
import urllib.parse
import urllib.request

URLS = {
    'modelscope': 'https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/repo/files?Recursive=true&Revision=master',
    'ascend_wheels': 'https://mirrors.huaweicloud.com/ascend/repos/pypi/vllm-ascend/',
    'cpu_torch': 'https://download.pytorch.org/whl/cpu/torch/',
}


def collect(cache):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    result = {'platform': platform.system(), 'kernel_launch_requested': False,
              'free_gib': round(shutil.disk_usage(cache).free / 2**30, 1),
              'proxy_metadata': {}, 'requests': []}
    for scheme, value in urllib.request.getproxies().items():
        if scheme not in ('http', 'https', 'all'):
            continue
        parsed = urllib.parse.urlsplit(value if '://' in value else 'http://' + value)
        result['proxy_metadata'][scheme] = {
            'scheme': parsed.scheme, 'host': parsed.hostname,
            'port': parsed.port, 'userinfo_present': parsed.username is not None}
    context = ssl._create_unverified_context()
    for name, url in URLS.items():
        item = {'name': name, 'request_local_tls_verification': False}
        try:
            with urllib.request.urlopen(url, timeout=12, context=context) as response:
                body = response.read(300001)
                item.update({'http_status': response.status, 'bytes_read': len(body),
                             'bounded_read': True})
            if name == 'modelscope' and len(body) <= 300000:
                document = json.loads(body)
                blobs = [f for f in document.get('Data', {}).get('Files', []) if f.get('Type') == 'blob']
                if blobs:
                    (cache / 'modelscope-manifest.json').write_bytes(body)
                item.update({'file_count': len(blobs), 'total_bytes': sum(f.get('Size', 0) for f in blobs),
                             'manifest_sha256': hashlib.sha256(body).hexdigest()})
        except Exception as error:
            reason = getattr(error, 'reason', error)
            description = str(reason).lower()
            category = 'unclassified'
            for phrase, label in [('name or service not known', 'dns_failure'),
                                  ('getaddrinfo failed', 'dns_failure'),
                                  ('network is unreachable', 'network_unreachable'),
                                  ('connection refused', 'connection_refused'),
                                  ('tunnel connection failed', 'proxy_tunnel_failed'),
                                  ('timed out', 'timeout'), ('certificate', 'certificate_failure')]:
                if phrase in description:
                    category = label
                    break
            item.update({'error_class': type(error).__name__, 'reason_class': type(reason).__name__,
                         'errno': getattr(reason, 'errno', None), 'http_status': getattr(error, 'code', None),
                         'category': category})
        result['requests'].append(item)
    (cache / 'network-diagnostic.json').write_text(json.dumps(result))
    return result


if __name__ == '__main__':
    print(json.dumps(collect('/home/ma-user/work/GLM/.deployment-f0e03742/network-' + hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes()).hexdigest()[:12])))
