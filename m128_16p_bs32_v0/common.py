"""Shared config for 16P M128 (409f609) BS32 E96 topk6 V0 combine_urma=True dispatch_urma=False profiling."""
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = '/dev/shm/m128-409f609-16p-bs32-e96-v0-20261216'
REUSE_SNAPSHOT = '/dev/shm/bs256-v5-vs-v0-profile64-20261216/m128_v0/snapshot'
REUSE_CACHE = '/dev/shm/bs256-v5-vs-v0-profile64-20261216/m128_v0/jit/cache'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
CTR_NAME = 'megamoe_hzy_p257'
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'

A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
HOSTS = B_HOSTS + A_HOSTS
SSH_PORTS = {'7.248.102.53': 2222}

BUILD_FILES = ['cache_tools.py', 'native_key.cpp', 'build_server.py']
RUNTIME_FILES = [
    'cache_tools.py',
    'profile_analysis.py',
    'verify_server.py',
    'launch.py',
    'worker.py',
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
        out = (p.stdout or '')[-1200:]
        raise RuntimeError(f'Jump command failed (rc={p.returncode}): {err} | stdout={out}')
    return json.loads(p.stdout)
