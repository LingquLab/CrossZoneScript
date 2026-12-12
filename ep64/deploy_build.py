import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from preflight import Gateway

REVISION = 'd8569c6d2795211c192bb86f06045c24c54145c8'
DIGEST = 'e8b8e2be8772cfc46d9a74f1d23453441fd6231725f233a3e3e91b7812d72d4a'
ROOT = '/share/tilexr-t4-bd222c03'

PREPARE = r"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

root = Path('/share/tilexr-t4-bd222c03')
archive = root / 'source.tar.gz'
digest = 'e8b8e2be8772cfc46d9a74f1d23453441fd6231725f233a3e3e91b7812d72d4a'
assert hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest() == digest, 'SOURCE_HASH_MISMATCH'
source = root / 'source'
if source.exists():
    manifest = json.loads((root / 'SOURCE_MANIFEST.json').read_text())
    assert manifest['archive_sha256'] == digest, 'EXISTING_SOURCE_MISMATCH'
else:
    stage = root / 'source-stage'
    stage.mkdir(exist_ok=False)
    with tarfile.open(archive, 'r:gz') as bundle:
        bundle.extractall(stage, filter='data')
    os.rename(stage, source)
    (root / 'SOURCE_MANIFEST.json').write_text(json.dumps({'revision':'d8569c6d2795211c192bb86f06045c24c54145c8', 'archive_sha256':digest}))
build_script = '''set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh
cd /share/tilexr-t4-bd222c03/source
source scripts/common_env.sh
export TILEXR_SOC_NAME=Ascend950
cmake -S . -B /share/tilexr-t4-bd222c03/build -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_EP_COMBINE_HT=ON -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_ENABLE_PROFILING=ON -DBUILD_TESTING=ON -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF -DTILEXR_EP_COMBINE_HT_SST_FP32=OFF
cmake --build /share/tilexr-t4-bd222c03/build --parallel 8
cmake --install /share/tilexr-t4-bd222c03/build --prefix /share/tilexr-t4-bd222c03/install
'''
with (root / 'build.log').open('wb') as log:
    try:
        result = subprocess.run(['timeout', '--kill-after=15', '600', 'bash', '-c', build_script], stdout=log, stderr=log, timeout=625)
    except subprocess.TimeoutExpired:
        sys.exit('CPU_BUILD_TIMEOUT')
if result.returncode:
    # Keep full build diagnostics local and export only a bounded selection.
    import re
    lines = (root / 'build.log').read_text(errors='replace').splitlines()
    useful = [line for line in lines if re.search(r'error:|fatal error|CMake Error|Could NOT find|No such file|not found|undefined reference', line, re.I)]
    safe = '\n'.join(useful[-6:])[:2200]
    sys.exit('CPU_BUILD_FAILED\n' + safe)
binary = root / 'install/bin/tilexr_combine_ht_test'
assert binary.is_file() and os.access(binary, os.X_OK), 'TEST_BINARY_MISSING'
artifacts = [{'path':str(p.relative_to(root)), 'sha256':hashlib.file_digest(p.open('rb'), 'sha256').hexdigest()} for p in sorted((root / 'install').rglob('*')) if p.is_file() and not p.is_symlink()]
manifest = json.loads((root / 'SOURCE_MANIFEST.json').read_text())
manifest['artifacts'] = artifacts
(root / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest))
print(json.dumps({'revision':manifest['revision'], 'binary':str(binary), 'binary_sha256':hashlib.file_digest(binary.open('rb'), 'sha256').hexdigest(), 'artifact_count':len(artifacts), 'build_log':str(root / 'build.log'), 'result':'CPU_BUILD_OK'}))
"""


def main():
    state = Path.cwd() / 'ep64-t4'
    archive = state / ('tilexr-' + REVISION + '.tar.gz')
    assert hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest() == DIGEST, 'SOURCE_HASH_MISMATCH'
    log_path = state / 'deployment.log'
    remote_archive = '/tmp/tilexr-t4-bd222c03-source.tar.gz'
    with Gateway() as gateway, log_path.open('ab') as log:
        scp = shutil.which('scp')
        assert scp, 'SCP_UNAVAILABLE'
        copy = [scp, '-O', '-P', '8120', '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
                '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new',
                archive.name, 'root@7.221.134.132:' + remote_archive]
        try:
            subprocess.run(copy, cwd=archive.parent, env=gateway.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=100, check=True)
            target = 'root@7.248.102.57'
            ssh_options = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new']
            transfer = shlex.join(['ssh', *ssh_options, target, shlex.join(['mkdir', '-p', ROOT])]) + ' && ' + shlex.join(['scp', *ssh_options, remote_archive, target + ':' + ROOT + '/source.tar.gz'])
            outer = [gateway.ssh, '-T', '-p', '8120', '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
                     '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new',
                     'root@7.221.134.132', transfer]
            subprocess.run(outer, env=gateway.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=120, check=True)
        except (OSError, subprocess.SubprocessError):
            sys.exit('SOURCE_TRANSFER_FAILED')
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', PREPARE])
        try:
            result = gateway.run('7.248.102.57', command, timeout=655)
        except subprocess.TimeoutExpired:
            sys.exit('BUILD_STATE_REQUIRES_CHECK')
    (state / 'build-result.stdout').write_bytes(result.stdout)
    (state / 'build-result.stderr').write_bytes(result.stderr)
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace')[-2800:]
        sys.exit('DEPLOY_BUILD_FAILED\n' + detail)
    report = json.loads(result.stdout)
    assert report['result'] == 'CPU_BUILD_OK' and report['revision'] == REVISION
    print(json.dumps(report))


if __name__ == '__main__':
    main()
