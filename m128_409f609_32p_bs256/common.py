"""Shared config and helpers for 409f609 32P BS256 benchmark across Pod-B and Pod-C."""
import ast
import base64
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = '/dev/shm/m128-409f609-32p-bs256-20261215'
SOURCE_ARCHIVE = '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/m128-prepared.tar.gz'
PODB_DEPS = '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps'
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'

B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
HOSTS = C_HOSTS + B_HOSTS

GROUPS = {
    'C32-57-58-59-60': ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60'],
    'C32-61-62-63-64': ['7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
    **{
        'C32-' + '-'.join(h.rsplit('.', 1)[1] for h in combo): list(combo)
        for combo in itertools.combinations(C_HOSTS, 4)
        if list(combo) not in (
            ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60'],
            ['7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
        )
    },
    'B32': list(B_HOSTS),
}

CONTAINERS = {
    **{h: 'deepep_test' for h in C_HOSTS},
    **{h: 'openeuler-vllm-ascend-26.3.0.B063' for h in B_HOSTS},
}
POD_KIND = {
    **{h: 'C' for h in C_HOSTS},
    **{h: 'B' for h in B_HOSTS},
}

RUNTIME_FILES = [
    'cache_tools.py',
    'verify_server.py',
    'occupancy.py',
    'ownership_guard.py',
    'measurement_finished.py',
    'launch.py',
    'lease.py',
    'worker.py',
    'controller.py',
]


def encoded_files():
    out = {}
    for name in RUNTIME_FILES:
        code = (HERE / name).read_text(encoding='utf-8')
        ast.parse(code, filename=name)
        raw = code.encode('utf-8')
        out[name] = {
            'data': base64.b64encode(raw).decode('ascii'),
            'sha256': hashlib.sha256(raw).hexdigest(),
        }
    return out


def jump(source, timeout):
    ssh = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    exe = str(ssh) if ssh.is_file() else (shutil.which('ssh') or 'ssh')
    p = subprocess.run(
        [
            exe, '-T',
            '-o', 'BatchMode=yes',
            '-o', 'UpdateHostKeys=no',
            '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15',
            '-o', 'ServerAliveCountMax=3',
            '-p', '8120',
            'root@7.221.134.132',
            'python3 -B -',
        ],
        input=source,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout + 25,
    )
    if p.returncode != 0:
        err = (p.stderr or '')[-1800:]
        out = (p.stdout or '')[-800:]
        raise RuntimeError(f'Jump command failed (rc={p.returncode}): {err} | stdout={out}')
    return json.loads(p.stdout)
