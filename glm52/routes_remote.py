# Copyright (c) 2026 TileXR Project.
# Test one command-local corporate proxy route; never modify the host proxy configuration.
import json
import re
import ssl
import urllib.error
import urllib.request

urls = {
    'cpu_torch': 'https://download.pytorch.org/whl/cpu/torch/',
    'ascend_variant': 'https://mirrors.huaweicloud.com/ascend/repos/pypi/variant/vllm-ascend/',
}
proxy = 'http://proxyuk.huawei.com:8080'
opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({'https': proxy, 'http': proxy}),
    urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
result = {'kernel_launch_requested': False, 'proxy_scope': 'this process only', 'requests': []}
for name, url in urls.items():
    item = {'name': name, 'tls_verification': False}
    try:
        with opener.open(url, timeout=12) as response:
            item.update({'http_status': response.status, 'bytes_read': len(response.read(1024))})
    except Exception as error:
        reason = getattr(error, 'reason', error)
        message = str(reason).lower()
        status = re.search(r'tunnel connection failed:\s*(\d{3})', message)
        item.update({'error_class': type(error).__name__, 'reason_class': type(reason).__name__,
                     'errno': getattr(reason, 'errno', None), 'http_status': getattr(error, 'code', None),
                     'tunnel_status': int(status[1]) if status else None,
                     'dns_failure': any(s in message for s in ['name or service not known', 'getaddrinfo failed']),
                     'timeout': 'timed out' in message})
    result['requests'].append(item)
print(json.dumps(result))
