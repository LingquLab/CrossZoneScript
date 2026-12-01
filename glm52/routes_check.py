# Copyright (c) 2026 TileXR Project.
# Distinguish application errors from proxy denial and test approved download metadata routes.
import ast
import base64
import concurrent.futures
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shlex
import ssl
import subprocess
import urllib.error
import urllib.request
import zlib

from source_check import BASE, CONTROLLER_SHA

TASK = 'glm52-prefill-download-routes'


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.urls.extend(v for k, v in attrs if k == 'href' and v)


def windows_routes():
    urls = {
        'modelscope_api': 'https://modelscope.cn/api/v1/models/Eco-Tech/GLM-5.2-w4a4c8-mxfp4/repo/files?Recursive=true&Revision=master',
        'ascend_variant': 'https://mirrors.huaweicloud.com/ascend/repos/pypi/variant/vllm-ascend/',
        'pypi_ascend_metadata': 'https://pypi.org/pypi/vllm-ascend/0.30.0/json',
    }
    results = []
    for name, url in urls.items():
        item = {'name': name, 'tls_verification': False}
        try:
            with urllib.request.urlopen(url, context=ssl._create_unverified_context(), timeout=15) as response:
                body = response.read(2000001)
                item['http_status'] = response.status
            assert len(body) <= 2000000
            (BASE / ('glm52-route-' + name + '.metadata')).write_bytes(body)
            if name == 'ascend_variant':
                parser = Links()
                parser.feed(body.decode(errors='replace'))
                item['candidate_wheel_names'] = [p.split('/')[-1].split('#')[0] for p in parser.urls
                                                  if '0.30.0' in p and 'aarch64' in p][:12]
            elif name == 'pypi_ascend_metadata':
                document = json.loads(body)
                item['requirements'] = [r for r in document['info'].get('requires_dist', [])
                                        if any(x in r for x in ['torch==', 'torch-npu', 'triton-ascend', 'transformers=='])]
                item['source_distributions'] = [{'name': p['filename'], 'bytes': p['size'],
                                                 'sha256': p['digests']['sha256']}
                                                for p in document['urls'] if p['filename'].endswith('.tar.gz')]
            else:
                document = json.loads(body)
                item['model_file_count'] = len(document.get('Data', {}).get('Files', []))
        except urllib.error.HTTPError as error:
            body = error.read(4096).lower()
            (BASE / ('glm52-route-' + name + '.error')).write_bytes(body)
            item.update({'http_status': error.code, 'error_class': type(error).__name__,
                         'response_headers': {k: error.headers.get(k) for k in ['Content-Type', 'Server', 'X-Squid-Error']
                                              if error.headers.get(k)},
                         'proxy_denial_marker': any(x in body for x in [b'err_access_denied', b'proxy access denied', b'url filtering', b'blocked by policy']),
                         'application_json_error': body.lstrip().startswith(b'{')})
        except Exception as error:
            message = str(getattr(error, 'reason', error)).lower()
            code = re.search(r'tunnel connection failed:\s*(\d{3})', message)
            item.update({'error_class': type(error).__name__, 'tunnel_status': int(code[1]) if code else None})
        results.append(item)
    return results


def main():
    source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
    assert hashlib.sha256(source).hexdigest() == CONTROLLER_SHA
    settings = {}
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY'):
                    settings[target.id] = ast.literal_eval(statement.value)
    remote = Path(__file__).with_name('routes_remote.py').read_bytes()
    launcher = 'import base64,zlib;exec(zlib.decompress(base64.b64decode(' + repr(base64.b64encode(zlib.compress(remote, 9)).decode()) + ')))'
    command = 'python3 -c ' + shlex.quote(launcher)

    def inspect(port):
        process = subprocess.run(['ssh', '-T', '-n', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                                  '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10', '-i', settings['KEY'],
                                  '-p', str(port), settings['HOST'], command], capture_output=True, text=True, timeout=70)
        (BASE / (TASK + '-' + str(port) + '.stderr')).write_text(process.stderr)
        return {'port': port, 'result': json.loads(process.stdout)} if process.returncode == 0 else {'port': port, 'ssh_exit_code': process.returncode}

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        future = pool.submit(windows_routes)
        hosts = list(pool.map(inspect, [31815, 31414]))
        windows = future.result()
    result = {'task_id': TASK, 'kernel_launch_requested': False, 'windows': windows, 'hosts': hosts}
    (BASE / (TASK + '-1.json')).write_text(json.dumps(result))
    output = json.dumps(result)
    assert len(output.encode()) < 15000
    print(output)
    return 0 if all('result' in h for h in hosts) else 1


if __name__ == '__main__':
    raise SystemExit(main())
