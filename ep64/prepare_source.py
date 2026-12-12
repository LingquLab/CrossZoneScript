import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from preflight import Gateway

REVISION = 'd8569c6d2795211c192bb86f06045c24c54145c8'

REMOTE = r'''
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess

def attempt(argv, timeout=12):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout.strip(), result.stderr.lower()
    except (OSError, subprocess.SubprocessError):
        return None, '', ''

status, host, diagnostic = attempt(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'ConnectionAttempts=1', '-o', 'StrictHostKeyChecking=accept-new', 'root@7.248.102.58', 'hostname'])
hostname = host if status == 0 and host.replace('-', '').replace('.', '').isalnum() else None
known_mpi = [str(path) for base in ('/assets', '/runtime', '/workspace/extra-info') if Path(base).is_dir() for path in Path(base).glob('*mpi*')][:15]
print(json.dumps({'architecture':platform.machine(), 'tools':{name:shutil.which(name) for name in ('gcc', 'g++', 'make', 'cmake', 'tar', 'curl', 'wget', 'pkg-config', 'ssh', 'scp')}, 'peer_ssh':{'exit_code':status, 'hostname':hostname, 'denied':'permission denied' in diagnostic}, 'mpi_assets':known_mpi, 'free_gib':round(shutil.disk_usage('/share').free / 1024**3, 1), 'uid':os.getuid()}))
'''


def main():
    state = Path.cwd() / 'ep64-t4'
    state.mkdir(exist_ok=True)
    repo = Path(r'D:\project\tileXR')
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    stage = 'fetch'
    log = state / 'source-preparation.log'
    with log.open('wb') as output:
        try:
            subprocess.run(['git', '-C', str(repo), 'fetch', '--no-tags', 'origin', 'ep16-fast-bench'], env=env, stdout=output, stderr=output, timeout=120, check=True)
            stage = 'verify'
            subprocess.run(['git', '-C', str(repo), 'cat-file', '-e', REVISION + '^{commit}'], stdout=output, stderr=output, timeout=10, check=True)
            subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', REVISION, 'FETCH_HEAD'], stdout=output, stderr=output, timeout=10, check=True)
            stage = 'archive'
            archive = state / ('tilexr-' + REVISION + '.tar.gz')
            subprocess.run(['git', '-C', str(repo), 'archive', '--format=tar.gz', '--output', str(archive), REVISION], stdout=output, stderr=output, timeout=90, check=True)
        except (OSError, subprocess.SubprocessError):
            sys.exit('SOURCE_PREPARATION_FAILED_STAGE_' + stage.upper())
    digest = hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest()
    source = {'revision':REVISION, 'archive_path':str(archive), 'archive_size':archive.stat().st_size, 'sha256':digest}
    (state / 'source-manifest.json').write_text(json.dumps(source), encoding='utf-8')
    with Gateway() as gateway:
        def probe(host):
            command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', REMOTE])
            try:
                result = gateway.run(host, command, timeout=35)
                if result.returncode:
                    return {'host':host, 'error':'BUILD_PREREQUISITE_PROBE_FAILED'}
                return {'host':host, **json.loads(result.stdout)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'BUILD_PREREQUISITE_PROBE_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(probe, ('7.248.102.57', '7.248.102.58')))
    report = {'source':source, 'containers':reports}
    (state / 'build-prerequisites.json').write_text(json.dumps(report), encoding='utf-8')
    if any('error' in row for row in reports):
        sys.exit(json.dumps(report))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
