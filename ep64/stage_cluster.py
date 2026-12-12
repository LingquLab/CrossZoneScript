import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import sys

from preflight import Gateway, HOSTS

ROOT = '/runtime/tilexr-t4-bd222c03'
SHARED = '/share/tilexr-t4-bd222c03'
BINARY_SHA = '0a4346b11c96ec0566ffcfb59cdd28ef25a763e861cbcb35bfceb97eb6ff4daf'

PACKAGE = r'''
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile

root = Path('/runtime/tilexr-t4-bd222c03')
assert hashlib.file_digest((root / 'install/bin/tilexr_combine_ht_test').open('rb'), 'sha256').hexdigest() == '0a4346b11c96ec0566ffcfb59cdd28ef25a763e861cbcb35bfceb97eb6ff4daf', 'BINARY_HASH_MISMATCH'
tests = ('tilexr_ht_return_flow_contract', 'tilexr_ht_prefill_contract', 'tilexr_ht_send_visit_order')
with (root / 'host-tests.log').open('wb') as log:
    for name in tests:
        paths = [p for p in (root / 'build').rglob(name) if p.is_file()]
        assert len(paths) == 1, 'HOST_TEST_BINARY_MISSING'
        result = subprocess.run([str(paths[0])], stdout=log, stderr=log, timeout=20)
        assert result.returncode == 0, 'HOST_TEST_FAILED'
archive = root / 'deployment.tar.gz'
with tarfile.open(archive, 'w:gz') as bundle:
    for name in ('install', 'SOURCE_MANIFEST.json', 'BUILD_MANIFEST.json'):
        bundle.add(root / name, arcname=name)
digest = hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest()
print(json.dumps({'sha256':digest, 'bytes':archive.stat().st_size, 'host_tests_passed':list(tests)}))
'''

DEPLOY = r'''
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

expected_archive = sys.argv[1]
root = Path('/runtime/tilexr-t4-bd222c03')
archive = Path('/share/tilexr-t4-bd222c03/deployment.tar.gz')
assert hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest() == expected_archive, 'DEPLOYMENT_ARCHIVE_MISMATCH'
root.mkdir(exist_ok=True)
if not (root / 'install').exists():
    stage = root / 'deployment-stage'
    stage.mkdir(exist_ok=False)
    with tarfile.open(archive, 'r:gz') as bundle:
        bundle.extractall(stage, filter='data')
    manifest = json.loads((stage / 'BUILD_MANIFEST.json').read_text())
    assert manifest['revision'] == 'd8569c6d2795211c192bb86f06045c24c54145c8', 'DEPLOYMENT_REVISION_MISMATCH'
    for item in manifest['artifacts']:
        path = stage / item['path']
        assert path.is_relative_to(stage) and not path.is_symlink(), 'DEPLOYMENT_PATH_INVALID'
        assert hashlib.file_digest(path.open('rb'), 'sha256').hexdigest() == item['sha256'], 'DEPLOYMENT_FILE_MISMATCH'
    for name in ('install', 'SOURCE_MANIFEST.json', 'BUILD_MANIFEST.json'):
        assert not (root / name).exists(), 'DEPLOYMENT_DESTINATION_EXISTS'
        os.rename(stage / name, root / name)
    stage.rmdir()
manifest = json.loads((root / 'BUILD_MANIFEST.json').read_text())
assert manifest['revision'] == 'd8569c6d2795211c192bb86f06045c24c54145c8', 'INSTALLED_REVISION_MISMATCH'
for item in manifest['artifacts']:
    path = root / item['path']
    assert hashlib.file_digest(path.open('rb'), 'sha256').hexdigest() == item['sha256'], 'INSTALLED_FILE_MISMATCH'
binary = root / 'install/bin/tilexr_combine_ht_test'
digest = hashlib.file_digest(binary.open('rb'), 'sha256').hexdigest()
assert digest == '0a4346b11c96ec0566ffcfb59cdd28ef25a763e861cbcb35bfceb97eb6ff4daf', 'INSTALLED_BINARY_MISMATCH'
shell = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh; export LD_LIBRARY_PATH=/runtime/tilexr-t4-bd222c03/install/lib:$LD_LIBRARY_PATH; ldd /runtime/tilexr-t4-bd222c03/install/bin/tilexr_combine_ht_test'
result = subprocess.run(['bash', '-c', shell], capture_output=True, text=True, timeout=10)
(root / 'ldd.log').write_text(result.stdout + result.stderr)
assert result.returncode == 0 and 'not found' not in result.stdout, 'DYNAMIC_LIBRARY_MISSING'
assert '/devlib/' not in result.stdout, 'DRIVER_STUB_SELECTED'
print(json.dumps({'binary_sha256':digest, 'checked_artifacts':len(manifest['artifacts']), 'dynamic_libraries':'resolved'}))
'''

DRY_RUN = r"""
import json
from pathlib import Path
import subprocess
import sys

root = Path('/runtime/tilexr-t4-bd222c03')
output = root / 'results/t4-a1-a2-chunk1024-smoke'
assert not output.exists(), 'SMOKE_RESULT_DIRECTORY_ALREADY_EXISTS'
(root / 'hosts64').write_text(''.join('7.248.102.' + str(i) + ' slots=8\n' for i in range(57, 65)))
command = '''set -e
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH=/runtime/tilexr-t4-bd222c03/install/lib:$LD_LIBRARY_PATH
cd /runtime/tilexr-t4-bd222c03/source
python3 tests/moonep_combine_ht/perf_suite/T4_inter_core_scale/run.py --binary /runtime/tilexr-t4-bd222c03/install/bin/tilexr_combine_ht_test --output /runtime/tilexr-t4-bd222c03/results/t4-a1-a2-chunk1024-smoke --dispatch-ep 64 --config A1 A2 --chunks 1024 --no-msprof --warmup 5 --rounds 20 --case-timeout 120 --dry-run
'''
result = subprocess.run(['bash', '-c', command], capture_output=True, text=True, timeout=35)
(root / 'dry-run.log').write_text(result.stdout + result.stderr)
if result.returncode:
    sys.exit('T4_DRY_RUN_FAILED\n' + result.stderr[-2000:])
matrix = json.loads((output / 'cases.json').read_text())
cases = matrix['cases']
assert len(cases) == 2 and {c['config'] for c in cases} == {'A1', 'A2'}, 'T4_SMOKE_MATRIX_MISMATCH'
assert all(c['chunk'] == 1024 and c['batch_rounds'] == 1 and c['total_port0'] == 16 and c['total_port1'] == 8 for c in cases), 'T4_SMOKE_PARAMETERS_MISMATCH'
print(json.dumps({'cases':[c['case_id'] for c in cases], 'warmup':matrix['warmup'], 'rounds':matrix['rounds'], 'output':str(output), 'dry_run':'PASS'}))
"""


def main():
    state = Path.cwd() / 'ep64-t4'
    with Gateway() as gateway:
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', PACKAGE])
        packaged = gateway.run(HOSTS[0], command, timeout=100)
        if packaged.returncode:
            sys.exit('PACKAGE_OR_HOST_TEST_FAILED\n' + packaged.stderr.decode('utf-8', 'replace')[-2200:])
        package = json.loads(packaged.stdout)
        command = shlex.join(['docker', 'cp', 'deepep_test:' + ROOT + '/deployment.tar.gz', SHARED + '/deployment.tar.gz'])
        exported = gateway.run(HOSTS[0], command, timeout=60)
        if exported.returncode:
            sys.exit('DEPLOYMENT_EXPORT_FAILED')
        def deploy(host):
            try:
                command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', DEPLOY, package['sha256']])
                result = gateway.run(host, command, timeout=100)
                if result.returncode:
                    return {'host':host, 'error':result.stderr.decode('utf-8', 'replace')[-1200:]}
                return {'host':host, **json.loads(result.stdout)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'CLUSTER_DEPLOYMENT_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            hosts = list(pool.map(deploy, HOSTS))
        (state / 'cluster-deployment.json').write_text(json.dumps(hosts), encoding='utf-8')
        failures = [row for row in hosts if 'error' in row]
        if failures:
            sys.exit(json.dumps({'deployment_failures':failures})[:2800])
        command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', DRY_RUN])
        dry_run = gateway.run(HOSTS[0], command, timeout=60)
        if dry_run.returncode:
            sys.exit('CLUSTER_DRY_RUN_FAILED\n' + dry_run.stderr.decode('utf-8', 'replace')[-2200:])
    report = {'package':package, 'hosts':hosts, 'matrix':json.loads(dry_run.stdout)}
    (state / 'staged-cluster.json').write_text(json.dumps(report), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
