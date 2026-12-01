"""Fetch the pinned 12+4 candidate on green, upload it, and compile on .83."""
import json
from pathlib import Path
import subprocess
import tempfile

revision = '8313b9fb95d01d0e8dcf3e957581083fad290e55'
root = '/root/ubx-interference-first12-' + revision[:12]
work = Path(tempfile.mkdtemp(prefix='interference-first12-', dir='.')).resolve()
log = work / 'prepare.log'
ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', 'root@90.90.93.83']


def checked(command, timeout=120):
    with log.open('ab') as stream:
        subprocess.run(command, stdout=stream, stderr=stream, check=True, timeout=timeout)


repo = work / 'TileXR'
checked(['git', 'init', str(repo)])
checked(['git', '-C', str(repo), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'])
checked(['git', '-c', 'http.sslVerify=false', '-C', str(repo), 'fetch', '--depth=1', 'origin', revision])
assert subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'FETCH_HEAD^{commit}'], text=True).strip() == revision
archive = work / 'source.tar.gz'
checked(['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(archive), revision,
         'experiments/intra_server_forward', 'dispatch/dispatch-release/cmake/AscendToolchain.cmake',
         'dispatch/dispatch-release/tests/hardware/control.h', 'dispatch/dispatch-release/tests/hardware/control_plane.py'])
checked(ssh + ['mkdir -p ' + root], 30)
for source in (archive, Path(__file__).with_name('remote_run.py'), Path(__file__).parent.parent / 'alltoall_sweep/remote_cleanup.py'):
    checked(['scp', '-o', 'BatchMode=yes', str(source), 'root@90.90.93.83:' + root + '/'])
script = Path(__file__).with_name('remote_build.sh').read_text().encode()
result = subprocess.run(ssh + ['bash -s -- ' + root], input=script, capture_output=True, timeout=240)
(work / 'build.stdout.log').write_bytes(result.stdout)
(work / 'build.stderr.log').write_bytes(result.stderr)
print(json.dumps({'revision': revision, 'root': root, 'exit': result.returncode,
                  'stdout': result.stdout.decode(errors='replace')[-1500:],
                  'stderr': result.stderr.decode(errors='replace')[-1000:]}))
raise SystemExit(result.returncode)
