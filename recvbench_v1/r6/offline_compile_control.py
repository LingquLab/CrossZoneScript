"""Fetch the exact project revision and run a bounded offline compilation in Green."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

COMMIT = 'e64d89f30d26aa2542f1baa493c58b29892b1966'
BRANCH = 'codex/pr3-recv-block-vector-pipeline-20261217'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'host': 'ep64-63', 'commit': COMMIT}
    saved = Path.cwd() / 'rb-r6-build'
    saved.mkdir(exist_ok=True)
    git = shutil.which('git')
    assert git
    repo = saved / 'project'
    if not repo.exists():
        repo.mkdir()
        subprocess.run([git, '-c', 'core.longpaths=true', '-C', str(repo), 'init'], capture_output=True, check=True)
        subprocess.run([git, '-c', 'core.longpaths=true', '-C', str(repo), 'remote', 'add', 'origin',
            'https://github.com/LingquLab/DeepGEMM-Ascend.git'], capture_output=True, check=True)
    p = subprocess.run([git, '-c', 'core.longpaths=true', '-C', str(repo), 'fetch', '--depth=1', 'origin', 'refs/heads/' + BRANCH],
        capture_output=True, timeout=120)
    (saved / 'fetch.stderr').write_bytes(p.stderr)
    assert p.returncode == 0, 'Pinned project fetch failed; see Green-local diagnostics'
    head = subprocess.run([git, '-c', 'core.longpaths=true', '-C', str(repo), 'rev-parse', 'FETCH_HEAD'], capture_output=True, check=True).stdout.decode().strip()
    assert head == COMMIT, 'Remote test branch advanced; retain the requested revision'
    archive = subprocess.run([git, '-c', 'core.longpaths=true', '-C', str(repo), 'archive', '--format=tar', COMMIT, 'deep_gemm/include', 'tests/recv_block_bench/readiness_probe.hpp', 'tests/recv_block_bench/readiness_probe.asc', 'tests/recv_block_bench/readiness_probe.cpp'],
        capture_output=True, timeout=30)
    assert archive.returncode == 0
    (saved / 'headers.tar').write_bytes(archive.stdout)
    (saved / 'project-identity.json').write_text(json.dumps(dict(commit=COMMIT,
        headers_archive_sha256=hashlib.sha256(archive.stdout).hexdigest())))
    native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(native) if native.is_file() else shutil.which('ssh')
    assert ssh
    guest = (Path(__file__).parent / 'offline_compile_guest.py').read_text(encoding='utf-8')
    compile(guest, 'offline_compile_guest.py', 'exec')
    command = shlex.join(['runc', '--root', '/run/pr3-portable-state', 'exec', 'deepep-tilexr-pr3',
        'bash', '-c', 'source "$1"; shift; exec "$@"', 'recvbench', '/opt/pr3/runtime.env.sh',
        '/opt/pr3/venv/bin/python3', '-c', guest])
    p = subprocess.run([ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
        '-o', 'ServerAliveInterval=10', args['host'], command], input=archive.stdout, capture_output=True, timeout=1500)
    (saved / 'ssh.stdout').write_bytes(p.stdout)
    (saved / 'ssh.stderr').write_bytes(p.stderr)
    (saved / 'ssh-result.json').write_text(json.dumps(dict(exit=p.returncode)))
    records = []
    for line in p.stdout.decode(errors='replace').splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            records.append(value)
    if p.returncode or not records or records[-1].get('status') != 'PASS':
        lines = [s[:600] for s in p.stderr.decode(errors='replace').splitlines()
            if s.strip() and not s.startswith('Authorized users only.')][-5:]
        raise RuntimeError(json.dumps(dict(phase='offline-compile', ssh_exit=p.returncode,
            error_tail=lines, npu_workload_started=False)))
    result = records[-1]
    assert result['commit'] == COMMIT and not result['npu_workload_started']
    (saved / 'result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
