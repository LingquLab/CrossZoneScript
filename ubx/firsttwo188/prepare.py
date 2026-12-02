"""Fetch pinned public sources on green, upload them, and build the single-server benchmark."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = '8313b9fb95d01d0e8dcf3e957581083fad290e55'
host = '90.90.93.188'
root = '/root/ubx-firsttwo-' + REVISION[:12]
work = Path(tempfile.mkdtemp(prefix='forward-build-', dir='.')).resolve()
log = work / 'prepare.log'
ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host]


def command(argv, timeout=240):
    with log.open('ab') as output:
        subprocess.run(argv, stdout=output, stderr=output, check=True, timeout=timeout)


archives = []
for name, url, revision in [
    ('source', 'https://github.com/LingquLab/TileXR.git', REVISION),
    ('spdlog', 'https://github.com/gabime/spdlog.git', 'd5275e3343c4dca4feb9fa772199181509f2a657'),
    ('picojson', 'https://github.com/kazuho/picojson.git', '25fc213cca61ea22b3c2e4db8def9927562ba5f7'),
]:
    repository = work / name
    command(['git', 'init', str(repository)])
    command(['git', '-C', str(repository), 'remote', 'add', 'origin', url])
    command(['git', '-c', 'http.sslVerify=false', '-C', str(repository), 'fetch', '--depth=1', 'origin', revision])
    actual = subprocess.check_output(['git', '-C', str(repository), 'rev-parse', 'FETCH_HEAD^{commit}'], text=True).strip()
    assert actual == revision
    archive = work / (name + '.tar.gz')
    command(['git', '-C', str(repository), 'archive', '--format=tar.gz', '-o', str(archive), revision])
    archives.append(archive)

command(ssh + ['mkdir', '-p', root], 30)
for archive in archives:
    command(['scp', '-o', 'BatchMode=yes', str(archive), 'root@' + host + ':' + root + '/'], 180)
for helper in ('remote_run.py','remote_cleanup.py'):
    command(['scp','-o','BatchMode=yes',str(Path(__file__).with_name(helper)),'root@'+host+':'+root+'/'],60)
script = Path(__file__).with_name('remote_build.sh').read_text()
p = subprocess.run(ssh + ['bash', '-s', '--', root, REVISION], input=script.encode(), capture_output=True, timeout=900)
p.stdout = p.stdout.decode(errors="replace")
p.stderr = p.stderr.decode(errors="replace")
(work / 'remote-build.stdout').write_text(p.stdout)
(work / 'remote-build.stderr').write_text(p.stderr)
print(json.dumps({'host': host, 'revision': REVISION, 'remote_root': root, 'build_exit': p.returncode,
                  'green_evidence': str(work), 'tls': 'download-local http.sslVerify=false for github.com',
                  'archive_sha256': {a.name: hashlib.sha256(a.read_bytes()).hexdigest() for a in archives},
                  'result': p.stdout[-12000:], 'ssh_error': p.stderr[-1000:]}))
sys.exit(p.returncode)
