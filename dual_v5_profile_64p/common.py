"""Shared config for 64P BS256 V5 vs V0 performance + Rank0-only native profiling across Pod-A/B/C."""
import ast
import base64
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = '/dev/shm/bs256-v5-vs-v0-profile64-20261216'
REUSE_ROOT = '/dev/shm/bs256-campaign-64p-20261216'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
BUILD_HOST = '7.248.102.61'
UNIFIED_IMAGE = 'dsv41-ascend:1202-r207-132313aa'

COMMITS = {
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
}
UNION_SYNC = {'dual_v5': 5, 'm128_v0': 0}

A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
HOSTS = A_HOSTS + B_HOSTS + C_HOSTS
SSH_PORTS = {'7.248.102.53': 2222}

GROUPS_32P = {
    'A32': list(A_HOSTS),
    'B32': list(B_HOSTS),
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
}

CONTAINERS = {
    **{h: 'megamoe_hzy_p257' for h in A_HOSTS},
    **{h: 'megamoe_hzy_p257' for h in B_HOSTS},
    **{h: 'deepep_test' for h in C_HOSTS},
}
POD_KIND = {
    **{h: 'A' for h in A_HOSTS},
    **{h: 'B' for h in B_HOSTS},
    **{h: 'C' for h in C_HOSTS},
}

BUILD_FILES = ['cache_tools.py', 'native_key.cpp', 'build_server.py']
RUNTIME_FILES = [
    'cache_tools.py',
    'profile_analysis.py',
    'verify_server.py',
    'occupancy.py',
    'ownership_guard.py',
    'measurement_finished.py',
    'launch.py',
    'lease.py',
    'worker.py',
    'controller.py',
]


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def encoded(names):
    out = {}
    for name in names:
        raw = (HERE / name).read_bytes()
        if name.endswith('.py'):
            ast.parse(raw.decode('utf-8'), filename=name)
        out[name] = {
            'data': base64.b64encode(raw).decode('ascii'),
            'sha256': hashlib.sha256(raw).hexdigest(),
        }
    return out


def jump(source, timeout):
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=source,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout + 30,
    )
    if p.returncode != 0:
        err = (p.stderr or '')[-1800:]
        out = (p.stdout or '')[-800:]
        raise RuntimeError(f'Jump command failed (rc={p.returncode}): {err} | stdout={out}')
    return json.loads(p.stdout)
