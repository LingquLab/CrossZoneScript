"""Shared configuration and green-PC transport for 64P BS256 (409f609 V0 + dual-group-m128-v5)."""
import ast
import base64
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = '/dev/shm/bs256-campaign-64p-20261216'
REUSE_409_SNAPSHOT = '/dev/shm/m128-409f609-32p-bs256-20261215/m128/snapshot'
PODB_DEPS = '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
BUILD_HOST = '7.248.102.61'

COMMITS = {
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
}
UNION_SYNC_MODE = {
    'm128_v0': 0,
    'dual_v5': 5,
}

REPO_URL = 'https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git'
SUBMODULES = {
    'third-party/deep-jit': 'https://github.com/deepseek-ai/DeepJIT.git',
    'third-party/magic_enum': 'https://github.com/Neargye/magic_enum.git',
}

B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
HOSTS = C_HOSTS + B_HOSTS

GROUPS_32P = {
    'C32-57-58-59-60': ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60'],
    'C32-61-62-63-64': ['7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
    'B32': list(B_HOSTS),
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
    **{h: 'deepep_test' for h in C_HOSTS},
    **{h: 'openeuler-vllm-ascend-26.3.0.B063' for h in B_HOSTS},
}
POD_KIND = {
    **{h: 'C' for h in C_HOSTS},
    **{h: 'B' for h in B_HOSTS},
}

BUILD_FILES = ['cache_tools.py', 'native_key.cpp', 'build_server.py']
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


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def run_local(argv, timeout=180, **kwargs):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    p = subprocess.run(argv, capture_output=True, timeout=timeout, env=env, **kwargs)
    if p.returncode != 0:
        err = p.stderr.decode('utf-8', 'replace') if isinstance(p.stderr, bytes) else (p.stderr or '')
        raise RuntimeError(f'{argv[0]} failed (rc={p.returncode}): {err[-1200:]}')
    return p.stdout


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


def fetch_source_archive(branch_name, commit, work_dir):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache = work_dir / 'git-cache'
    cache.mkdir(parents=True, exist_ok=True)

    def git_fetch(repo_dir, url, sha, ref):
        if not (repo_dir / 'HEAD').is_file():
            run_local(['git', 'init', '--bare', str(repo_dir)], timeout=30)
        run_local(['git', '-C', str(repo_dir), 'fetch', '--depth=1', '--no-tags', url, f'{sha}:{ref}'], timeout=240)
        actual = run_local(['git', '-C', str(repo_dir), 'rev-parse', ref], timeout=20, text=True).strip()
        assert actual == sha, f'Fetched {actual}, expected {sha}'

    repo = cache / 'DeepGEMM-Ascend-private.git'
    git_fetch(repo, REPO_URL, commit, f'refs/candidates/{branch_name}-{commit}')
    streams = [run_local(['git', '-C', str(repo), 'archive', '--format=tar', commit], timeout=120)]
    pins = {}
    for sub_path, sub_url in SUBMODULES.items():
        pin = run_local(['git', '-C', str(repo), 'rev-parse', f'{commit}:{sub_path}'], timeout=20, text=True).strip()
        pins[sub_path] = pin
        sub_repo = cache / (Path(sub_path).name + '.git')
        git_fetch(sub_repo, sub_url, pin, f'refs/candidates/pinned-{pin}')
        streams.append(
            run_local(['git', '-C', str(sub_repo), 'archive', '--format=tar', f'--prefix={sub_path}/', pin, 'include'], timeout=120)
        )

    target = work_dir / f'{branch_name}-source.tar.gz'
    digests = {}
    with tarfile.open(target, 'w:gz', compresslevel=2) as out:
        for data in streams:
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                for member in archive:
                    content = archive.extractfile(member).read() if member.isfile() else None
                    if content is not None:
                        digests[member.name] = hashlib.sha256(content).hexdigest()
                    out.addfile(member, io.BytesIO(content) if content is not None else None)
        manifest = json.dumps(
            dict(commit=commit, submodules=pins, files=digests, source_modified=False, source_patch=None),
            indent=2,
        ).encode('utf-8')
        info = tarfile.TarInfo('source-manifest.json')
        info.size = len(manifest)
        out.addfile(info, io.BytesIO(manifest))
    return target


def upload_to_jump(local_path, remote_path, timeout=180):
    data = Path(local_path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    code = (
        'import hashlib, json, pathlib, sys; '
        f'p = pathlib.Path({remote_path!r}); p.parent.mkdir(parents=True, exist_ok=True); '
        'd = sys.stdin.buffer.read(); '
        f'assert hashlib.sha256(d).hexdigest() == {digest!r}; '
        'p.write_bytes(d); print(json.dumps({"sha256": ' + repr(digest) + ', "bytes": len(d)}))'
    )
    out = run_local(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -c ' + shlex.quote(code),
        ],
        timeout=timeout,
        input=data,
    )
    return json.loads(out.decode('utf-8', 'replace'))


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
