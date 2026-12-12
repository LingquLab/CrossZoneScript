import hashlib
import io
import json
from pathlib import Path
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request

from deploy_build import PREPARE
from preflight import Gateway

COMMIT = '25fc213cca61ea22b3c2e4db8def9927562ba5f7'
FILES = {'picojson.h':'48bb64e6723e0d40b05f167e5a19f332b6617940', 'LICENSE':'72f3553911104d95a6e438a4040763a4a3903013'}
ROOT = '/runtime/tilexr-t4-bd222c03'

INSTALL = r'''
import hashlib
import json
from pathlib import Path
import tarfile

root = Path('/runtime/tilexr-t4-bd222c03')
manifest_path = root / 'SOURCE_MANIFEST.json'
manifest = json.loads(manifest_path.read_text())
assert manifest['revision'] == 'd8569c6d2795211c192bb86f06045c24c54145c8', 'SOURCE_VERSION_MISMATCH'
expected = {'picojson.h':'48bb64e6723e0d40b05f167e5a19f332b6617940', 'LICENSE':'72f3553911104d95a6e438a4040763a4a3903013'}
destination = root / 'source/3rdparty/picojson'
destination.mkdir(exist_ok=True)
with tarfile.open('/share/tilexr-t4-bd222c03/picojson.tar.gz', 'r:gz') as bundle:
    assert set(bundle.getnames()) == set(expected), 'DEPENDENCY_ARCHIVE_CONTENT_MISMATCH'
    for name, digest in expected.items():
        member = bundle.getmember(name)
        assert member.isfile() and member.size <= 65536, 'DEPENDENCY_FILE_INVALID'
        content = bundle.extractfile(member).read()
        assert hashlib.sha1(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest() == digest, 'DEPENDENCY_BLOB_MISMATCH'
        target = destination / name
        assert not target.is_symlink(), 'DEPENDENCY_SYMLINK_UNEXPECTED'
        if target.exists():
            assert target.read_bytes() == content, 'DEPENDENCY_EXISTING_CONTENT_MISMATCH'
        else:
            target.write_bytes(content)
manifest['dependencies'] = {'picojson':{'commit':'25fc213cca61ea22b3c2e4db8def9927562ba5f7', 'git_blobs':expected}}
manifest_path.write_text(json.dumps(manifest))
print('DEPENDENCY_READY')
'''


def main():
    state = Path.cwd() / 'ep64-t4'
    archive = state / 'picojson.tar.gz'
    context = ssl._create_unverified_context()
    try:
        with tarfile.open(archive, 'w:gz') as bundle:
            for name, expected in FILES.items():
                url = 'https://raw.githubusercontent.com/kazuho/picojson/' + COMMIT + '/' + name
                with urllib.request.urlopen(url, context=context, timeout=45) as response:
                    data = response.read(65537)
                assert len(data) <= 65536, 'DEPENDENCY_DOWNLOAD_TOO_LARGE'
                digest = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
                assert digest == expected, 'DEPENDENCY_DOWNLOAD_HASH_MISMATCH'
                info = tarfile.TarInfo(name)
                info.size = len(data)
                bundle.addfile(info, io.BytesIO(data))
    except (OSError, urllib.error.URLError):
        sys.exit('DEPENDENCY_DOWNLOAD_FAILED')
    (state / 'dependency-download.json').write_text(json.dumps({'host':'raw.githubusercontent.com', 'tls_verification':'disabled_for_this_download', 'commit':COMMIT, 'git_blobs':FILES}), encoding='utf-8')
    log_path = state / 'dependency-transfer.log'
    with Gateway() as gateway, log_path.open('ab') as log:
        scp = shutil.which('scp')
        assert scp, 'SCP_UNAVAILABLE'
        remote_archive = '/tmp/tilexr-t4-bd222c03-picojson.tar.gz'
        options = ['-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no', '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new']
        try:
            subprocess.run([scp, '-O', '-P', '8120', *options, archive.name, 'root@7.221.134.132:' + remote_archive], cwd=archive.parent, env=gateway.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=60, check=True)
            transfer = shlex.join(['scp', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', remote_archive, 'root@7.248.102.57:/share/tilexr-t4-bd222c03/picojson.tar.gz'])
            subprocess.run([gateway.ssh, '-T', '-p', '8120', *options, 'root@7.221.134.132', transfer], env=gateway.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError):
            sys.exit('DEPENDENCY_TRANSFER_FAILED')
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', INSTALL])
        installed = gateway.run('7.248.102.57', command, timeout=30)
        if installed.returncode:
            sys.exit('DEPENDENCY_INSTALL_FAILED\n' + installed.stderr.decode('utf-8', 'replace')[-1800:])
        script = PREPARE.replace('/share/tilexr-t4-bd222c03', ROOT)
        script = script.replace("archive = root / 'source.tar.gz'", "archive = Path('/share/tilexr-t4-bd222c03/source.tar.gz')", 1)
        script = script.replace('export TILEXR_SOC_NAME=Ascend950', 'export TILEXR_SOC_NAME=Ascend950\nexport TMPDIR=' + ROOT + '/compiler-tmp\nexport TMP="$TMPDIR" TEMP="$TMPDIR"\nexport XDG_CACHE_HOME=' + ROOT + '/compiler-cache', 1)
        compile(script, '<build-with-picojson>', 'exec')
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', script])
        try:
            result = gateway.run('7.248.102.57', command, timeout=655)
        except subprocess.TimeoutExpired:
            sys.exit('BUILD_STATE_REQUIRES_CHECK')
    (state / 'dependency-build.stdout').write_bytes(result.stdout)
    (state / 'dependency-build.stderr').write_bytes(result.stderr)
    if result.returncode:
        sys.exit('DEPENDENCY_BUILD_FAILED\n' + result.stderr.decode('utf-8', 'replace')[-2800:])
    report = json.loads(result.stdout)
    assert report['result'] == 'CPU_BUILD_OK'
    (state / 'successful-build.json').write_text(json.dumps(report), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
